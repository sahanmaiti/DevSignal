"""Schema adoption, ownership, and source-identity checks on disposable databases."""

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

import psycopg2
import pytest
from psycopg2 import sql

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = os.environ.get("DATABASE_URL", "")
PARSED = urlparse(BASE_URL)
LEGACY_JOB_ID = 42
LEGACY_APPLICATION_ID = "11111111-1111-1111-1111-111111111111"


def _require_test_database():
    name = PARSED.path.lstrip("/")
    if name != "devsignal_test":
        pytest.fail(
            "DATABASE_URL must point at a disposable database named devsignal_test"
        )


def _url_for(name: str) -> str:
    if name != "postgres" and name != "devsignal_test" and not name.startswith("devsignal_mig_"):
        raise RuntimeError(f"Refusing to target database {name}")
    return PARSED._replace(path=f"/{name}").geturl()


def _pg_env():
    env = os.environ.copy()
    if PARSED.password:
        env["PGPASSWORD"] = PARSED.password
    return env


def _psql(url: str, path: Path) -> None:
    parsed = urlparse(url)
    subprocess.run(
        [
            "psql",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-h",
            parsed.hostname,
            "-p",
            str(parsed.port or 5432),
            "-U",
            parsed.username,
            "-d",
            parsed.path.lstrip("/"),
            "-f",
            str(path),
        ],
        check=True,
        cwd=ROOT,
        env=_pg_env(),
        capture_output=True,
        text=True,
    )


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = url
    env["DATABASE_URL"] = url
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _adopt(url: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = url
    env["DATABASE_URL"] = url
    return subprocess.run(
        [sys.executable, "-m", "storage.adopt"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _recreate(name: str) -> str:
    admin = psycopg2.connect(_url_for("postgres"))
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (name,),
            )
            cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    finally:
        admin.close()
    return _url_for(name)


def _drop(name: str) -> None:
    admin = psycopg2.connect(_url_for("postgres"))
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (name,),
            )
            cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
    finally:
        admin.close()


def _digest(url: str) -> str:
    from storage.schema_fingerprint import fingerprint

    connection = psycopg2.connect(url)
    try:
        return fingerprint(connection)
    finally:
        connection.close()


def _lines(url: str) -> list[str]:
    from storage.schema_fingerprint import catalog_lines

    connection = psycopg2.connect(url)
    try:
        return catalog_lines(connection)
    finally:
        connection.close()


def _assert_same_catalog(left: str, right: str) -> None:
    from storage.schema_fingerprint import catalog_diff

    left_lines = _lines(left)
    right_lines = _lines(right)
    assert left_lines == right_lines, catalog_diff(left_lines, right_lines)


def _normalize_restore_line(line: str) -> str:
    # pg_dump rewrites equivalent CHECK casts. Names and meaning stay the same.
    if not line.startswith("constraint\t"):
        return line
    text = line.replace("::character varying::text", "::text")
    text = text.replace("::character varying", "::text")
    return text.replace("]::text[]", "]")


def _assert_restored_catalog(left: str, right: str) -> None:
    from storage.schema_fingerprint import catalog_diff

    left_lines = [_normalize_restore_line(line) for line in _lines(left)]
    right_lines = [_normalize_restore_line(line) for line in _lines(right)]
    assert left_lines == right_lines, catalog_diff(left_lines, right_lines)


def _versions(url: str) -> list[str]:
    connection = psycopg2.connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('public.alembic_version')")
            if cursor.fetchone()[0] is None:
                return []
            cursor.execute("SELECT version_num FROM alembic_version ORDER BY version_num")
            return [row[0] for row in cursor.fetchall()]
    finally:
        connection.close()


def _server_major(url: str) -> int:
    connection = psycopg2.connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SHOW server_version_num")
            return int(cursor.fetchone()[0]) // 10000
    finally:
        connection.close()


def _pg_invocation(tool: str, url: str, dump_path: Path) -> tuple[list[str], dict, str | None]:
    """Use a client of the same major version as the server.

    A newer pg_dump writes settings, such as transaction_timeout, that
    PostgreSQL 16 rejects on restore.
    """
    parsed = urlparse(url)
    version = subprocess.check_output(["pg_dump", "--version"], text=True).strip()
    match = re.search(r"(\d+)\.\d+", version)
    if match is None:
        raise RuntimeError(f"Could not parse pg_dump version from {version!r}")
    client_major = int(match.group(1))
    if client_major == _server_major(url):
        return (
            [
                tool,
                "-h",
                parsed.hostname,
                "-p",
                str(parsed.port or 5432),
                "-U",
                parsed.username,
            ],
            _pg_env(),
            None,
        )
    return (
        [
            "docker",
            "run",
            "--rm",
            "--add-host",
            "host.docker.internal:host-gateway",
            "-e",
            f"PGPASSWORD={parsed.password or ''}",
            "-v",
            f"{dump_path.parent.resolve()}:/dump",
            "postgres:16-alpine",
            tool,
            "-h",
            "host.docker.internal",
            "-p",
            str(parsed.port or 5432),
            "-U",
            parsed.username,
        ],
        os.environ.copy(),
        f"/dump/{dump_path.name}",
    )


def _pg_dump(url: str, path: Path) -> None:
    parsed = urlparse(url)
    prefix, env, mounted = _pg_invocation("pg_dump", url, path)
    command = [
        *prefix,
        "-Fc",
        "--no-owner",
        "--no-privileges",
        "-d",
        parsed.path.lstrip("/"),
        "-f",
        mounted or str(path),
    ]
    subprocess.run(command, check=True, env=env, capture_output=True, text=True)


def _pg_restore(url: str, path: Path) -> None:
    parsed = urlparse(url)
    prefix, env, mounted = _pg_invocation("pg_restore", url, path)
    command = [
        *prefix,
        "--exit-on-error",
        "--no-owner",
        "--no-privileges",
        "-d",
        parsed.path.lstrip("/"),
        mounted or str(path),
    ]
    completed = subprocess.run(command, env=env, capture_output=True, text=True)
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)


