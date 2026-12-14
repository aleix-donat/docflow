#!/usr/bin/env bash
# DocFlow quickstart for macOS, Linux and Windows (Git Bash / WSL).
#
# What it does, in order:
#   1. checks that Docker is installed and running;
#   2. creates a .env file with freshly generated random secrets (only if there is none yet);
#   3. builds and starts the whole stack with Docker Compose (database, API, worker, web);
#   4. creates three demo users and uploads the 9 synthetic sample documents.
#
# It never overwrites an existing .env, never deletes data, and uses the offline "mock" analyzer by default, so it
# costs nothing and needs no API key.
#
# Usage:   bash scripts/quickstart.sh
set -euo pipefail

cd "$(dirname "$0")/.."
API="http://localhost:8080/api/v1"
PASSWORD_FILE=".demo-password"

say() { printf '%s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# 1. Requirements -------------------------------------------------------------------------------------------------
command -v docker >/dev/null 2>&1 || fail "Docker is not installed. Install Docker Desktop from https://www.docker.com/products/docker-desktop/ and run this again."
command -v curl >/dev/null 2>&1 || fail "curl is not installed."
docker info >/dev/null 2>&1 || fail "Docker is installed but not running. Start Docker Desktop, wait until it says it is running, then run this again."
docker compose version >/dev/null 2>&1 || fail "'docker compose' is not available. Update Docker Desktop to a recent version."

# 2. Configuration ------------------------------------------------------------------------------------------------
secret() { head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'; }

if [ -f .env ]; then
  say "1/4 Using your existing .env file (not modified)."
else
  say "1/4 Creating .env with random secrets..."
  sed -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(secret 24)|" \
      -e "s|^APP_DB_PASSWORD=.*|APP_DB_PASSWORD=$(secret 24)|" \
      -e "s|^JWT_SECRET=.*|JWT_SECRET=$(secret 48)|" \
      .env.example > .env
fi

# 3. Start the stack ----------------------------------------------------------------------------------------------
say "2/4 Building and starting the stack (the first time this takes a few minutes)..."
if ! docker compose up -d --build >/dev/null 2>&1; then
  docker compose up -d --build 2>&1 | tail -n 15 >&2 || true
  fail "The stack did not start. If the message above mentions 'port is already allocated', something else is using port 8080: stop it and run this again."
fi

say "3/4 Waiting for the API to be ready..."
ready=false
for _ in $(seq 1 90); do
  id="$(docker compose ps -q api 2>/dev/null || true)"
  status=""
  [ -n "$id" ] && status="$(docker inspect --format '{{.State.Health.Status}}' "$id" 2>/dev/null || true)"
  if [ "$status" = "healthy" ] && curl -fsS -o /dev/null "http://localhost:8080/" 2>/dev/null; then ready=true; break; fi
  sleep 2
done
$ready || fail "The API did not become ready. Look at the logs with: docker compose logs api migrate"

# 4. Demo users and sample documents -----------------------------------------------------------------------------
say "4/4 Creating demo users and loading the sample documents..."
out="$(docker compose exec -T api python -m app.cli create-demo-users)"
if printf '%s' "$out" | grep -q "already exists"; then
  say ""
  say "The demo users already exist, so nothing was added."
  if [ -f "$PASSWORD_FILE" ]; then
    say "Their password is saved in the file $PASSWORD_FILE in this folder."
  else
    say "The password was shown the first time you ran this. To start over with a clean demo run:"
    say "    docker compose down -v && bash scripts/quickstart.sh"
  fi
  say "Open http://localhost:8080"
  exit 0
fi
pw="$(printf '%s\n' "$out" | sed -n 's/^Demo password.*: //p' | head -n 1)"
[ -n "$pw" ] || fail "Could not read the generated demo password."
printf '%s' "$pw" > "$PASSWORD_FILE"

login() {
  curl -fsS -X POST "$API/auth/login" -H "Content-Type: application/json" \
       -d "{\"email\":\"$1\",\"password\":\"$pw\"}" | sed -n 's/.*"access_token":"\([^"]*\)".*/\1/p'
}
token="$(login uploader@demo.local)"
[ -n "$token" ] || fail "Could not sign in as the demo uploader."

# The clean invoice goes first so the later copy is detected as its duplicate.
upload() {
  code="$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $token" \
          -F "file=@$1;type=application/pdf" "$API/documents")"
  printf '   %-36s HTTP %s\n' "$(basename "$1")" "$code"
}
upload samples/invoice_clean.pdf
sleep 4
for f in samples/*.pdf; do
  [ "$(basename "$f")" = "invoice_clean.pdf" ] || upload "$f"
done

say "   Waiting for the worker to read them..."
reviewer="$(login reviewer@demo.local)"
for _ in $(seq 1 60); do
  stats="$(curl -fsS -H "Authorization: Bearer $reviewer" "$API/dashboard/stats" 2>/dev/null || true)"
  if [ -n "$stats" ] && ! printf '%s' "$stats" | grep -Eq '"(queued|processing)": ?[1-9]'; then break; fi
  sleep 2
done

cat <<EOF

=====================================================================
 DocFlow is running:   http://localhost:8080

 Sign in with one of these accounts (all use the same password):
     reviewer@demo.local   reads and approves documents (start here)
     uploader@demo.local   uploads documents
     admin@demo.local      also manages users

 Password: $pw
   (also saved in the file $PASSWORD_FILE; keep it private)

 Stop it:                 docker compose down
 Wipe it and start over:  docker compose down -v
=====================================================================
EOF
