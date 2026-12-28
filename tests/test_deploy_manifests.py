"""Staging manifest and runtime-boundary checks. No cloud calls."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import yaml

from config.settings import LOCAL_PILOT_JWT_SECRET, LOCAL_PILOT_PIPELINE_API_KEY
from deploy.render_manifests import image_name, render

ROOT = Path(__file__).resolve().parents[1]
DIGEST = "sha256:" + ("a" * 64)


def _render():
    project = "pilot-project"
    region = "us-central1"
    image = image_name(project, region, DIGEST)
    return render(project, region, image), image


def _load(text):
    return yaml.safe_load(text)


def _refs(node):
    found = []
    if isinstance(node, dict):
        ref = node.get("secretKeyRef")
        if isinstance(ref, dict):
            found.append(ref.get("name"))
        secret = node.get("secret")
        if isinstance(secret, dict) and "secretName" in secret:
            found.append(secret["secretName"])
        for value in node.values():
            found.extend(_refs(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_refs(item))
    return found


def _env(node, name):
    for item in node:
        if item.get("name") == name:
            return item
    raise AssertionError(name)


def test_rendered_service_job_and_paused_scheduler():
    documents, image = _render()
    service = _load(documents["service.yaml"])
    job = _load(documents["job.yaml"])
    scheduler = _load(documents["scheduler.yaml"])

    spec = service["spec"]["template"]["spec"]
    annotations = service["spec"]["template"]["metadata"]["annotations"]
    container = spec["containers"][0]
    assert spec["containerConcurrency"] == 8
    assert spec["timeoutSeconds"] == 15
    assert annotations["autoscaling.knative.dev/minScale"] == "0"
    assert annotations["autoscaling.knative.dev/maxScale"] == "2"
    assert annotations["run.googleapis.com/cpu-throttling"] == "true"
    assert container["resources"]["limits"] == {"cpu": "1", "memory": "512Mi"}
    assert container["startupProbe"]["httpGet"]["path"] == "/health"
    assert _env(container["env"], "APP_ENV")["value"] == "production"
    assert _env(container["env"], "DB_POOL_MAX")["value"] == "2"
    # Cloud Run reserves PORT and injects it.
    assert "PORT" not in [item["name"] for item in container["env"]]
    assert container["ports"][0]["containerPort"] == container["startupProbe"]["httpGet"]["port"]
    assert container["image"] == image

    job_spec = job["spec"]["template"]["spec"]
    task = job_spec["template"]["spec"]
    job_container = task["containers"][0]
    assert job_spec["taskCount"] == 1
    assert job_spec["parallelism"] == 1
    assert task["maxRetries"] == 0
    assert task["timeoutSeconds"] == 300
    assert job_container["resources"]["limits"] == {"cpu": "1", "memory": "512Mi"}
    assert job_container["args"] == ["pipeline", "run", "--mode", "scheduled"]
    assert job_container["image"] == image
    assert _env(job_container["env"], "DB_POOL_MAX")["value"] == "1"
    assert _env(job_container["env"], "APP_ENV")["value"] == "production"

    assert spec["serviceAccountName"] != task["serviceAccountName"]
    assert spec["serviceAccountName"].startswith("api-runtime@")
    assert task["serviceAccountName"].startswith("job-runtime@")

    api_refs = _refs(service)
    job_refs = _refs(job)
    assert "api-database-url" in api_refs
    assert "jwt-secret" in api_refs
    assert "pipeline-api-key" in api_refs
    assert "job-database-url" not in api_refs
    assert not any("groq" in name for name in api_refs)
    assert "job-database-url" in job_refs
    for banned in ("jwt-secret", "pipeline-api-key", "api-database-url"):
        assert banned not in job_refs
    assert "JWT_SECRET" not in documents["job.yaml"]
    assert "PIPELINE_API_KEY" not in documents["job.yaml"]
    assert "postgresql://" not in "".join(documents.values())

    assert scheduler["state"] == "PAUSED"
    assert scheduler["schedule"] == "0 0,12 * * *"
    assert scheduler["timeZone"] == "Etc/UTC"
    assert scheduler["attemptDeadline"] == "30s"
    assert scheduler["retryConfig"]["retryCount"] == 0
    assert scheduler["httpTarget"]["uri"] == (
        "https://run.googleapis.com/v2/projects/pilot-project/locations/us-central1"
        "/jobs/devsignal-pipeline:run"
    )


def test_renderer_rejects_a_bad_image_and_unapproved_write():
    try:
        render("pilot-project", "us-central1", "python:3.12")
    except ValueError as exc:
        assert "PILOT_IMAGE" in str(exc)
    else:
        raise AssertionError("moving tag was accepted")

    env = os.environ.copy()
    env["PYTHON_DOTENV_DISABLED"] = "1"
    env["STAGING_APPROVED"] = "false"
    env["PILOT_PROJECT"] = "pilot-project"
    env["PILOT_REGION"] = "us-central1"
    env["PILOT_IMAGE"] = image_name("pilot-project", "us-central1", DIGEST)
    completed = subprocess.run(
        [sys.executable, "-m", "deploy.render_manifests"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 2
    assert "STAGING_APPROVED" in completed.stderr


def test_runtime_requirements_match_the_full_pin_file():
    full = {}
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        if "==" not in line:
            continue
        name, version = line.split("==", 1)
        full[name.lower()] = version
    runtime = (ROOT / "requirements-runtime.txt").read_text()
    for line in runtime.splitlines():
        if not line.strip():
            continue
        name, version = line.split("==", 1)
        assert full[name.lower()] == version
    lowered = runtime.lower()
    for banned in ("playwright", "pytest", "arq==", "apscheduler"):
        assert banned not in lowered


def test_compose_pilot_uses_a_separate_database():
    text = (ROOT / "docker-compose.yml").read_text()
    pilot = text.split("pilot-db:", 1)[1]
    assert "devsignal_mig_pilot" in pilot
    assert "schema.sql" not in pilot
    assert LOCAL_PILOT_JWT_SECRET in text
    assert LOCAL_PILOT_PIPELINE_API_KEY in text
    pipeline = text.split("\n  pipeline:", 1)[1]
    assert "JWT_SECRET" not in pipeline
    assert "PIPELINE_API_KEY" not in pipeline


def test_deploy_workflow_is_manual_and_does_not_schedule():
    workflow = (ROOT / ".github/workflows/deploy-staging.yml").read_text()
    assert "workflow_dispatch" in workflow
    assert "\n  push:" not in workflow
    assert "gcloud scheduler" not in workflow
    assert "alembic" not in workflow
    assert "contents: read" in workflow
    assert "id-token: write" in workflow
    assert 'member="allUsers"' in workflow
    assert "roles/run.invoker" in workflow


def _python(code, **extra):
    env = os.environ.copy()
    env["PYTHON_DOTENV_DISABLED"] = "1"
    env.update(extra)
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_pipeline_import_does_not_require_api_secrets():
    completed = _python(
        "import pipeline.cli",
        JWT_SECRET="",
        PIPELINE_API_KEY="",
        APP_ENV="development",
    )
    assert completed.returncode == 0, completed.stderr
    refused = _python(
        "import api.main",
        JWT_SECRET="",
        PIPELINE_API_KEY="",
        APP_ENV="development",
    )
    assert refused.returncode != 0
    assert "PIPELINE_API_KEY" in refused.stderr


def test_production_database_url_must_verify_the_certificate():
    url = "postgresql://radar:boundary-secret@127.0.0.1:9/devsignal_mig_boundary"
    refused = _python(
        "import pipeline.cli",
        APP_ENV="production",
        DATABASE_URL=url,
        JWT_SECRET="",
        PIPELINE_API_KEY="",
    )
    assert refused.returncode != 0
    assert "sslmode=verify-full" in refused.stderr
    assert "boundary-secret" not in refused.stderr
    accepted = _python(
        "import pipeline.cli",
        APP_ENV="production",
        DATABASE_URL=url + "?sslmode=verify-full",
        JWT_SECRET="",
        PIPELINE_API_KEY="",
    )
    assert accepted.returncode == 0, accepted.stderr


def test_a_database_secret_saved_with_a_newline_still_works():
    url = "postgresql://radar@127.0.0.1:9/devsignal_mig_boundary?sslrootcert=/secrets/db/ca.crt"
    completed = _python(
        "from config.settings import DATABASE_URL; print(repr(DATABASE_URL))",
        DATABASE_URL=url + "\n",
    )
    assert completed.stdout.strip() == repr(url), completed.stderr


def test_empty_redis_url_does_not_connect(monkeypatch):
    import storage.cache as cache_module
    from storage.cache import RedisCache

    monkeypatch.setattr(cache_module, "REDIS_URL", "")
    assert asyncio.run(RedisCache()._get_client()) is None
