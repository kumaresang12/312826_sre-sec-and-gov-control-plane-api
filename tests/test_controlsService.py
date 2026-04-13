"""
Tests for service/controlsService.py

Covers:
  - ControlNotFoundError: stores control_id, message, is Exception subclass
  - _map_control: happy path, None field coercion, missing optional keys,
      enabled flag, returns ControlDefinition
  - listControlsService:
      happy path, control_set filter (match / no match early return),
      owner filter, frequency filter, enabled=False filter,
      control_set merge (multiple sets / unmapped controls),
      pagination (page 2, beyond last page), empty result set
  - getControlService:
      happy path, not found raises ControlNotFoundError,
      no cs_rows yields empty control_set,
      multiple cs_rows merged onto single control

All DatabaseService interactions are mocked with AsyncMock — no real DB needed.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock

from service.controlsService import (
    CONTROLS_TABLE,
    CONTROL_TO_CONTROL_SET_TABLE,
    ControlNotFoundError,
    _map_control,
    get_control_service,
    list_control_service,
)
from schemas.controls import (
    ControlDefinition,
    ControlFrequency,
    ControlListResponse,
    ListControlsParams,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_row(control_id: str = "CTRL-001", **overrides) -> dict:
    """Return a minimal valid DB row dict for a control."""
    row = {
        "control_id": control_id,
        "title": "Test Control",
        "statement": "Must do X",
        "required_tests": [],
        "required_evidence": [],
        "frequency": "quarterly",
        "owner": "security-team",
        "is_active": True,
    }
    row.update(overrides)
    return row


def _make_cs_row(control_id: str, control_set: str) -> dict:
    return {"control_id": control_id, "control_set": control_set}


def _make_list_adapter(ctrl_rows: list, cs_rows: list | None = None) -> MagicMock:
    """Return an adapter mock that routes find() responses by table name."""
    cs_rows = cs_rows or []
    async def _find(table, **_kwargs):
        # return control_set join rows
        if table == CONTROL_TO_CONTROL_SET_TABLE:
            return cs_rows

        # handle controls table with basic filter, ordering and pagination
        if table == CONTROLS_TABLE:
            filters = _kwargs.get("filters") or []
            results = list(ctrl_rows)

            # Apply simple filters: is_active, owner, frequency, control_id in
            for f in filters:
                field = f.get("field")
                op = f.get("operator")
                val = f.get("value")
                if field == "control_id" and op == "in":
                    results = [r for r in results if r.get("control_id") in val]
                elif field == "is_active":
                    results = [r for r in results if r.get("is_active") == val]
                elif field == "owner":
                    results = [r for r in results if r.get("owner") == val]
                elif field == "frequency":
                    results = [r for r in results if r.get("frequency") == val]

            # ordering
            order_by = _kwargs.get("order_by")
            order_dir = _kwargs.get("order_dir", "ASC")
            if order_by:
                results = sorted(results, key=lambda r: r.get(order_by))
                if order_dir != "ASC":
                    results = list(reversed(results))

            # pagination
            offset = _kwargs.get("offset") or 0
            limit = _kwargs.get("limit")
            if limit is not None:
                results = results[offset: offset + limit]
            elif offset:
                results = results[offset:]

            return results

        return []

    async def _count(table, **_kwargs):
        if table == CONTROLS_TABLE:
            # reuse _find logic but without pagination to compute total
            rows = await _find(table, **{**_kwargs, "limit": None, "offset": 0})
            return len(rows)
        return 0

    adapter = MagicMock()
    adapter.find = AsyncMock(side_effect=_find)
    adapter.count = AsyncMock(side_effect=_count)
    return adapter


def _make_get_adapter(ctrl_rows: list) -> MagicMock:
    """Return an adapter mock whose find() returns ctrl_rows."""
    adapter = MagicMock()
    adapter.find = AsyncMock(return_value=ctrl_rows)
    return adapter


# ---------------------------------------------------------------------------
# ControlNotFoundError
# ---------------------------------------------------------------------------


class TestControlNotFoundError:
    def test_init_stores_control_id_on_instance(self):
        exc = ControlNotFoundError("CTRL-999")
        assert exc.control_id == "CTRL-999"

    def test_str_message_contains_control_id(self):
        exc = ControlNotFoundError("CTRL-999")
        assert "CTRL-999" in str(exc)

    def test_is_subclass_of_exception(self):
        assert issubclass(ControlNotFoundError, Exception)

    def test_can_be_raised_and_caught_as_exception(self):
        with pytest.raises(ControlNotFoundError) as exc_info:
            raise ControlNotFoundError("CTRL-42")
        assert exc_info.value.control_id == "CTRL-42"


# ---------------------------------------------------------------------------
# _map_control
# ---------------------------------------------------------------------------


class TestMapControl:
    def test_happy_path_maps_all_standard_fields(self):
        row = _make_row()
        result = _map_control(row)
        assert result.control_id == "CTRL-001"
        assert result.title == "Test Control"
        assert result.statement == "Must do X"
        assert result.frequency == ControlFrequency.quarterly
        assert result.owner == "security-team"
        assert result.enabled is True

    def test_none_required_tests_coerced_to_empty_list(self):
        row = _make_row(required_tests=None)
        result = _map_control(row)
        assert result.required_tests == []

    def test_none_required_evidence_coerced_to_empty_list(self):
        row = _make_row(required_evidence=None)
        result = _map_control(row)
        assert result.required_evidence == []

    def test_populated_required_tests_preserved(self):
        row = _make_row(required_tests=["test_auth_flow"])
        result = _map_control(row)
        assert result.required_tests == ["test_auth_flow"]

    def test_is_active_false_sets_enabled_false(self):
        row = _make_row(is_active=False)
        result = _map_control(row)
        assert result.enabled is False

    def test_returns_control_definition_instance(self):
        row = _make_row()
        result = _map_control(row)
        assert isinstance(result, ControlDefinition)

    def test_required_evidence_dict_list_parsed_to_model_objects(self):
        evidence = [{"type": "audit_event", "pattern": "deploy_*", "filename": "deploy_events.csv"}]
        row = _make_row(required_evidence=evidence)
        result = _map_control(row)
        assert len(result.required_evidence) == 1
        assert result.required_evidence[0].type == "audit_event"

    def test_required_evidence_with_null_reason_code_from_db_is_accepted(self):
        evidence = [{
            "type": "audit_event",
            "pattern": "policy.decision.made",
            "filter": {"reason_code": None},
            "filename": "policy_decision.csv",
        }]
        row = _make_row(required_evidence=evidence)
        result = _map_control(row)
        assert result.required_evidence[0].filter == {"reason_code": None}


# ---------------------------------------------------------------------------
# listControlsService
# ---------------------------------------------------------------------------


class TestListControlsService:

    async def test_happy_path_returns_paginated_result(self):
        ctrl_rows = [_make_row("CTRL-001")]
        adapter = _make_list_adapter(ctrl_rows=ctrl_rows)
        params = ListControlsParams()

        result = await list_control_service(adapter, params)

        assert isinstance(result, ControlListResponse)
        assert len(result.controls) == 1
        assert result.controls[0].control_id == "CTRL-001"
        assert result.pagination.total_count == 1
        assert result.pagination.total_pages == 1

    async def test_no_results_returns_empty_response_with_zero_pages(self):
        adapter = _make_list_adapter(ctrl_rows=[])
        params = ListControlsParams()

        result = await list_control_service(adapter, params)

        assert result.controls == []
        assert result.pagination.total_count == 0
        assert result.pagination.total_pages == 0

    async def test_control_set_filter_no_cs_rows_short_circuits_without_controls_query(self):
        adapter = _make_list_adapter(ctrl_rows=[], cs_rows=[])
        params = ListControlsParams(control_set="SOC2")

        result = await list_control_service(adapter, params)

        assert result.controls == []
        assert result.pagination.total_count == 0
        # Only one adapter.find call should be made (the join table query)
        assert adapter.find.call_count == 1

    async def test_control_set_filter_narrows_controls_in_python(self):
        cs_rows = [_make_cs_row("CTRL-001", "SOC2")]
        ctrl_rows = [_make_row("CTRL-001"), _make_row("CTRL-002")]
        adapter = _make_list_adapter(ctrl_rows=ctrl_rows, cs_rows=cs_rows)
        params = ListControlsParams(control_set="SOC2")

        result = await list_control_service(adapter, params)

        # CTRL-002 not in set_lookup, so it gets filtered out
        assert len(result.controls) == 1
        assert result.controls[0].control_id == "CTRL-001"

    async def test_control_set_not_included_in_list_response_items(self):
        ctrl_rows = [_make_row("CTRL-001")]
        adapter = _make_list_adapter(ctrl_rows=ctrl_rows)
        params = ListControlsParams()

        result = await list_control_service(adapter, params)

        assert "control_set" not in result.controls[0].model_dump()

    async def test_is_active_filter_always_present_in_controls_query(self):
        adapter = _make_list_adapter(ctrl_rows=[])
        params = ListControlsParams()  # enabled=True by default

        await list_control_service(adapter, params)

        controls_call = adapter.find.call_args_list[0]
        filters = controls_call.kwargs["filters"]
        is_active = next((f for f in filters if f["field"] == "is_active"), None)
        assert is_active is not None
        assert is_active["value"] is True

    async def test_enabled_false_passes_is_active_false_filter(self):
        adapter = _make_list_adapter(ctrl_rows=[])
        params = ListControlsParams(enabled=False)

        await list_control_service(adapter, params)

        controls_call = adapter.find.call_args_list[0]
        filters = controls_call.kwargs["filters"]
        is_active = next(f for f in filters if f["field"] == "is_active")
        assert is_active["value"] is False

    async def test_owner_filter_appended_to_controls_query_when_provided(self):
        adapter = _make_list_adapter(ctrl_rows=[])
        params = ListControlsParams(owner="security-team")

        await list_control_service(adapter, params)

        controls_call = adapter.find.call_args_list[0]
        filters = controls_call.kwargs["filters"]
        owner_filter = next((f for f in filters if f["field"] == "owner"), None)
        assert owner_filter is not None
        assert owner_filter["value"] == "security-team"

    async def test_owner_not_in_filters_when_not_provided(self):
        adapter = _make_list_adapter(ctrl_rows=[])
        params = ListControlsParams()  # no owner

        await list_control_service(adapter, params)

        controls_call = adapter.find.call_args_list[0]
        filters = controls_call.kwargs["filters"]
        assert not any(f["field"] == "owner" for f in filters)

    async def test_frequency_filter_appended_with_enum_value_when_provided(self):
        adapter = _make_list_adapter(ctrl_rows=[])
        params = ListControlsParams(frequency=ControlFrequency.quarterly)

        await list_control_service(adapter, params)

        controls_call = adapter.find.call_args_list[0]
        filters = controls_call.kwargs["filters"]
        freq_filter = next((f for f in filters if f["field"] == "frequency"), None)
        assert freq_filter is not None
        assert freq_filter["value"] == "quarterly"

    async def test_pagination_page_2_slices_correct_rows(self):
        ctrl_rows = [_make_row(f"CTRL-{i:03d}") for i in range(1, 6)]
        adapter = _make_list_adapter(ctrl_rows=ctrl_rows)
        params = ListControlsParams(page=2, page_size=2)

        result = await list_control_service(adapter, params)

        assert len(result.controls) == 2
        assert result.controls[0].control_id == "CTRL-003"
        assert result.controls[1].control_id == "CTRL-004"
        assert result.pagination.total_count == 5
        assert result.pagination.total_pages == 3

    async def test_pagination_page_beyond_results_returns_empty_controls(self):
        ctrl_rows = [_make_row("CTRL-001")]
        adapter = _make_list_adapter(ctrl_rows=ctrl_rows)
        params = ListControlsParams(page=5, page_size=50)

        result = await list_control_service(adapter, params)

        assert result.controls == []
        assert result.pagination.total_count == 1

    async def test_total_pages_calculated_correctly_with_remainder(self):
        ctrl_rows = [_make_row(f"CTRL-{i:03d}") for i in range(1, 6)]
        adapter = _make_list_adapter(ctrl_rows=ctrl_rows)
        params = ListControlsParams(page=1, page_size=2)

        result = await list_control_service(adapter, params)

        # 5 items, page_size 2 → ceil(5/2) = 3 pages
        assert result.pagination.total_pages == 3

    async def test_multiple_controls_are_returned_without_control_set(self):
        ctrl_rows = [_make_row("CTRL-001"), _make_row("CTRL-002")]
        adapter = _make_list_adapter(ctrl_rows=ctrl_rows)
        params = ListControlsParams()

        result = await list_control_service(adapter, params)

        assert [c.control_id for c in result.controls] == ["CTRL-001", "CTRL-002"]
        assert all("control_set" not in c.model_dump() for c in result.controls)

    async def test_cs_filter_query_sends_control_set_filter_value(self):
        cs_rows = [_make_cs_row("CTRL-001", "SOC2")]
        ctrl_rows = [_make_row("CTRL-001")]
        adapter = _make_list_adapter(ctrl_rows=ctrl_rows, cs_rows=cs_rows)
        params = ListControlsParams(control_set="SOC2")

        await list_control_service(adapter, params)

        cs_call = adapter.find.call_args_list[0]
        assert cs_call.args[0] == CONTROL_TO_CONTROL_SET_TABLE
        cs_filters = cs_call.kwargs["filters"]
        assert any(f["field"] == "control_set" and f["value"] == "SOC2" for f in cs_filters)


# ---------------------------------------------------------------------------
# getControlService
# ---------------------------------------------------------------------------


class TestGetControlService:

    async def test_happy_path_returns_control_definition(self):
        row = _make_row("CTRL-001")
        adapter = _make_get_adapter([row])

        result = await get_control_service(adapter, "CTRL-001")

        assert isinstance(result, ControlDefinition)
        assert result.control_id == "CTRL-001"
        assert "control_set" not in result.model_dump()

    async def test_not_found_raises_control_not_found_error(self):
        adapter = _make_get_adapter(ctrl_rows=[])

        with pytest.raises(ControlNotFoundError) as exc_info:
            await get_control_service(adapter, "CTRL-999")

        assert exc_info.value.control_id == "CTRL-999"

    async def test_not_found_does_not_query_join_table(self):
        """When control row is missing, cs lookup should not be attempted."""
        adapter = _make_get_adapter(ctrl_rows=[])

        with pytest.raises(ControlNotFoundError):
            await get_control_service(adapter, "CTRL-999")

        assert adapter.find.call_count == 1

    async def test_controls_table_queried_with_correct_filter(self):
        row = _make_row("CTRL-001")
        adapter = _make_get_adapter([row])

        await get_control_service(adapter, "CTRL-001")

        first_call = adapter.find.call_args_list[0]
        assert first_call.args[0] == CONTROLS_TABLE
        filters = first_call.kwargs["filters"]
        assert any(
            f["field"] == "control_id" and f["value"] == "CTRL-001"
            for f in filters
        )

    async def test_found_control_queries_only_controls_table_once(self):
        row = _make_row("CTRL-001")
        adapter = _make_get_adapter([row])
        await get_control_service(adapter, "CTRL-001")
        assert adapter.find.call_count == 1

    async def test_all_control_fields_populated_from_row(self):
        row = _make_row(
            "CTRL-XYZ",
            title="Encryption at Rest",
            statement="Data must be encrypted",
            frequency="annual",
            owner="data-team",
            is_active=False,
        )
        adapter = _make_get_adapter([row])

        result = await get_control_service(adapter, "CTRL-XYZ")

        assert result.title == "Encryption at Rest"
        assert result.statement == "Data must be encrypted"
        assert result.frequency == ControlFrequency.annual
        assert result.owner == "data-team"
        assert result.enabled is False
