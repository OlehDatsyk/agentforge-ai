#!/bin/bash
# AgentForge AI - start with Docker on macOS (double-click in Finder).
set -euo pipefail
cd "$(dirname "$0")"

echo ""
echo " AgentForge AI - starting with Docker"
echo " -------------------------------------"

if ! command -v docker >/dev/null 2>&1; then
  echo " Docker Desktop is required: https://www.docker.com/products/docker-desktop/"
  read -r -p " Press Enter to close..." _; exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo " Docker is installed but not running. Start Docker Desktop, then run this again."
  read -r -p " Press Enter to close..." _; exit 1
fi

if [ ! -f .env ]; then
  echo " Creating .env with random secrets..."
  rand() { LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 48; }
  umask 077
  printf 'JWT_SECRET_KEY=%s\nENCRYPTION_KEY=%s\nPOSTGRES_PASSWORD=%s\nAF_PORT=8095\n' "$(rand)" "$(rand)" "$(rand)" > .env
fi

AF_PORT=$(grep -E '^AF_PORT=' .env | cut -d= -f2 || true)
AF_PORT=${AF_PORT:-8095}

echo " Building and starting containers (the first run takes a few minutes)..."
docker compose up -d --build

echo " Waiting for the app to become ready..."
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${AF_PORT}/api/health/ready" >/dev/null 2>&1; then
    echo ""
    echo " AgentForge AI is running at http://localhost:${AF_PORT}"
    echo " Stop it with:  docker compose down"
    open "http://localhost:${AF_PORT}"
    exit 0
  fi
  sleep 2
done
echo " The app did not become ready. Check: docker compose logs app"
read -r -p " Press Enter to close..." _
exit 1
