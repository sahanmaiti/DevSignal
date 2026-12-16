"""Normalized public-schema fingerprints. Ignores owners, OIDs, tablespaces, and alembic_version."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

FINGERPRINT_PATH = Path(__file__).with_name("schema_fingerprints.json")

_COLUMNS = """
SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod),
       a.attnotnull, pg_get_expr(ad.adbin, ad.adrelid)
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_attrdef ad ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum
WHERE n.nspname = 'public'
  AND c.relkind = 'r'
  AND a.attnum > 0
  AND NOT a.attisdropped
  AND c.relname <> 'alembic_version'
"""

_CONSTRAINTS = """
SELECT c.relname, con.conname, con.contype, pg_get_constraintdef(con.oid, true)
FROM pg_constraint con
JOIN pg_class c ON c.oid = con.conrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind = 'r'
  AND c.relname <> 'alembic_version'
"""

_INDEXES = """
SELECT indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public'
  AND tablename <> 'alembic_version'
"""

_TRIGGERS = """
SELECT t.tgname, pg_get_triggerdef(t.oid, true)
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND NOT t.tgisinternal
  AND c.relname <> 'alembic_version'
"""

_FUNCTIONS = """
SELECT p.proname, pg_get_function_identity_arguments(p.oid), pg_get_functiondef(p.oid)
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
  AND p.prokind = 'f'
  AND NOT EXISTS (
      SELECT 1 FROM pg_depend d
      WHERE d.objid = p.oid AND d.deptype = 'e'
  )
"""

_VIEWS = """
SELECT c.relname, pg_get_viewdef(c.oid, true)
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind = 'v'
  AND c.relname <> 'alembic_version'
"""


class UnsafeSchemaError(RuntimeError):
    pass


def _cell(value) -> str:
    if value is None:
        return ""
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")


def _rows(connection, sql: str) -> list[tuple]:
    if hasattr(connection, "cursor"):
        with connection.cursor() as cursor:
            cursor.execute(sql)
            return cursor.fetchall()
    result = connection.exec_driver_sql(sql)
    return result.fetchall()


def catalog_lines(connection) -> list[str]:
    lines: list[str] = []
    for table, column, data_type, not_null, default in _rows(connection, _COLUMNS):
        lines.append(
            "column\t"
            + "\t".join(_cell(part) for part in (table, column, data_type, not_null, default))
        )
    for table, name, contype, definition in _rows(connection, _CONSTRAINTS):
        lines.append(
            "constraint\t"
            + "\t".join(_cell(part) for part in (table, name, contype, definition))
        )
    for name, definition in _rows(connection, _INDEXES):
        lines.append("index\t" + "\t".join(_cell(part) for part in (name, definition)))
    for name, definition in _rows(connection, _TRIGGERS):
        lines.append("trigger\t" + "\t".join(_cell(part) for part in (name, definition)))
    for name, arguments, definition in _rows(connection, _FUNCTIONS):
        lines.append(
            "function\t" + "\t".join(_cell(part) for part in (name, arguments, definition))
        )
    for name, definition in _rows(connection, _VIEWS):
        lines.append("view\t" + "\t".join(_cell(part) for part in (name, definition)))
    lines.sort()
    return lines


def fingerprint(connection) -> str:
    payload = "\n".join(catalog_lines(connection))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_fingerprints() -> dict[str, str]:
    return json.loads(FINGERPRINT_PATH.read_text())


def catalog_diff(left: list[str], right: list[str]) -> str:
    left_set = set(left)
    right_set = set(right)
    only_left = sorted(left_set - right_set)
    only_right = sorted(right_set - left_set)
    parts = []
    if only_left:
        parts.append("only left:\n" + "\n".join(only_left[:40]))
    if only_right:
        parts.append("only right:\n" + "\n".join(only_right[:40]))
    return "\n".join(parts)
