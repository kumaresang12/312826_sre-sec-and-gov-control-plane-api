from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from utils.waiverOpaMapper import (
    _get_field,
    _require_field,
    _to_json_value,
    build_opa_waiver_entry,
)


class MappingRow:
    def __init__(self, values):
        self._values = values

    def get(self, field_name):
        return self._values.get(field_name)


def _waiver_row(**overrides):
    row = {
        "waiver_id": UUID("550e8400-e29b-41d4-a716-446655440000"),
        "expires_at": datetime(2026, 5, 1, 12, 30, tzinfo=timezone(timedelta(hours=8))),
        "approved_by": "approver@example.com",
        "scope_resource_type": "asset",
        "scope_action": "read",
        "requested_by": "requester@example.com",
        "approved_at": datetime(2026, 4, 30, 9, 0),
        "justification": "business exception",
        "scope_classification": "confidential",
        "scope_region": "ap-southeast-1",
        "evidence_refs": ["evidence-1"],
    }
    row.update(overrides)
    return row


class TestWaiverOpaMapperHelpers:
    def test_get_field_with_dict_returns_value(self):
        assert _get_field({"waiver_id": "waiver-1"}, "waiver_id") == "waiver-1"

    def test_get_field_with_mapping_like_row_returns_value(self):
        assert _get_field(MappingRow({"waiver_id": "waiver-1"}), "waiver_id") == "waiver-1"

    def test_get_field_with_object_attribute_returns_value(self):
        row = SimpleNamespace(waiver_id="waiver-1")

        assert _get_field(row, "waiver_id") == "waiver-1"

    def test_get_field_with_missing_field_returns_none(self):
        assert _get_field(SimpleNamespace(), "waiver_id") is None

    def test_to_json_value_with_naive_datetime_returns_utc_zulu_string(self):
        assert _to_json_value(datetime(2026, 4, 30, 9, 0)) == "2026-04-30T09:00:00Z"

    def test_to_json_value_with_aware_datetime_converts_to_utc_zulu_string(self):
        value = datetime(2026, 5, 1, 12, 30, tzinfo=timezone(timedelta(hours=8)))

        assert _to_json_value(value) == "2026-05-01T04:30:00Z"

    def test_to_json_value_with_uuid_returns_string(self):
        value = UUID("550e8400-e29b-41d4-a716-446655440000")

        assert _to_json_value(value) == "550e8400-e29b-41d4-a716-446655440000"

    def test_to_json_value_with_unrelated_uuid_named_class_returns_value_unchanged(self):
        class UUID:
            pass

        value = UUID()

        assert _to_json_value(value) is value

    def test_to_json_value_with_plain_value_returns_value_unchanged(self):
        assert _to_json_value(["evidence-1"]) == ["evidence-1"]

    def test_require_field_with_present_value_returns_value(self):
        assert _require_field({"waiver_id": "waiver-1"}, "waiver_id") == "waiver-1"

    @pytest.mark.parametrize("missing_value", [None, ""])
    def test_require_field_with_missing_value_raises_value_error(self, missing_value):
        with pytest.raises(ValueError, match="waiver row missing required field: waiver_id"):
            _require_field({"waiver_id": missing_value}, "waiver_id")


class TestBuildOpaWaiverEntry:
    def test_build_opa_waiver_entry_with_complete_dict_maps_required_and_optional_fields(self):
        result = build_opa_waiver_entry(_waiver_row())

        assert result == {
            "waiver_id": "550e8400-e29b-41d4-a716-446655440000",
            "expires_at": "2026-05-01T04:30:00Z",
            "approved_by": "approver@example.com",
            "scope_resource_type": "asset",
            "action": "read",
            "requester": "requester@example.com",
            "approved_time": "2026-04-30T09:00:00Z",
            "justification": "business exception",
            "classification": "confidential",
            "region": "ap-southeast-1",
            "evidence_refs": ["evidence-1"],
        }

    def test_build_opa_waiver_entry_with_object_row_maps_attributes(self):
        row = SimpleNamespace(**_waiver_row(scope_classification=None, scope_region=None, evidence_refs=None))

        result = build_opa_waiver_entry(row)

        assert result["waiver_id"] == "550e8400-e29b-41d4-a716-446655440000"
        assert result["approved_time"] == "2026-04-30T09:00:00Z"
        assert "classification" not in result
        assert "region" not in result
        assert "evidence_refs" not in result

    def test_build_opa_waiver_entry_with_mapping_like_row_maps_get_values(self):
        result = build_opa_waiver_entry(MappingRow(_waiver_row()))

        assert result["action"] == "read"
        assert result["requester"] == "requester@example.com"

    def test_build_opa_waiver_entry_with_missing_required_field_raises_value_error(self):
        with pytest.raises(ValueError, match="waiver row missing required field: approved_at"):
            build_opa_waiver_entry(_waiver_row(approved_at=None))

    def test_build_opa_waiver_entry_with_empty_required_field_raises_value_error(self):
        with pytest.raises(ValueError, match="waiver row missing required field: justification"):
            build_opa_waiver_entry(_waiver_row(justification=""))
