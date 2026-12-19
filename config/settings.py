import os
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv

if os.getenv("PYTHON_DOTENV_DISABLED", "").strip().lower() not in {"1", "true", "yes"}:
    load_dotenv()

# ─────────────────────────────────────────────────────────────────────────────
# DATABASE
# ─────────────────────────────────────────────────────────────────────────────

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://radar:radar_pass@localhost:5433/devsignal"   # BUG-2 fix: 5433 not 5432
)

# ─────────────────────────────────────────────────────────────────────────────
# TELEGRAM
# ─────────────────────────────────────────────────────────────────────────────

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "")

# ─────────────────────────────────────────────────────────────────────────────
# AI (free via Groq)
# ─────────────────────────────────────────────────────────────────────────────

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
# Optional. The pilot scorer stays on the heuristic unless this is set to a
# current model id. llama-3.1-8b-instant is retired and is not a default.
GROQ_MODEL = os.getenv("GROQ_MODEL", "").strip()

HIGH_SCORE_ALERT_THRESHOLD = 55
OUTREACH_MIN_SCORE         = 45

# ─────────────────────────────────────────────────────────────────────────────
# ENRICHMENT APIs
# ─────────────────────────────────────────────────────────────────────────────

HUNTER_API_KEY       = os.getenv("HUNTER_API_KEY", "")
SERPER_API_KEY       = os.getenv("SERPER_API_KEY", "")
ENRICHMENT_MIN_SCORE = 50

ADZUNA_APP_ID  = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")

# ─────────────────────────────────────────────────────────────────────────────
# SCRAPER SETTINGS
# ─────────────────────────────────────────────────────────────────────────────

MAX_EXPERIENCE_YEARS = 2
DIGEST_TOP_N         = 5
DIGEST_MIN_SCORE     = 45

NEON_DATABASE_URL = os.getenv("NEON_DATABASE_URL", "")

# ─────────────────────────────────────────────────────────────────────────────

def _required_secret(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"{name} environment variable is not set.\n"
            "Add it to your .env file.  Generate a value with:\n"
            "  python -c \"import secrets; print(secrets.token_hex(32))\""
        )
    return value


