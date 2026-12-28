#!/bin/bash
# Runs the image the way staging will: production settings, verified database TLS,
# and the two restricted database roles. Then checks the API, a load, and a restart.
# Uses its own Compose project so the devsignal database volume stays put.
# Set PILOT_PORT when something else already uses port 8000.

set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

export COMPOSE_PROJECT_NAME=devsignal-pilot
export PILOT_PORT="${PILOT_PORT:-8000}"
password="${POSTGRES_PASSWORD:-radar_pass}"
api_password="$(openssl rand -hex 16)"
job_password="$(openssl rand -hex 16)"
jwt_secret="$(openssl rand -hex 32)"
operator_key="$(openssl rand -hex 32)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

if ! docker compose config --services | grep -qx pipeline; then
  export COMPOSE_PROFILES=pilot
fi

docker compose config --quiet
docker build -t devsignal:pilot .

docker rm -f devsignal-signal-probe >/dev/null 2>&1 || true
docker run -d --name devsignal-signal-probe --entrypoint python devsignal:pilot \
  -c 'import signal,sys,time; signal.signal(signal.SIGTERM, lambda *a: sys.exit(0)); time.sleep(60)' >/dev/null
sleep 1
docker stop -t 10 devsignal-signal-probe >/dev/null
code="$(docker inspect -f '{{.State.ExitCode}}' devsignal-signal-probe)"
docker rm devsignal-signal-probe >/dev/null
test "$code" = "0"

docker run --rm --entrypoint python devsignal:pilot \
  -c 'import os,sys; sys.exit(0 if os.getuid()==10001 else 1)'
docker run --rm --entrypoint python devsignal:pilot \
  -c 'import importlib.util,sys; sys.exit(0 if importlib.util.find_spec("playwright") is None else 1)'

docker compose --profile pilot down --remove-orphans >/dev/null 2>&1 || true
docker volume rm devsignal-pilot_pilot_postgres_data >/dev/null 2>&1 || true

admin_sql() {
  docker compose exec -T pilot-db \
    psql -U radar -d devsignal_mig_pilot -v ON_ERROR_STOP=1 "$@"
}

docker compose run --rm migrate
admin_sql < deploy/sql/roles.sql >/dev/null
admin_sql \
  -c "ALTER ROLE api_runtime LOGIN PASSWORD '$api_password'" \
  -c "ALTER ROLE job_runtime LOGIN PASSWORD '$job_password'" >/dev/null

openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=pilot-db \
  -addext "subjectAltName=DNS:pilot-db" \
  -keyout "$work/server.key" -out "$work/ca.crt" 2>/dev/null
docker compose cp "$work/server.key" pilot-db:/var/lib/postgresql/server.key 2>/dev/null
docker compose cp "$work/ca.crt" pilot-db:/var/lib/postgresql/server.crt 2>/dev/null
docker compose exec -T pilot-db sh -c \
  'cd /var/lib/postgresql && chown postgres server.key server.crt && chmod 600 server.key'
admin_sql \
  -c "ALTER SYSTEM SET ssl_cert_file = '/var/lib/postgresql/server.crt'" \
  -c "ALTER SYSTEM SET ssl_key_file = '/var/lib/postgresql/server.key'" \
  -c "ALTER SYSTEM SET ssl = on" \
  -c "SELECT pg_reload_conf()" >/dev/null

database="pilot-db:5432/devsignal_mig_pilot?sslmode=verify-full&sslrootcert=/secrets/db/ca.crt"
cat > "$work/staging.yml" <<YML
services:
  pipeline:
    environment:
      APP_ENV: production
      DATABASE_URL: "postgresql://job_runtime:$job_password@$database"
    volumes: ["$work/ca.crt:/secrets/db/ca.crt:ro"]
  api:
    environment:
      APP_ENV: production
      DATABASE_URL: "postgresql://api_runtime:$api_password@$database"
      JWT_SECRET: "$jwt_secret"
      PIPELINE_API_KEY: "$operator_key"
    volumes: ["$work/ca.crt:/secrets/db/ca.crt:ro"]
YML
export COMPOSE_FILE="docker-compose.yml:$work/staging.yml"

run_fixture() {
  docker compose run --rm pipeline --fixture
}

first="$(run_fixture | tail -n 1)"
second="$(run_fixture | tail -n 1)"
python3 - "$first" "$second" <<'PY'
import json
import sys

first = json.loads(sys.argv[1])
second = json.loads(sys.argv[2])
if first["scores"]["requests"] != 0 or second["scores"]["requests"] != 0:
    raise SystemExit("fixture run called the model")
if second.get("claim") != "skipped":
    raise SystemExit("second fixture run did not keep the slot")
PY

revision="$(admin_sql -tA -c "SELECT version_num FROM alembic_version")"
test "$revision" = "d2b6_drop_outbox"

for role in api_runtime job_runtime; do
  timeout="$(docker compose exec -T pilot-db \
    psql -U "$role" -d devsignal_mig_pilot -tA -c "SHOW statement_timeout")"
  test "$timeout" = "5s"
done

check_denied() {
  local user="$1"
  local sql="$2"
  local output
  local status
  set +e
  output="$(docker compose exec -T pilot-db psql -U "$user" -d devsignal_mig_pilot -c "$sql" 2>&1)"
  status=$?
  set -e
  test "$status" -ne 0
  printf '%s\n' "$output" | grep -q "permission denied"
}

check_denied api_runtime "INSERT INTO pipeline_runs (pipeline, slot, mode, status, fencing_token, lease_expires_at, owner, attempt) VALUES ('role-probe', '2026-02-01T00:00:00Z', 'manual', 'succeeded', 1, NOW(), 'probe', 1)"
check_denied job_runtime "INSERT INTO api_keys (user_id, key_hash) VALUES ('00000000-0000-0000-0000-000000000000', 'role-probe')"

url="http://127.0.0.1:$PILOT_PORT"
docker compose --profile pilot up -d api
ready=0
for _ in $(seq 1 30); do
  if curl -fsS "$url/health" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
test "$ready" = "1"

client_key="$(docker compose exec -T api python -m api.provision \
  --email pilot@example.invalid --password "$(openssl rand -hex 16)" | tail -n 1)"
DEVSIGNAL_API_KEY="$client_key" python3 scripts/check_api.py "$url" --write --load

# A restart drops every open connection. The API must recover without one of its own.
docker compose restart pilot-db
docker compose up -d --wait pilot-db
DEVSIGNAL_API_KEY="$client_key" python3 scripts/check_api.py "$url"

logs="$(docker compose logs --no-color)"
for secret in "$password" "$api_password" "$job_password" "$jwt_secret" "$operator_key" "$client_key"; do
  if printf '%s\n' "$logs" | grep -F "$secret" >/dev/null; then
    echo "a password or key appeared in container logs" >&2
    exit 1
  fi
done

docker compose --profile pilot stop >/dev/null
echo "pilot smoke passed"
