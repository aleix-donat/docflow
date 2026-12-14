<#
.SYNOPSIS
  Resets the local Docker demo to a clean state: 3 demo users + the 9 synthetic sample documents, all waiting for review.

.DESCRIPTION
  DESTRUCTIVE for the demo data only: `docker compose down -v` deletes the database and uploaded-file volumes of
  this compose project. Nothing outside the project's Docker volumes is touched.
  The generated demo password is written to a file (never printed); the path is shown at the end.

.EXAMPLE
  .\scripts\reset-demo.ps1 -Yes
#>
param(
  [switch]$Yes,
  [string]$PasswordFile = (Join-Path $env:TEMP "docflow_demo_password.txt")
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$api = "http://localhost:8080/api/v1"

if (-not $Yes) {
  $answer = Read-Host "This deletes the demo database and uploads in Docker and recreates them. Type yes to continue"
  if ($answer -ne "yes") { Write-Host "Cancelled."; exit 1 }
}
if (-not (Test-Path (Join-Path $root ".env"))) { throw "Missing .env. Copy .env.example to .env and replace the placeholder secrets first." }

Write-Host "1/5 Removing the old demo volumes and starting the stack..."
docker compose down -v | Out-Null
docker compose up -d --build | Out-Null

Write-Host "2/5 Waiting for the API..."
$ready = $false
for ($i = 0; $i -lt 90 -and -not $ready; $i++) {
  # The API's own health check (Docker runs it inside the container). The web proxy answers /health/* with the
  # single-page app, so an HTTP 200 from there would not prove that the API is up.
  $apiId = docker compose ps -q api
  $health = if ($apiId) { docker inspect --format "{{.State.Health.Status}}" $apiId 2>$null } else { "" }
  if ($health -eq "healthy") {
    try { $ready = (Invoke-WebRequest -UseBasicParsing "http://localhost:8080/" -TimeoutSec 3).StatusCode -eq 200 } catch { Start-Sleep 2 }
  } else { Start-Sleep 2 }
}
if (-not $ready) { throw "The API did not become ready. Check: docker compose logs api migrate" }

Write-Host "3/5 Creating demo users..."
$out = docker compose exec -T api python -m app.cli create-demo-users
$line = $out | Where-Object { $_ -like "Demo password*" }
if (-not $line) { throw "Could not find the generated password in the command output." }
$pw = ($line -split "\s+")[-1]
[IO.File]::WriteAllText($PasswordFile, $pw)

function Get-Token([string]$email) {
  $body = @{ email = $email; password = $pw } | ConvertTo-Json
  (Invoke-RestMethod -Method Post "$api/auth/login" -ContentType "application/json" -Body $body).access_token
}

Write-Host "4/5 Uploading the sample documents as uploader@demo.local..."
$up = Get-Token "uploader@demo.local"
# The clean invoice goes first so the later copy is detected as its duplicate.
$files = Get-ChildItem (Join-Path $root "samples") -Filter *.pdf | Sort-Object { $_.Name -ne "invoice_clean.pdf" }, Name
foreach ($f in $files) {
  $code = curl.exe -s -o NUL -w "%{http_code}" -H "Authorization: Bearer $up" -F "file=@$($f.FullName);type=application/pdf" "$api/documents"
  Write-Host ("   {0,-34} HTTP {1}" -f $f.Name, $code)
  if ($f.Name -eq "invoice_clean.pdf") { Start-Sleep 4 }
}

Write-Host "5/5 Waiting for the worker to read them..."
$rv = Get-Token "reviewer@demo.local"
$h = @{ Authorization = "Bearer $rv" }
for ($i = 0; $i -lt 60; $i++) {
  $s = Invoke-RestMethod "$api/dashboard/stats" -Headers $h
  if (($s.by_status.queued + $s.by_status.processing) -eq 0) { break }
  Start-Sleep 2
}
Write-Host ""
Write-Host "Done: $($s.total_documents) documents, $($s.needs_review) waiting for review."
Write-Host "Open http://localhost:8080  (admin@demo.local, reviewer@demo.local, uploader@demo.local)"
Write-Host "Password saved in: $PasswordFile"
