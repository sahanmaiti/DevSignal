"""Create one client account and print its API key once.

Usage: python -m api.provision --email person@example.com --password '...'
"""

import argparse
import sys

from config.settings import require_api_secrets

require_api_secrets()

from api.auth import provision_client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create a client account and print its API key once."
    )
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    args = parser.parse_args(argv)
    try:
        raw_key = provision_client(args.email, args.password)
    except Exception as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        print(f"Could not provision client: {detail}", file=sys.stderr)
        return 1
    print(raw_key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
