"""Split and run SQL scripts that contain dollar-quoted function bodies."""

from __future__ import annotations

from pathlib import Path


def split_sql(script: str) -> list[str]:
    statements: list[str] = []
    buf: list[str] = []
    i = 0
    length = len(script)
    dollar: str | None = None
    in_single = False

    while i < length:
        ch = script[i]
        if dollar is not None:
            if script.startswith(dollar, i):
                buf.append(dollar)
                i += len(dollar)
                dollar = None
                continue
            buf.append(ch)
            i += 1
            continue
        if in_single:
            buf.append(ch)
            if ch == "'":
                if i + 1 < length and script[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_single = False
            i += 1
            continue
        if ch == "-" and i + 1 < length and script[i + 1] == "-":
            end = script.find("\n", i)
            if end == -1:
                break
            i = end + 1
            buf.append("\n")
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == "$":
            j = i + 1
            while j < length and (script[j].isalnum() or script[j] == "_"):
                j += 1
            if j < length and script[j] == "$":
                dollar = script[i : j + 1]
                buf.append(dollar)
                i = j + 1
                continue
        if ch == ";":
            statement = "".join(buf).strip()
            if statement:
                statements.append(statement)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def apply_sql(connection, script: str) -> None:
    for statement in split_sql(script):
        _execute(connection, statement)


def apply_sql_file(connection, path: str | Path) -> None:
    apply_sql(connection, Path(path).read_text())


def _execute(connection, statement: str):
    if hasattr(connection, "cursor"):
        with connection.cursor() as cursor:
            cursor.execute(statement)
            return
    connection.exec_driver_sql(statement)
