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
docker compose build migrate
docker compose up -d --no-build --wait --wait-timeout 240
