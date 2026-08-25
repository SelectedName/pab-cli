from __future__ import annotations

from pab_cli.errors import PabError
from pab_cli.service import Result
from pab_cli.util import SCHEMA_VERSION, new_id, rfc3339, utc_now


def success_envelope(result: Result, request_id: str, *, as_of=None) -> dict:
    meta = {
        "request_id": request_id,
        "schema_version": SCHEMA_VERSION,
        "simulation": True,
        "side_effects": result.side_effects,
        "as_of": rfc3339(as_of or utc_now()),
        "warnings": [],
    }
    if result.audit_id:
        meta["audit_id"] = result.audit_id
    if result.replayed:
        meta["replayed"] = True
    return {"ok": True, "data": result.data, "meta": meta}


def error_envelope(error: PabError, request_id: str | None = None) -> dict:
    return {
        "ok": False,
        "error": {
            "code": error.code,
            "message": error.message,
            "retryable": error.retryable,
            "details": error.details,
        },
        "meta": {
            "request_id": request_id or new_id("req"),
            "schema_version": SCHEMA_VERSION,
            "simulation": True,
        },
    }
