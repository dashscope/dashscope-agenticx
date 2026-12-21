# -*- coding: utf-8 -*-
"""Fixed registered programs for the reference-environment demo (B4).

The reference backend runs ONLY declared programs against a persistent
in-memory workspace — never arbitrary model-generated code. schema-validate-v1
is a read-only jsonschema validation of a parcel status payload; it inspects
the payload and returns a verdict without mutating the workspace or record.
This is a reference environment, NOT a production isolation sandbox (T10b).
"""

from __future__ import annotations

import jsonschema

PROGRAM_REF = "schema-validate-v1"

TICKET_PAYLOAD_SCHEMA = {
    "type": "object",
    "required": ["ticket_id", "owner_team", "version"],
    "additionalProperties": False,
    "properties": {
        "ticket_id": {"type": "string", "minLength": 1},
        "owner_team": {"type": "string", "minLength": 1},
        "version": {"type": "integer", "minimum": 1},
    },
}


def schema_validate_v1(_workspace: dict, inputs: dict) -> dict:
    """Read-only validation; the workspace is inspected, never written."""
    validator = jsonschema.Draft202012Validator(TICKET_PAYLOAD_SCHEMA)
    errors = sorted(
        validator.iter_errors(inputs.get("payload")),
        key=lambda err: list(err.path),
    )
    return {
        "program_ref": PROGRAM_REF,
        "valid": not errors,
        "errors": [err.message for err in errors],
    }


__all__ = ["PROGRAM_REF", "TICKET_PAYLOAD_SCHEMA", "schema_validate_v1"]
