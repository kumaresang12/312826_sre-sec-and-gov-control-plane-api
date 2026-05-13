from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock, patch

import pytest
import requests

from data.policyManagers.opa.opaPolicyManagerAdapter import (
    OpaPolicyManagerAdapter,
    _is_retryable_response,
    _normalize_utc_iso8601,
    _sleep_before_retry,
    _waiver_rule_name,
)


def _response(status_code: int, json_body: dict | None = None) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = json_body or {}
    response.raise_for_status.return_value = None
    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(
            f"HTTP {status_code}", response=response
        )
    return response


@pytest.fixture
def adapter():
    with patch(
        "data.policyManagers.opa.opaPolicyManagerAdapter.get_config",
        return_value={"opa": {"url": "http://opa.test:8181"}},
    ):
        return OpaPolicyManagerAdapter()


class TestOpaPolicyManagerAdapterHelpers:
    def test_waiver_rule_name_without_suffix_adds_waiver_suffix(self):
        assert _waiver_rule_name("asset") == "asset_waiver"

    def test_waiver_rule_name_with_suffix_returns_original_value(self):
        assert _waiver_rule_name("asset_waiver") == "asset_waiver"

    def test_normalize_utc_iso8601_with_offset_string_returns_utc_zulu_string(self):
        assert _normalize_utc_iso8601("2026-05-01T12:30:00+08:00") == "2026-05-01T04:30:00Z"

    def test_normalize_utc_iso8601_with_naive_datetime_assumes_utc(self):
        assert _normalize_utc_iso8601(datetime(2026, 5, 1, 12, 30)) == "2026-05-01T12:30:00Z"

    def test_normalize_utc_iso8601_with_aware_datetime_converts_to_utc(self):
        value = datetime(2026, 5, 1, 12, 30, tzinfo=timezone(timedelta(hours=8)))

        assert _normalize_utc_iso8601(value) == "2026-05-01T04:30:00Z"

    def test_normalize_utc_iso8601_with_none_returns_none(self):
        assert _normalize_utc_iso8601(None) is None

    def test_normalize_utc_iso8601_with_unsupported_type_raises_value_error(self):
        with pytest.raises(ValueError, match="Timestamp values must be strings or datetime instances"):
            _normalize_utc_iso8601(123)

    def test_is_retryable_response_with_retryable_status_returns_true(self):
        assert _is_retryable_response(_response(503)) is True

    def test_is_retryable_response_with_non_retryable_status_returns_false(self):
        assert _is_retryable_response(_response(400)) is False

    def test_sleep_before_retry_uses_exponential_backoff_seconds(self):
        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.time.sleep") as sleep:
            _sleep_before_retry(2)

        sleep.assert_called_once_with(0.8)


