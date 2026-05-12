"""Helpers for converting waiver records into OPA waiver sync payloads."""
from datetime import datetime, timezone
from uuid import UUID
from typing import Any


def _get_field(row: Any, field_name: str) -> Any:
    if isinstance(row, dict):
        return row.get(field_name)

    if hasattr(row, "get"):
        return row.get(field_name)

    return getattr(row, field_name, None)


def _to_json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")

    if isinstance(value, UUID):
        return str(value)

    return value


def _require_field(row: Any, field_name: str) -> Any:
    value = _get_field(row, field_name)
    if value is None or value == "":
        raise ValueError(f"waiver row missing required field: {field_name}")
    return value


def build_opa_waiver_entry(waiver_row: Any) -> dict:
    """
    Convert a waiver DB row into the entry shape stored under an OPA waiver
    resource array.

    The caller should only invoke this after approval. A missing approved_at
    raises ValueError so unapproved waivers are not synced to OPA.
    """
    entry = {
        "waiver_id": _to_json_value(_require_field(waiver_row, "waiver_id")),
        "expires_at": _to_json_value(_require_field(waiver_row, "expires_at")),
        "approved_by": _to_json_value(_require_field(waiver_row, "approved_by")),
        "scope_resource_type": _to_json_value(
            _require_field(waiver_row, "scope_resource_type")
        ),
        "action": _to_json_value(_require_field(waiver_row, "scope_action")),
        "requester": _to_json_value(_require_field(waiver_row, "requested_by")),
        "approved_time": _to_json_value(_require_field(waiver_row, "approved_at")),
        "justification": _to_json_value(_require_field(waiver_row, "justification")),
    }

    optional_field_map = {
        "classification": "scope_classification",
        "region": "scope_region",
        "evidence_refs": "evidence_refs",
        "approval_evidence_refs": "approval_evidence_refs",
    }
    for opa_field, row_field in optional_field_map.items():
        value = _get_field(waiver_row, row_field)
        if value is not None:
            entry[opa_field] = _to_json_value(value)

    return entry
