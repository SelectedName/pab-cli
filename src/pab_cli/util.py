from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
from datetime import UTC, datetime
from typing import Any

SCHEMA_VERSION = "1"


def utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def runtime_clock():
    """Return the system clock, or the internal deterministic harness clock."""
    fixed = os.environ.get("PAB_CLI_INTERNAL_CLOCK")
    if not fixed:
        return utc_now
    try:
        value = parse_time(fixed)
    except ValueError:
        print("warning: ignoring invalid PAB_CLI_INTERNAL_CLOCK", file=sys.stderr)
        return utc_now
    return lambda: value


def rfc3339(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest(value: Any) -> str:
    return hashlib.sha256(stable_json(value).encode()).hexdigest()


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def encode_cursor(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


def decode_cursor(value: str) -> str:
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
    except Exception as exc:
        from pab_cli.errors import invalid

        raise invalid("cursor 格式无效") from exc


def mask(value: str, left: int = 4, right: int = 4) -> str:
    if len(value) <= left + right:
        return "*" * len(value)
    return f"{value[:left]}{'*' * (len(value) - left - right)}{value[-right:]}"