@pytest.fixture(scope="module", autouse=True)
def _disposable_postgres():
    _require_test_database()


def test_single_alembic_head():
    _require_test_database()
    result = _alembic(BASE_URL, "heads")
    assert result.returncode == 0, result.stderr
    heads = [
        line
        for line in result.stdout.splitlines()
        if line.strip() and not line.startswith("INFO")
    ]
    assert heads == ["d2b3_source_identity (head)"]


def test_empty_upgrade_matches_schema_sql():
    _require_test_database()
    empty_name = "devsignal_mig_empty"
    schema_name = "devsignal_mig_schema"
    empty_url = _recreate(empty_name)
    schema_url = _recreate(schema_name)
    try:
        upgraded = _alembic(empty_url, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        assert _versions(empty_url) == ["d2b3_source_identity"]
        _psql(schema_url, ROOT / "storage" / "schema.sql")
        _assert_same_catalog(empty_url, schema_url)
    finally:
        _drop(empty_name)
        _drop(schema_name)


def test_day1_stamp_then_upgrade_matches_head():
    _require_test_database()
    from storage.schema_fingerprint import load_fingerprints

    name = "devsignal_mig_day1"
    head_name = "devsignal_mig_headref"
    url = _recreate(name)
    head_url = _recreate(head_name)
    try:
        _psql(url, ROOT / "tests" / "fixtures" / "schema_day1.sql")
        assert _digest(url) == load_fingerprints()["day1"]
        adopted = _adopt(url)
        assert adopted.returncode == 0, adopted.stderr
        assert _versions(url) == ["d2b1_day1_baseline"]
        upgraded = _alembic(url, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        fresh = _alembic(head_url, "upgrade", "head")
        assert fresh.returncode == 0, fresh.stderr
        _assert_same_catalog(url, head_url)
    finally:
        _drop(name)
        _drop(head_name)


def test_legacy_bridge_preserves_identity_and_restores():
    _require_test_database()
    from storage.schema_fingerprint import load_fingerprints

    name = "devsignal_mig_legacy"
    restored = "devsignal_mig_restore"
    reference = "devsignal_mig_legacyref"
    url = _recreate(name)
    restored_url = _recreate(restored)
    reference_url = _recreate(reference)
    dump_path = ROOT / "tests" / "fixtures" / "legacy_rehearsal.dump"
    try:
        _psql(url, ROOT / "tests" / "fixtures" / "legacy_opportunities.sql")
        assert _digest(url) == load_fingerprints()["legacy"]
        adopted = _adopt(url)
        assert adopted.returncode == 0, adopted.stderr + adopted.stdout
        assert _versions(url) == ["d2b1_day1_baseline"]
        _assert_legacy_identity(url, quarantine=False)
        upgraded = _alembic(url, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        _assert_legacy_identity(url, quarantine=True)
        fresh = _alembic(reference_url, "upgrade", "head")
        assert fresh.returncode == 0, fresh.stderr
        _assert_same_catalog(url, reference_url)
        _pg_dump(url, dump_path)
        _pg_restore(restored_url, dump_path)
        _assert_restored_catalog(url, restored_url)
        _assert_legacy_identity(restored_url, quarantine=True)
        assert _identity_rows(url) == _identity_rows(restored_url)
    finally:
        dump_path.unlink(missing_ok=True)
        _drop(name)
        _drop(restored)
        _drop(reference)


def test_unknown_shape_is_not_stamped():
    _require_test_database()
    name = "devsignal_mig_unknown"
    url = _recreate(name)
    try:
        connection = psycopg2.connect(url)
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE drift (id integer)")
        connection.close()
        upgraded = _alembic(url, "upgrade", "head")
        assert upgraded.returncode != 0
        assert _versions(url) == []
        adopted = _adopt(url)
        assert adopted.returncode != 0
        assert _versions(url) == []
    finally:
        _drop(name)


def test_downgrade_refuses_when_rows_exist():
    _require_test_database()
    name = "devsignal_mig_downgrade"
    url = _recreate(name)
    try:
        upgraded = _alembic(url, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        connection = psycopg2.connect(url)
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO jobs (job_hash) VALUES (%s)",
                ("dddddddddddddddddddddddddddddddd",),
            )
        connection.close()
        downgraded = _alembic(url, "downgrade", "base")
        assert downgraded.returncode != 0, downgraded.stdout
        connection = psycopg2.connect(url)
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM jobs")
            assert cursor.fetchone()[0] == 1
        connection.close()
    finally:
        _drop(name)


def test_owner_map_does_not_infer_or_clobber_shared_status():
    _require_test_database()
    from storage.db_client import DBClient
    from storage.ownership import apply_owner_map

    name = "devsignal_mig_owner"
    url = _recreate(name)
    client = DBClient(dsn=url, min_connections=1, max_connections=1)
    try:
        upgraded = _alembic(url, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        user_a = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        user_b = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        missing_user = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO users (id, email, hashed_password)
                    VALUES (%s::uuid, 'a@example.invalid', 'x'),
                           (%s::uuid, 'b@example.invalid', 'x')
                    """,
                    (user_a, user_b),
                )
                cursor.execute(
                    "INSERT INTO jobs (job_hash) VALUES (%s) RETURNING id",
                    ("eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",),
                )
                shared_job = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, user_id, stage)
                    VALUES (%s, %s::uuid, 'interview'),
                           (%s, %s::uuid, 'rejected')
                    RETURNING id::text, stage
                    """,
                    (shared_job, user_a, shared_job, user_b),
                )
                owned = cursor.fetchall()
                assert [stage for _, stage in owned] == ["interview", "rejected"]
                assert owned[0][0] != owned[1][0]
                cursor.execute(
                    """
                    SELECT applied, response_status, interview_stage
                    FROM jobs WHERE id = %s
                    """,
                    (shared_job,),
                )
                assert cursor.fetchone() == (False, "", "")

                cursor.execute(
                    "INSERT INTO jobs (job_hash) VALUES (%s) RETURNING id",
                    ("ffffffffffffffffffffffffffffffff",),
                )
                personal_job = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, stage, notes)
                    VALUES (%s, 'applied', 'personal note')
                    RETURNING id::text
                    """,
                    (personal_job,),
                )
                personal_id = cursor.fetchone()[0]
                cursor.execute("SELECT applied FROM jobs WHERE id = %s", (personal_job,))
                assert cursor.fetchone()[0] is True

                cursor.execute(
                    "INSERT INTO jobs (job_hash) VALUES (%s) RETURNING id",
                    ("gggggggggggggggggggggggggggggggg",),
                )
                mapped_job = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, notes)
                    VALUES (%s, 'map me')
                    RETURNING id::text
                    """,
                    (mapped_job,),
                )
                mapped_id = cursor.fetchone()[0]

                cursor.execute(
                    "INSERT INTO jobs (job_hash) VALUES (%s) RETURNING id",
                    ("hhhhhhhhhhhhhhhhhhhhhhhhhhhhhhhh",),
                )
                collision_job = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, user_id, stage)
                    VALUES (%s, %s::uuid, 'offer')
                    """,
                    (collision_job, user_a),
                )
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, notes)
                    VALUES (%s, 'collision')
                    RETURNING id::text
                    """,
                    (collision_job,),
                )
                collision_id = cursor.fetchone()[0]

                cursor.execute(
                    "INSERT INTO jobs (job_hash) VALUES (%s) RETURNING id",
                    ("iiiiiiiiiiiiiiiiiiiiiiiiiiiiiiii",),
                )
                owned_job = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, user_id, stage)
                    VALUES (%s, %s::uuid, 'waiting')
                    RETURNING id::text
                    """,
                    (owned_job, user_b),
                )
                already_owned = cursor.fetchone()[0]

            report = apply_owner_map(
                connection,
                {
                    mapped_id: user_a,
                    personal_id: missing_user,
                    collision_id: user_a,
                    already_owned: user_a,
                    "dddddddd-dddd-dddd-dddd-dddddddddddd": user_a,
                },
            )

        assert mapped_id in report["mapped"]
        reasons = {item["application_id"]: item["reason"] for item in report["skipped"]}
        assert reasons[personal_id] == "missing user"
        assert reasons[collision_id] == "user job collision"
        assert reasons[already_owned] == "different owner"
        assert reasons["dddddddd-dddd-dddd-dddd-dddddddddddd"] == "missing application"
        assert personal_id in report["quarantined"]
        assert collision_id in report["quarantined"]
        assert mapped_id not in report["quarantined"]

        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT user_id::text FROM applications WHERE id = %s::uuid",
                    (mapped_id,),
                )
                assert cursor.fetchone()[0] == user_a
                cursor.execute(
                    "SELECT user_id::text FROM applications WHERE id = %s::uuid",
                    (personal_id,),
                )
                assert cursor.fetchone()[0] is None
                cursor.execute(
                    "SELECT user_id::text FROM applications WHERE id = %s::uuid",
                    (already_owned,),
                )
                assert cursor.fetchone()[0] == user_b
                cursor.execute(
                    """
                    SELECT applied, response_status
                    FROM jobs WHERE id = %s
                    """,
                    (shared_job,),
                )
                assert cursor.fetchone() == (False, "")
    finally:
        client.close()
        _drop(name)


def test_source_replay_preserves_ids_and_failed_refresh_expires_nothing():
    _require_test_database()
    from storage.db_client import DBClient

    name = "devsignal_mig_source"
    url = _recreate(name)
    client = DBClient(dsn=url, min_connections=1, max_connections=1)
    hash_a = "11111111111111111111111111111111"
    hash_b = "22222222222222222222222222222222"
    hash_c = "33333333333333333333333333333333"
    hash_d = "44444444444444444444444444444444"
    try:
        upgraded = _alembic(url, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        first = client.upsert_source_batch(
            [
                {
                    "job_source": "board",
                    "source_job_id": "prov-a",
                    "source_url": "https://example.test/a",
                    "job_hash": hash_a,
                    "company": "Acme",
                    "role": "iOS",
                    "description_raw": "original",
                }
            ]
        )
        job_id = first["inserted"][0]
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE jobs
                    SET opportunity_score = 70, description_raw = 'keep'
                    WHERE id = %s
                    """,
                    (job_id,),
                )
                cursor.execute(
                    """
                    INSERT INTO applications (job_id, stage, notes)
                    VALUES (%s, 'applied', 'tracker note')
                    RETURNING id::text
                    """,
                    (job_id,),
                )
                application_id = cursor.fetchone()[0]

        replay = client.upsert_source_batch(
            [
                {
                    "job_source": "board",
                    "source_job_id": "prov-a",
                    "source_url": "https://example.test/a-v2",
                    "job_hash": hash_b,
                    "company": "Changed",
                    "description_raw": "replaced",
                    "opportunity_score": 1,
                }
            ]
        )
        assert replay["updated"] == [job_id]
        assert replay["inserted"] == []
        assert replay["conflicts"] == []
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, job_hash, listing_status, opportunity_score, description_raw
                    FROM jobs WHERE id = %s
                    """,
                    (job_id,),
                )
                assert cursor.fetchone() == (job_id, hash_b, "active", 70, "keep")
                cursor.execute(
                    "SELECT id::text, notes, stage FROM applications WHERE job_id = %s",
                    (job_id,),
                )
                assert cursor.fetchone() == (application_id, "tracker note", "applied")

        seeded = client.upsert_source_batch(
            [
                {
                    "job_source": "board",
                    "source_job_id": "prov-b",
                    "job_hash": hash_c,
                    "company": "Other",
                },
                {
                    "job_source": "elsewhere",
                    "source_job_id": "prov-z",
                    "job_hash": hash_d,
                    "company": "Else",
                },
            ]
        )
        other_id = seeded["inserted"][1]
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM jobs")
                job_count = cursor.fetchone()[0]
                cursor.execute("SELECT last_seen_at FROM jobs WHERE id = %s", (other_id,))
                other_seen = cursor.fetchone()[0]

        conflict = client.upsert_source_batch(
            [
                {
                    "job_source": "board",
                    "source_job_id": "prov-a",
                    "job_hash": hash_c,
                }
            ]
        )
        assert conflict["conflicts"]
        assert conflict["updated"] == []
        assert conflict["inserted"] == []
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT last_seen_at, job_hash FROM jobs WHERE id = %s", (other_id,))
                assert cursor.fetchone() == (other_seen, hash_d)
                cursor.execute("SELECT job_hash FROM jobs WHERE id = %s", (job_id,))
                assert cursor.fetchone()[0] == hash_b

        assert client.expire_absent("board", ["prov-a"], False) == 0
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT listing_status FROM jobs WHERE job_source = 'elsewhere'"
                )
                assert cursor.fetchone()[0] == "active"
                cursor.execute(
                    """
                    SELECT COUNT(*) FROM jobs
                    WHERE job_source = 'board' AND listing_status = 'expired'
                    """
                )
                assert cursor.fetchone()[0] == 0

        assert client.expire_absent("board", ["prov-a"], True) == 1
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM jobs")
                assert cursor.fetchone()[0] == job_count
                cursor.execute(
                    "SELECT listing_status FROM jobs WHERE source_job_id = 'prov-b'"
                )
                assert cursor.fetchone()[0] == "expired"
                cursor.execute(
                    "SELECT listing_status FROM jobs WHERE source_job_id = 'prov-a'"
                )
                assert cursor.fetchone()[0] == "active"
                cursor.execute(
                    "SELECT listing_status FROM jobs WHERE job_source = 'elsewhere'"
                )
                assert cursor.fetchone()[0] == "active"
                cursor.execute(
                    "SELECT notes FROM applications WHERE id = %s::uuid",
                    (application_id,),
                )
                assert cursor.fetchone()[0] == "tracker note"

        tracked = client.get_all_applications()
        assert any(
            str(row["id"]) == application_id and row["notes"] == "tracker note"
            for row in tracked
        )
    finally:
        client.close()
        _drop(name)


def _assert_legacy_identity(url: str, *, quarantine: bool) -> None:
    connection = psycopg2.connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id, job_hash FROM jobs WHERE id = %s", (LEGACY_JOB_ID,))
            assert cursor.fetchone()[0] == LEGACY_JOB_ID
            cursor.execute(
                """
                SELECT id::text, job_id, user_id::text, notes
                FROM applications
                WHERE id = %s::uuid
                """,
                (LEGACY_APPLICATION_ID,),
            )
            assert cursor.fetchone() == (
                LEGACY_APPLICATION_ID,
                LEGACY_JOB_ID,
                None,
                "legacy note",
            )
            cursor.execute("SELECT last_value, is_called FROM jobs_id_seq")
            last_value, is_called = cursor.fetchone()
            cursor.execute("SELECT MAX(id) FROM jobs")
            max_id = cursor.fetchone()[0]
            assert is_called is True
            assert last_value == max_id == LEGACY_JOB_ID
            if quarantine:
                cursor.execute(
                    """
                    SELECT id::text
                    FROM application_ownership_quarantine
                    WHERE id = %s::uuid
                    """,
                    (LEGACY_APPLICATION_ID,),
                )
                assert cursor.fetchone()[0] == LEGACY_APPLICATION_ID
    finally:
        connection.close()


def _identity_rows(url: str) -> tuple:
    connection = psycopg2.connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM jobs")
            jobs = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM applications")
            applications = cursor.fetchone()[0]
            cursor.execute(
                """
                SELECT id::text, job_id, stage, notes
                FROM application_ownership_quarantine
                ORDER BY id::text
                """
            )
            quarantine = cursor.fetchall()
            cursor.execute(
                """
                SELECT conname
                FROM pg_constraint
                WHERE conrelid = 'applications'::regclass
                ORDER BY conname
                """
            )
            constraints = [row[0] for row in cursor.fetchall()]
        return jobs, applications, quarantine, constraints
    finally:
        connection.close()
