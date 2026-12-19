"""Render staging manifests. Refuses to write them unless staging is approved."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = Path(__file__).resolve().parent / "cloudrun"
TEMPLATES = ("service.yaml", "job.yaml", "scheduler.yaml")

PROJECT_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
REGION_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[0-9]$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

SECRET_ENV_NAMES = (
    "ALEMBIC_DATABASE_URL",
    "DATABASE_URL",
    "GROQ_API_KEY",
    "JWT_SECRET",
    "PIPELINE_API_KEY",
    "POSTGRES_PASSWORD",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
)
SECRET_MARKERS = ("postgresql://", "postgres://", "-----BEGIN")


def image_name(project: str, region: str, digest: str) -> str:
    return f"{region}-docker.pkg.dev/{project}/devsignal/pilot@{digest}"


def validate(project: str, region: str, image: str) -> None:
    if not PROJECT_RE.fullmatch(project):
        raise ValueError("PILOT_PROJECT is not a project id")
    if not REGION_RE.fullmatch(region):
        raise ValueError("PILOT_REGION is not a region name")
    prefix = f"{region}-docker.pkg.dev/{project}/devsignal/pilot@"
    if not image.startswith(prefix):
        raise ValueError("PILOT_IMAGE must be the regional pilot digest")
    if DIGEST_RE.fullmatch(image.removeprefix(prefix)) is None:
        raise ValueError("PILOT_IMAGE digest must be sha256 and 64 hex characters")


def render(project: str, region: str, image: str) -> dict[str, str]:
    validate(project, region, image)
    tokens = {
        "__PILOT_PROJECT__": project,
        "__PILOT_REGION__": region,
        "__PILOT_IMAGE__": image,
    }
    rendered: dict[str, str] = {}
    for name in TEMPLATES:
        text = (TEMPLATE_DIR / name).read_text()
        for token, value in tokens.items():
            text = text.replace(token, value)
        if "__PILOT_" in text:
            raise ValueError(f"{name} still contains a placeholder")
        reject_secret_material(text)
        rendered[name] = text
    return rendered


def reject_secret_material(text: str) -> None:
    for marker in SECRET_MARKERS:
        if marker in text:
            raise ValueError("rendered manifest contains connection material")
    for name in SECRET_ENV_NAMES:
        value = os.environ.get(name, "")
        if len(value) >= 8 and value in text:
            raise ValueError(f"rendered manifest contains {name}")


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        print(f"{name} is required.", file=sys.stderr)
        raise SystemExit(2)
    return value


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    check = "--check" in args
    approved = os.environ.get("STAGING_APPROVED", "").strip().lower() == "true"
    if not approved and not check:
        print(
            "STAGING_APPROVED is not true. Refusing to render a deploy.",
            file=sys.stderr,
        )
        return 2
    try:
        documents = render(
            _required("PILOT_PROJECT"),
            _required("PILOT_REGION"),
            _required("PILOT_IMAGE"),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if check:
        print("staging manifests are valid")
        return 0
    output = Path(os.environ.get("PILOT_MANIFEST_DIR", "build/staging"))
    output.mkdir(parents=True, exist_ok=True)
    for name, text in documents.items():
        (output / name).write_text(text)
    print(f"wrote manifests to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
