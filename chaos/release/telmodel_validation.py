"""Optional validation against the pinned ska-telmodel package.

This adapter is deliberately isolated: importing the simulator never requires the
SKAO package index. Results are diagnostic only and do not replace simulator rules.
"""
from __future__ import annotations

from typing import Any


def validate_pinned_payloads(payloads: dict[str, dict[str, Any]]) -> dict[str, Any]:
    try:
        from ska_telmodel import schema as telmodel_schema  # type: ignore[import-not-found]
    except ImportError:
        return {"available": False, "package": "ska-telmodel==1.33.0",
                "message": "Optional dependency not installed; simulator rules remain active.", "results": []}

    validator = getattr(telmodel_schema, "validate", None)
    if not callable(validator):
        return {"available": True, "package": "ska-telmodel (unknown version)",
                "message": "ska_telmodel.schema.validate is unavailable in this installation.", "results": []}

    results = []
    for command, payload in payloads.items():
        try:
            outcome = validator(None, payload, 1)
            results.append({"command": command, "status": "VALID", "detail": str(outcome or "Validation passed")})
        except Exception as exc:  # schema library exposes several validation exception types
            results.append({"command": command, "status": "INVALID", "detail": f"{type(exc).__name__}: {exc}"})
    return {"available": True, "package": "ska-telmodel==1.33.0",
            "message": "External schema validation is diagnostic; simulator rules are still evaluated separately.",
            "results": results}
