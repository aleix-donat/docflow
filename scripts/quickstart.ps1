<#
.SYNOPSIS
  DocFlow quickstart for Windows (PowerShell). One command from a fresh download to a running demo.

.DESCRIPTION
  1. checks that Docker Desktop is installed and running;
  2. creates a .env file with freshly generated random secrets (only if there is none yet);
  3. builds and starts the whole stack with Docker Compose (database, API, worker, web);
  4. creates three demo users and uploads the 9 synthetic sample documents.

  It never overwrites an existing .env, never deletes data, and uses the offline "mock" analyzer by default, so it
  costs nothing and needs no API key.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\quickstart.ps1
#>
# "Continue", not "Stop": Windows PowerShell 5.1 turns anything a native program (docker) writes to its error stream,
# including normal build progress, into a terminating error. Every step below checks its own result instead.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$api = "http://localhost:8080/api/v1"
$passwordFile = Join-Path $root ".demo-password"

function Fail([string]$message) { Write-Host ""; Write-Host "ERROR: $message" -ForegroundColor Red; exit 1 }
function New-Secret([int]$bytes) {
  $buffer = New-Object byte[] $bytes
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  $rng.GetBytes($buffer); $rng.Dispose()
  -join ($buffer | ForEach-Object { $_.ToString("x2") })
}

# 1. Requirements -------------------------------------------------------------------------------------------------
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  Fail "Docker is not installed. Install Docker Desktop from https://www.docker.com/products/docker-desktop/ and run this again."
}
docker info *> $null
if ($LASTEXITCODE -ne 0) { Fail "Docker is installed but not running. Start Docker Desktop, wait until it says it is running, then run this again." }
docker compose version *> $null
if ($LASTEXITCODE -ne 0) { Fail "'docker compose' is not available. Update Docker Desktop to a recent version." }

# 2. Configuration ------------------------------------------------------------------------------------------------
if (Test-Path ".env") {
  Write-Host "1/4 Using your existing .env file (not modified)."
} else {
  Write-Host "1/4 Creating .env with random secrets..."
  $text = [IO.File]::ReadAllText((Join-Path $root ".env.example"))
  $text = $text -replace "(?m)^POSTGRES_PASSWORD=.*", "POSTGRES_PASSWORD=$(New-Secret 24)"
  $text = $text -replace "(?m)^APP_DB_PASSWORD=.*", "APP_DB_PASSWORD=$(New-Secret 24)"
  $text = $text -replace "(?m)^JWT_SECRET=.*", "JWT_SECRET=$(New-Secret 48)"
  [IO.File]::WriteAllText((Join-Path $root ".env"), $text, (New-Object System.Text.UTF8Encoding($false)))
}

# 3. Start the stack ----------------------------------------------------------------------------------------------
Write-Host "2/4 Building and starting the stack (the first time this takes a few minutes)..."
$null = docker compose up -d --build 2>&1
if ($LASTEXITCODE -ne 0) {
  docker compose up -d --build 2>&1 | Select-Object -Last 15 | Write-Host
  Fail "The stack did not start. If the message above mentions 'port is already allocated', something else is using port 8080: stop it and run this again."
}

Write-Host "3/4 Waiting for the API to be ready..."
$ready = $false
for ($i = 0; $i -lt 90 -and -not $ready; $i++) {
  $id = docker compose ps -q api
  $health = if ($id) { docker inspect --format "{{.State.Health.Status}}" $id 2>$null } else { "" }
  if ($health -eq "healthy") {
    try { $ready = (Invoke-WebRequest -UseBasicParsing "http://localhost:8080/" -TimeoutSec 3).StatusCode -eq 200 } catch { Start-Sleep 2 }
  } else { Start-Sleep 2 }
}
if (-not $ready) { Fail "The API did not become ready. Look at the logs with: docker compose logs api migrate" }

# 4. Demo users and sample documents -----------------------------------------------------------------------------
Write-Host "4/4 Creating demo users and loading the sample documents..."
$out = (docker compose exec -T api python -m app.cli create-demo-users) -join "`n"
if ($out -match "already exists") {
  Write-Host ""
  Write-Host "The demo users already exist, so nothing was added."
  if (Test-Path $passwordFile) {
    Write-Host "Their password is saved in the file .demo-password in this folder."
  } else {
    Write-Host "The password was shown the first time you ran this. To start over with a clean demo run:"
    Write-Host "    docker compose down -v ; powershell -ExecutionPolicy Bypass -File .\scripts\quickstart.ps1"
  }
  Write-Host "Open http://localhost:8080"
  exit 0
}
$line = ($out -split "`n") | Where-Object { $_ -like "Demo password*" } | Select-Object -First 1
if (-not $line) { Fail "Could not read the generated demo password." }
$pw = ($line -split "\s+")[-1]
[IO.File]::WriteAllText($passwordFile, $pw)

function Get-Token([string]$email) {
  try {
    $body = @{ email = $email; password = $pw } | ConvertTo-Json
    (Invoke-RestMethod -Method Post "$api/auth/login" -ContentType "application/json" -Body $body).access_token
  } catch { $null }
}
$up = Get-Token "uploader@demo.local"
if (-not $up) { Fail "Could not sign in as the demo uploader." }

# The clean invoice goes first so the later copy is detected as its duplicate.
$files = Get-ChildItem (Join-Path $root "samples") -Filter *.pdf | Sort-Object { $_.Name -ne "invoice_clean.pdf" }, Name
foreach ($f in $files) {
  $code = curl.exe -s -o NUL -w "%{http_code}" -H "Authorization: Bearer $up" -F "file=@$($f.FullName);type=application/pdf" "$api/documents"
  Write-Host ("   {0,-36} HTTP {1}" -f $f.Name, $code)
  if ($f.Name -eq "invoice_clean.pdf") { Start-Sleep 4 }
}

Write-Host "   Waiting for the worker to read them..."
$h = @{ Authorization = "Bearer $(Get-Token 'reviewer@demo.local')" }
for ($i = 0; $i -lt 60; $i++) {
  try {
    $s = Invoke-RestMethod "$api/dashboard/stats" -Headers $h
    if (($s.by_status.queued + $s.by_status.processing) -eq 0) { break }
  } catch { }
  Start-Sleep 2
}

Write-Host @"

=====================================================================
 DocFlow is running:   http://localhost:8080

 Sign in with one of these accounts (all use the same password):
     reviewer@demo.local   reads and approves documents (start here)
     uploader@demo.local   uploads documents
     admin@demo.local      also manages users

 Password: $pw
   (also saved in the file .demo-password; keep it private)

 Stop it:                 docker compose down
 Wipe it and start over:  docker compose down -v
=====================================================================
"@