def _int_setting(name: str, default: int, low: int, high: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        value = default
    else:
        try:
            value = int(raw)
        except ValueError as exc:
            raise RuntimeError(f"{name} must be an integer.") from exc
    if value < low or value > high:
        raise RuntimeError(f"{name} must be between {low} and {high}.")
    return value


# Compose pilot defaults. Production refuses these even though they are long.
LOCAL_PILOT_PIPELINE_API_KEY = "local-pilot-pipeline-key-not-for-production"
LOCAL_PILOT_JWT_SECRET = "local-pilot-jwt-secret-not-for-production-use"

_REJECTED_PRODUCTION_SECRETS = frozenset({
    "ci-only",
    "disposable-ci-signing-key-for-tests-only",
    LOCAL_PILOT_PIPELINE_API_KEY,
    LOCAL_PILOT_JWT_SECRET,
})


def enforce_production_secrets(app_env: str, secrets: dict[str, str]) -> None:
    """Refuse a production process that would boot with a fixture or short secret."""
    if app_env != "production":
        return
    for name, value in secrets.items():
        if len(value) < 32 or value in _REJECTED_PRODUCTION_SECRETS:
            raise RuntimeError(f"{name} is not a valid production secret.")


def enforce_production_database_tls(app_env: str, url: str) -> None:
    """Production must verify the database certificate. The URL is not logged."""
    if app_env != "production":
        return
    modes = [item.lower() for item in parse_qs(urlparse(url).query).get("sslmode", [])]
    if modes != ["verify-full"]:
        raise RuntimeError("production DATABASE_URL must set sslmode=verify-full")


# The pipeline command does not need these. The API calls require_api_secrets().
PIPELINE_API_KEY: str = os.getenv("PIPELINE_API_KEY", "").strip()

APP_ENV = os.getenv("APP_ENV", "development")   # "development" | "production"
enforce_production_database_tls(APP_ENV, DATABASE_URL)

JWT_SECRET: str = os.getenv("JWT_SECRET", "").strip()
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = _int_setting("JWT_EXPIRE_MINUTES", 60, 1, 1440)


def require_api_secrets() -> None:
    """Fail closed before the API serves. A job process does not call this."""
    global PIPELINE_API_KEY, JWT_SECRET
    PIPELINE_API_KEY = _required_secret("PIPELINE_API_KEY")
    JWT_SECRET = _required_secret("JWT_SECRET")
    enforce_production_secrets(
        APP_ENV,
        {"PIPELINE_API_KEY": PIPELINE_API_KEY, "JWT_SECRET": JWT_SECRET},
    )


DB_POOL_MIN = _int_setting("DB_POOL_MIN", 1, 1, 10)
DB_POOL_MAX = _int_setting("DB_POOL_MAX", 5, 1, 10)
if DB_POOL_MIN > DB_POOL_MAX:
    raise RuntimeError("DB_POOL_MIN cannot exceed DB_POOL_MAX.")
DB_CONNECT_TIMEOUT = _int_setting("DB_CONNECT_TIMEOUT", 5, 1, 30)
DB_POOL_TIMEOUT = _int_setting("DB_POOL_TIMEOUT", 2, 1, 30)
DB_STATEMENT_TIMEOUT_MS = _int_setting("DB_STATEMENT_TIMEOUT_MS", 5000, 100, 60000)
DB_LOCK_TIMEOUT_MS = _int_setting("DB_LOCK_TIMEOUT_MS", 2000, 100, 60000)

# ─────────────────────────────────────────────────────────────────────────────
# SEC-1: CORS allowed origins
#
# In development every localhost port is allowed so the iOS app,
# React dev server, etc. all work without config changes.
#
# In production set ALLOWED_ORIGINS in your .env as a comma-separated list:
#   ALLOWED_ORIGINS=https://app.devsignal.com,https://dashboard.devsignal.com
#
# The wildcard "*" is intentionally absent from the production list.
# ─────────────────────────────────────────────────────────────────────────────

_DEVELOPMENT_ORIGINS = [
    "http://localhost",
    "http://localhost:3000",
    "http://localhost:5173",   # Vite
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]

if APP_ENV == "production":
    # Read from env, fall back to an empty list so we fail loudly rather
    # than silently allowing everything.
    _raw_origins = os.getenv("ALLOWED_ORIGINS", "")
    ALLOWED_ORIGINS: list[str] = (
        [o.strip() for o in _raw_origins.split(",") if o.strip()]
        if _raw_origins
        else []
    )
    if not ALLOWED_ORIGINS:
        import warnings
        warnings.warn(
            "APP_ENV=production but ALLOWED_ORIGINS is not set. "
            "CORS will reject all cross-origin requests. "
            "Set ALLOWED_ORIGINS=https://your-domain.com in your .env file.",
            stacklevel=1,
        )
else:
    ALLOWED_ORIGINS = _DEVELOPMENT_ORIGINS

# ─────────────────────────────────────────────────────────────────────────────
# SEC-2: Public API docs paths
#
# In development /docs, /redoc, and /openapi.json are open so you can
# explore the API interactively.  In production they are locked behind
# authentication by removing them from the public-paths set.
# ─────────────────────────────────────────────────────────────────────────────

# Registration and device enrollment stay mounted so older clients get a
# stable 404, but they are not public and they do not accept writes.
CLOSED_PATHS: frozenset[str] = frozenset({
    "/auth/register",
    "/devices",
})

if APP_ENV == "production":
    PUBLIC_PATHS: frozenset[str] = frozenset({
        "/health",
        "/ready",
        "/n8n-ping",
        "/auth/login",
    })
else:
    PUBLIC_PATHS: frozenset[str] = frozenset({
        "/health",
        "/ready",
        "/n8n-ping",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/auth/login",
    })

# ─────────────────────────────────────────────────────────────────────────────
# QUEUE — ARCH-4
# ─────────────────────────────────────────────────────────────────────────────

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")