class TestOpaPolicyManagerAdapterSyncPolicyWaiver:
    def test_sync_policy_waiver_appends_to_existing_array_with_json_patch(self, adapter):
        entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T12:30:00+08:00",
            "approved_by": "approver@example.com",
            "approved_time": datetime(2026, 4, 30, 9, 0),
        }
        patch_response = _response(200)

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests.patch", return_value=patch_response) as patch_request:
            result = adapter.sync_policy_waiver("tenant-1", "asset", "asset-123", entry)

        expected_entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T04:30:00Z",
            "approved_by": "approver@example.com",
            "approved_time": "2026-04-30T09:00:00Z",
        }
        assert result == expected_entry
        url = "http://opa.test:8181/v1/data/data/v1/tenants/tenant-1/waiver/asset_waiver"
        patch_request.assert_called_once_with(
            url,
            json=[{"op": "add", "path": "/asset-123/-", "value": expected_entry}],
            headers={"Content-Type": "application/json-patch+json"},
            timeout=30,
        )

    def test_sync_policy_waiver_falls_back_to_init_patch_when_array_missing(self, adapter):
        entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T00:00:00Z",
            "approved_by": "approver@example.com",
        }

        append_response = _response(404)
        init_response = _response(200)

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.patch",
            side_effect=[append_response, init_response],
        ) as patch_request:
            result = adapter.sync_policy_waiver("tenant-1", "asset", "asset-123", entry)

        assert result["waiver_id"] == "waiver-1"
        assert patch_request.call_count == 2
        assert patch_request.call_args_list[0].kwargs["json"] == [
            {"op": "add", "path": "/asset-123/-", "value": result}
        ]
        assert patch_request.call_args_list[1].kwargs["json"] == [
            {"op": "add", "path": "/asset-123", "value": [result]}
        ]

    def test_sync_policy_waiver_with_retryable_patch_exhausted_raises_runtime_error(self, adapter):
        entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T00:00:00Z",
            "approved_by": "approver@example.com",
        }

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests.patch", return_value=_response(503)), \
             patch("data.policyManagers.opa.opaPolicyManagerAdapter.time.sleep"):
            with pytest.raises(RuntimeError, match="OPA waiver sync failed after 3 attempts"):
                adapter.sync_policy_waiver("tenant-1", "asset", "asset-123", entry)

    def test_sync_policy_waiver_with_non_retryable_patch_status_fails_fast(self, adapter):
        entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T00:00:00Z",
            "approved_by": "approver@example.com",
        }

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests.patch", return_value=_response(401)) as put, \
             patch("data.policyManagers.opa.opaPolicyManagerAdapter.time.sleep") as sleep:
            with pytest.raises(requests.HTTPError):
                adapter.sync_policy_waiver("tenant-1", "asset", "asset-123", entry)

        assert put.call_count == 1
        assert sleep.call_count == 0

    @pytest.mark.parametrize(
        "tenant, waiver_type, resource_id",
        [
            ("tenant/one", "asset", "asset-123"),
            ("tenant-1", "asset/../evil", "asset-123"),
            ("..", "asset", "asset-123"),
            ("tenant-1", "asset", "asset/../evil"),
        ],
    )
    def test_sync_policy_waiver_rejects_unsafe_path_segments(self, adapter, tenant, waiver_type, resource_id):
        entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T00:00:00Z",
            "approved_by": "approver@example.com",
        }

        with pytest.raises(ValueError, match="unsafe path characters|required"):
            adapter.sync_policy_waiver(tenant, waiver_type, resource_id, entry)

    def test_sync_policy_waiver_with_network_failure_after_retries_raises_request_exception(self, adapter):
        entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T00:00:00Z",
            "approved_by": "approver@example.com",
        }

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.patch",
            side_effect=requests.ConnectionError("unreachable"),
        ), patch("data.policyManagers.opa.opaPolicyManagerAdapter.time.sleep"):
            with pytest.raises(requests.ConnectionError, match="unreachable"):
                adapter.sync_policy_waiver("tenant-1", "asset", "asset-123", entry)

    @pytest.mark.parametrize(
        "tenant, waiver_type, resource_id, waiver_entry, expected_message",
        [
            ("", "asset", "asset-123", {}, "tenant is required"),
            ("tenant-1", "", "asset-123", {}, "waiver_type is required"),
            ("tenant-1", "asset", "", {}, "resource_id is required"),
            ("tenant-1", "asset", "asset-123", None, "waiver_entry must be a dictionary"),
            (
                "tenant-1",
                "asset",
                "asset-123",
                {"waiver_id": "waiver-1", "expires_at": "2026-05-01T00:00:00Z"},
                "waiver_entry missing required fields: approved_by",
            ),
        ],
    )
    def test_sync_policy_waiver_with_invalid_input_raises_value_error(
        self, adapter, tenant, waiver_type, resource_id, waiver_entry, expected_message
    ):
        with pytest.raises(ValueError, match=expected_message):
            adapter.sync_policy_waiver(tenant, waiver_type, resource_id, waiver_entry)


