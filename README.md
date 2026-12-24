# DevSignal

DevSignal helps an iOS job seeker collect openings, rank them against Swift and experience preferences, and keep outreach drafts and application notes together. A Python pipeline writes to PostgreSQL. A FastAPI service feeds a native SwiftUI client.

Built by [Sahan Maiti](https://github.com/sahanmaiti). Designed for one trusted workspace. A client credential reads the shared catalog and only its own tracker. The pipeline key is an operator credential and should stay off the phone. Keep the API private.

## Try the API locally

Use Python 3.12, Docker Compose v2 and a POSIX shell. Start with a fresh checkout and unused local ports 5433, 6379 and 8000. This path needs no job-board accounts, provider keys or Apple hardware.

```sh
git clone https://github.com/sahanmaiti/DevSignal.git
cd DevSignal
python3.12 -m venv venv
. venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python - <<'PY'
from pathlib import Path
import secrets
template = Path(".env.example").read_text()
for key in ("PIPELINE_API_KEY", "JWT_SECRET"):
    template = template.replace("# " + key + "=\n", key + "=" + secrets.token_hex(32) + "\n")
with Path(".env").open("x") as config:
    Path(".env").chmod(0o600)
    config.write(template)
PY
docker compose up -d --wait postgres redis
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Open [health](http://127.0.0.1:8000/health) and the [interactive API schema](http://127.0.0.1:8000/docs). In another terminal at the repository root, try an authenticated read.

```sh
venv/bin/python - <<'PY'
import httpx
from config.settings import PIPELINE_API_KEY
response = httpx.get("http://127.0.0.1:8000/jobs", headers={"X-API-Key": PIPELINE_API_KEY})
response.raise_for_status()
print(response.json())
PY
```

An empty database returns an empty jobs array. Only scored listings appear. Stop the API with Ctrl-C and services with `docker compose stop postgres redis`. The database volume persists. For an existing installation, review [schema changes](docs/MIGRATIONS.md) first.

## Where to go next

| Goal | Guide |
| --- | --- |
| Run the pipeline, connect the iPhone app or operate a private instance | [Self-hosting](docs/SELF_HOSTING.md) |
| Deploy the backend to Cloud Run and Supabase | [Staging](docs/STAGING.md) |
| Build a client or diagnose a request | [API reference](docs/API.md) |
| Trace a listing from a scraper to the app | [Architecture and data flow](docs/ARCHITECTURE.md) |
| Run tests, reproduce bugs or propose changes | [Contributing](CONTRIBUTING.md) and [conduct](CODE_OF_CONDUCT.md) |
| Report a vulnerability or leaked data | [Security policy](SECURITY.md) |
| Understand priorities and changes | [Roadmap](ROADMAP.md) and [changelog](CHANGELOG.md) |
| Maintain the repository or evaluate reusable packages | [Audit and plan](docs/OPEN_SOURCE_AUDIT.md) and [release guide](docs/RELEASING.md) |

## Licensing

Earlier README versions described DevSignal as MIT licensed. The referenced license file is missing. The owner needs to confirm the terms and applicable notices before a public release. Please clarify reuse and contribution terms with the owner before distributing code or submitting substantial work. [Options under consideration](docs/OPEN_SOURCE_AUDIT.md#license-decision-for-the-owner).
