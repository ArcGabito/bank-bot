#!/usr/bin/env bash
# Verifica las plantillas con datos ficticios. No accede a Azure ni a una base real.
set -euo pipefail
cd "$(dirname "$0")/.."
export BANKBOT_DOMAIN=bankbot.example.org BANKBOT_DB_SERVER=sql.example.org
export BANKBOT_DB_USER=runtime BANKBOT_DB_PASSWORD=example BANKBOT_DB_NAME=bankbot
export REDIS_PASSWORD=example BANKBOT_MIGRATION_USER=migrate BANKBOT_MIGRATION_PASSWORD=example2
export BANKBOT_IMAGE="ghcr.io/arcgabito/bank-bot@sha256:$(printf '%064d' 0)"
docker compose -f deploy/vps/compose.yaml --env-file /dev/null --profile tools config --format json |
  python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
assert set(services) == {"migrate", "api", "worker", "scheduler", "caddy", "redis"}
assert {name for name, s in services.items() if s.get("ports")} == {"caddy"}
assert {port["target"] for port in services["caddy"]["ports"]} == {80, 443}
assert len({services[name]["image"] for name in ("migrate","api","worker","scheduler")}) == 1
assert services["migrate"]["environment"]["BANKBOT_DB_USER"] == "migrate"
for name in ("api", "worker", "scheduler"):
    env = services[name]["environment"]
    assert env["BANKBOT_DB_USER"] == "runtime"
    assert env["BANKBOT_DB_TRUST_CERT"] == env["BANKBOT_AUTO_MIGRATE"] == "false"
    assert env["BANKBOT_API_DOCS"] == "false" and env["BANKBOT_SERVE_COOKIE_SECURE"] == "true"
    assert any(v["target"] == "/data" for v in services[name]["volumes"])
'
docker run --rm -e BANKBOT_DOMAIN -v "$PWD/deploy/vps/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2 \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
if command -v bicep >/dev/null; then
  bicep build deploy/azure/main.bicep --stdout >/dev/null
else
  az bicep build --file deploy/azure/main.bicep --stdout >/dev/null
fi
