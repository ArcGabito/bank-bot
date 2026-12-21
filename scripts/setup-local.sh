#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -e .env ]]; then
  umask 077
  set -o noclobber
  while IFS= read -r line; do
    case "$line" in
      MSSQL_SA_PASSWORD=|BANKBOT_DB_PASSWORD=) printf '%sBb1!%s\n' "$line" "$(openssl rand -hex 24)" ;;
      REDIS_PASSWORD=) printf '%s%s\n' "$line" "$(openssl rand -hex 32)" ;;
      *) printf '%s\n' "$line" ;;
    esac
  done < .env.example > .env
fi
# Evita arrancar con una base vacía si ya había una instalación de 2022.
project=$(docker compose config | sed -n 's/^name: //p')
if docker volume inspect "${project}_sql-data" >/dev/null 2>&1 &&
    ! docker volume inspect "${project}_sql-data-2025" >/dev/null 2>&1 &&
    docker compose config --images | grep -Fxq 'mcr.microsoft.com/mssql/server:2025-latest'; then
  echo "Hay una base de 2022. Para conservarla, define COMPOSE_FILE=docker-compose.yml:deploy/local/sql2022.yaml en .env. Consulta el README." >&2
  exit 1
fi
docker compose build migrate
docker compose up -d --no-build --wait --wait-timeout 240
