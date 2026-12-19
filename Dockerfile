FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app

WORKDIR /app

COPY requirements-runtime.txt .
RUN pip install --no-cache-dir -r requirements-runtime.txt

COPY --chown=app:app alembic.ini alembic.ini
COPY --chown=app:app alembic alembic
COPY --chown=app:app api api
COPY --chown=app:app ai ai
COPY --chown=app:app config config
COPY --chown=app:app deploy deploy
COPY --chown=app:app notifications notifications
COPY --chown=app:app pipeline pipeline
COPY --chown=app:app processors processors
COPY --chown=app:app scrapers scrapers
COPY --chown=app:app storage storage
COPY --chown=app:app tests/fixtures/schema_day1.sql tests/fixtures/schema_day1.sql
COPY --chown=app:app tests/fixtures/sources tests/fixtures/sources

USER 10001

ENTRYPOINT ["python", "-m", "deploy.container"]
CMD ["api"]
