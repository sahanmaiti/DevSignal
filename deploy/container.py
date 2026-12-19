"""Image entrypoint. Replaces the process so PID 1 receives SIGTERM."""

from __future__ import annotations

import os
import sys


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help"}:
        print(
            "usage: python -m deploy.container {api|migrate|pipeline} [args...]",
            file=sys.stderr,
        )
        raise SystemExit(2)
    command = args[0]
    if command == "api":
        port = os.environ.get("PORT", "8000")
        if not port.isdigit() or not (1 <= int(port) <= 65535):
            print("PORT must be an integer from 1 to 65535.", file=sys.stderr)
            raise SystemExit(2)
        os.execvp(
            sys.executable,
            [
                sys.executable,
                "-m",
                "uvicorn",
                "api.main:app",
                "--host",
                "0.0.0.0",
                "--port",
                port,
                "--workers",
                "1",
            ],
        )
    if command == "migrate":
        os.execvp(
            sys.executable,
            [sys.executable, "-m", "alembic", "upgrade", "head"],
        )
    if command == "pipeline":
        os.execvp(
            sys.executable,
            [sys.executable, "-m", "pipeline", *args[1:]],
        )
    print(f"Unknown container command {command}.", file=sys.stderr)
    raise SystemExit(2)


if __name__ == "__main__":
    main()
