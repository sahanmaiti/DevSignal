#!/bin/bash
# Run pytest against a throwaway PostgreSQL 16. Arguments go to pytest.
# Each run gets its own container and port, so runs can overlap.

set -euo pipefail
cd "$(dirname "$0")/../../.."

container="$(docker run -d --rm -p 127.0.0.1::5432 \
  -e POSTGRES_PASSWORD=fixture -e POSTGRES_DB=devsignal_test postgres:16-alpine)"
trap 'docker stop -t 2 "$container" >/dev/null' EXIT

# The init server only listens on a socket, so probing TCP waits for the real one.
ready=
for _ in $(seq 1 60); do
  if docker exec "$container" pg_isready -q -h 127.0.0.1 -U postgres -d devsignal_test; then
    ready=1
    break
  fi
  sleep 0.5
done
if [ -z "$ready" ]; then
  docker logs "$container" >&2
  exit 1
fi

docker exec -i "$container" psql -X -q -U postgres -d devsignal_test \
  -v ON_ERROR_STOP=1 < storage/schema.sql >/dev/null

port="$(docker port "$container" 5432/tcp | head -n 1 | sed 's/.*://')"
export DATABASE_URL="postgresql://postgres:fixture@127.0.0.1:${port}/devsignal_test"
export PYTHON_DOTENV_DISABLED=1
export PIPELINE_API_KEY=fixture
export JWT_SECRET=disposable-signing-key-for-local-tests-only
export GROQ_API_KEY=fixture

[ "$#" -gt 0 ] || set -- tests
venv/bin/python -m pytest -q -rx "$@"