# Generated by GitHub Copilot
class TestDeletePolicyWaiver:
    """Unit tests for OpaPolicyManagerAdapter.delete_policy_waiver."""

    _RESOURCE_URL = (
        "http://opa.test:8181/v1/data/data/v1/tenants/tenant-1/waiver/asset_waiver/asset-123"
    )

    def test_delete_policy_waiver_when_opa_returns_404_is_a_noop(self, adapter):
        """GET 404 means the array never existed — method returns without error (idempotent)."""
        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            return_value=_response(404),
        ) as mock_get, patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.put"
        ) as mock_put, patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.delete"
        ) as mock_del:
            adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-99")

        mock_get.assert_called_once_with(self._RESOURCE_URL, timeout=30)
        mock_put.assert_not_called()
        mock_del.assert_not_called()

    def test_delete_policy_waiver_when_waiver_id_not_in_array_is_a_noop(self, adapter):
        """If the waiver_id is already absent from the array, no write-back occurs."""
        existing = [{"waiver_id": "waiver-other", "expires_at": "2026-06-01T00:00:00Z"}]
        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            return_value=_response(200, {"result": existing}),
        ), patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.put"
        ) as mock_put, patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.delete"
        ) as mock_del:
            adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-99")

        mock_put.assert_not_called()
        mock_del.assert_not_called()

    def test_delete_policy_waiver_puts_filtered_array_when_entries_remain(self, adapter):
        """When other entries remain after removal, a PUT with the filtered list is issued."""
        keep = {"waiver_id": "waiver-keep", "expires_at": "2026-06-01T00:00:00Z"}
        remove = {"waiver_id": "waiver-remove", "expires_at": "2026-06-01T00:00:00Z"}
        existing = [keep, remove]

        mock_put_resp = _response(200)
        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            return_value=_response(200, {"result": existing}),
        ), patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.put",
            return_value=mock_put_resp,
        ) as mock_put, patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.delete"
        ) as mock_del:
            adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-remove")

        mock_put.assert_called_once_with(
            self._RESOURCE_URL,
            json=[keep],
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        mock_del.assert_not_called()

    def test_delete_policy_waiver_deletes_key_when_array_becomes_empty(self, adapter):
        """When the removed entry is the last one, a DELETE is issued instead of a PUT."""
        only_entry = {"waiver_id": "waiver-last", "expires_at": "2026-06-01T00:00:00Z"}

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            return_value=_response(200, {"result": [only_entry]}),
        ), patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.put"
        ) as mock_put, patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.delete",
            return_value=_response(204),
        ) as mock_del:
            adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-last")

        mock_put.assert_not_called()
        mock_del.assert_called_once_with(self._RESOURCE_URL, timeout=30)

    def test_delete_policy_waiver_delete_treats_404_as_success(self, adapter):
        """A DELETE that returns 404 (already gone) is treated as success."""
        only_entry = {"waiver_id": "waiver-last", "expires_at": "2026-06-01T00:00:00Z"}

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            return_value=_response(200, {"result": [only_entry]}),
        ), patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.delete",
            return_value=_response(404),
        ):
            # Should not raise
            adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-last")

    def test_delete_policy_waiver_raises_when_get_returns_non_200_non_404(self, adapter):
        """A non-200/non-404 GET response raises PolicyRetrievalError."""
        from data.policyManagerAdapter import PolicyRetrievalError

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            return_value=_response(500),
        ):
            with pytest.raises(PolicyRetrievalError, match="OPA returned HTTP 500"):
                adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-1")

    def test_delete_policy_waiver_raises_when_get_returns_invalid_json(self, adapter):
        """Invalid JSON in the GET response raises PolicyRetrievalError."""
        from data.policyManagerAdapter import PolicyRetrievalError

        bad_resp = MagicMock()
        bad_resp.status_code = 200
        bad_resp.json.side_effect = ValueError("no json")

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            return_value=bad_resp,
        ):
            with pytest.raises(PolicyRetrievalError, match="invalid JSON"):
                adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-1")

    def test_delete_policy_waiver_raises_when_get_network_fails(self, adapter):
        """A network error on GET raises PolicyRetrievalError."""
        from data.policyManagerAdapter import PolicyRetrievalError

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            side_effect=requests.ConnectionError("unreachable"),
        ):
            with pytest.raises(PolicyRetrievalError, match="OPA GET failed"):
                adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-1")

    def test_delete_policy_waiver_raises_when_put_writeback_fails(self, adapter):
        """A network error during the PUT write-back raises PolicyRetrievalError."""
        from data.policyManagerAdapter import PolicyRetrievalError

        keep = {"waiver_id": "waiver-keep", "expires_at": "2026-06-01T00:00:00Z"}
        remove = {"waiver_id": "waiver-remove", "expires_at": "2026-06-01T00:00:00Z"}

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.get",
            return_value=_response(200, {"result": [keep, remove]}),
        ), patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.put",
            side_effect=requests.ConnectionError("network down"),
        ):
            with pytest.raises(PolicyRetrievalError, match="OPA write-back failed"):
                adapter.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-remove")

    @pytest.mark.parametrize(
        "tenant, waiver_type, resource_id, waiver_id, expected_message",
        [
            ("", "asset", "asset-123", "waiver-1", "tenant is required"),
            ("tenant-1", "", "asset-123", "waiver-1", "waiver_type is required"),
            ("tenant-1", "asset", "", "waiver-1", "resource_id is required"),
            ("tenant-1", "asset", "asset-123", "", "waiver_id is required"),
        ],
    )
    def test_delete_policy_waiver_with_missing_required_args_raises_value_error(
        self, adapter, tenant, waiver_type, resource_id, waiver_id, expected_message
    ):
        with pytest.raises(ValueError, match=expected_message):
            adapter.delete_policy_waiver(tenant, waiver_type, resource_id, waiver_id)
