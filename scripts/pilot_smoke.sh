#!/bin/bash
# Fresh pilot volume, migration, API checks, and two fixture runs.
# Uses its own Compose project so the devsignal database volume stays put.

set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

export COMPOSE_PROJECT_NAME=devsignal-pilot
password="${POSTGRES_PASSWORD:-radar_pass}"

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

run_fixture() {
  docker compose run --rm pipeline --fixture --no-notify
}

first="$(run_fixture | tail -n 1)"
second="$(run_fixture | tail -n 1)"
python - "$first" "$second" <<'PY'
import json
import sys

first = json.loads(sys.argv[1])
second = json.loads(sys.argv[2])
if first["scores"]["requests"] != 0 or second["scores"]["requests"] != 0:
    raise SystemExit("fixture run called the model")
if first.get("notify") is not False or second.get("notify") is not False:
    raise SystemExit("fixture run was allowed to notify")
if second.get("claim") != "skipped":
    raise SystemExit("second fixture run did not keep the slot")
PY

docker compose exec -T pilot-db \
  psql -U radar -d devsignal_mig_pilot -v ON_ERROR_STOP=1 \
  < deploy/sql/roles.sql >/dev/null
docker compose exec -T pilot-db \
  psql -U radar -d devsignal_mig_pilot -v ON_ERROR_STOP=1 \
  -c "ALTER ROLE api_runtime LOGIN; ALTER ROLE job_runtime LOGIN;" >/dev/null

revision="$(docker compose exec -T pilot-db psql -U radar -d devsignal_mig_pilot -tA -c "SELECT version_num FROM alembic_version")"
outbox="$(docker compose exec -T pilot-db psql -U radar -d devsignal_mig_pilot -tA -c "SELECT count(*) FROM notification_outbox")"
test "$revision" = "d2b5_score_draft"
test "$outbox" = "1"

docker compose exec -T pilot-db \
  psql -U api_runtime -d devsignal_mig_pilot -v ON_ERROR_STOP=1 \
  -c "SELECT count(*) FROM jobs" >/dev/null
docker compose exec -T pilot-db \
  psql -U job_runtime -d devsignal_mig_pilot -v ON_ERROR_STOP=1 \
  -c "SELECT count(*) FROM jobs" >/dev/null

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

docker compose --profile pilot up -d api
ready=0
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
test "$ready" = "1"
health="$(curl -fsS http://127.0.0.1:8000/health)"
printf '%s\n' "$health" | grep -q '"status"'
ready_code="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/ready)"
jobs_code="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/jobs)"
test "$ready_code" = "200"
test "$jobs_code" = "401"

logs="$(docker compose logs --no-color)"
if printf '%s\n' "$logs" | grep -F "$password" >/dev/null; then
  echo "database password appeared in container logs" >&2
  exit 1
fi

docker compose --profile pilot stop >/dev/null
echo "pilot smoke passed"
