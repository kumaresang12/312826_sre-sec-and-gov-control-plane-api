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
    response.ok = status_code < 400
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
        url = "http://opa.test:8181/v1/data/data/v1/tenants/tenant-1/waiver/asset_waiver/asset-123"
        patch_request.assert_called_once_with(
            url,
            json=[{"op": "add", "path": "/-", "value": expected_entry}],
            headers={"Content-Type": "application/json-patch+json"},
            timeout=30,
        )

    def test_sync_policy_waiver_falls_back_to_put_when_array_missing(self, adapter):
        """PATCH /- fails (array absent) → PUT [entry] creates the array at the resource URL."""
        entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T00:00:00Z",
            "approved_by": "approver@example.com",
        }

        put_response = _response(204)
        put_response.raise_for_status.side_effect = None

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.patch",
            return_value=_response(404),
        ), patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.put",
            return_value=put_response,
        ) as put_request:
            result = adapter.sync_policy_waiver("tenant-1", "asset", "asset-123", entry)

        assert result["waiver_id"] == "waiver-1"
        url = "http://opa.test:8181/v1/data/data/v1/tenants/tenant-1/waiver/asset_waiver/asset-123"
        put_request.assert_called_once_with(
            url,
            json=[result],
            headers={"Content-Type": "application/json"},
            timeout=30,
        )

    def test_sync_policy_waiver_with_retryable_put_exhausted_raises_runtime_error(self, adapter):
        """PATCH 404 on every attempt, PUT always 503 → RuntimeError after all retries."""
        entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T00:00:00Z",
            "approved_by": "approver@example.com",
        }

        with patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.patch",
            return_value=_response(404),
        ), patch(
            "data.policyManagers.opa.opaPolicyManagerAdapter.requests.put",
            return_value=_response(503),
        ), patch("data.policyManagers.opa.opaPolicyManagerAdapter.time.sleep"):
            with pytest.raises(RuntimeError, match="OPA waiver sync failed after 3 attempts"):
                adapter.sync_policy_waiver("tenant-1", "asset", "asset-123", entry)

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


# ---------------------------------------------------------------------------
# remove_policy_waiver
# ---------------------------------------------------------------------------


class TestOpaPolicyManagerAdapterRemovePolicyWaiver:
    """Tests for OpaPolicyManagerAdapter.remove_policy_waiver."""

    def test_remove_filters_waiver_from_existing_array(self, adapter):
        """When multiple waivers exist, only the target waiver_id is removed."""
        existing = [
            {"waiver_id": "w-keep", "approved_by": "u1"},
            {"waiver_id": "w-remove", "approved_by": "u2"},
        ]
        get_resp = _response(200, {"result": existing})
        put_resp = _response(200)

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests") as mock_req:
            mock_req.get.return_value = get_resp
            mock_req.put.return_value = put_resp
            mock_req.RequestException = requests.RequestException
            adapter.remove_policy_waiver("tenant-1", "connector", "res-1", "w-remove")

        mock_req.put.assert_called_once()
        put_data = mock_req.put.call_args.kwargs.get("json") or mock_req.put.call_args[1].get("json")
        assert len(put_data) == 1
        assert put_data[0]["waiver_id"] == "w-keep"

    def test_remove_deletes_key_when_array_becomes_empty(self, adapter):
        """When the removed waiver was the only entry, DELETE the resource key."""
        existing = [{"waiver_id": "w-only", "approved_by": "u1"}]
        get_resp = _response(200, {"result": existing})
        del_resp = _response(204)

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests") as mock_req:
            mock_req.get.return_value = get_resp
            mock_req.delete.return_value = del_resp
            mock_req.RequestException = requests.RequestException
            adapter.remove_policy_waiver("tenant-1", "connector", "res-1", "w-only")

        mock_req.delete.assert_called_once()
        mock_req.put.assert_not_called()

    def test_remove_noop_when_opa_returns_404(self, adapter):
        """When OPA returns 404, there's nothing to remove — no error raised."""
        get_resp = _response(404)

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests") as mock_req:
            mock_req.get.return_value = get_resp
            mock_req.RequestException = requests.RequestException
            adapter.remove_policy_waiver("tenant-1", "connector", "res-1", "w-1")

        mock_req.put.assert_not_called()
        mock_req.delete.assert_not_called()

    def test_remove_noop_when_opa_returns_empty_result(self, adapter):
        """When OPA returns 200 with empty/null result, nothing to remove."""
        get_resp = _response(200, {"result": None})

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests") as mock_req:
            mock_req.get.return_value = get_resp
            mock_req.RequestException = requests.RequestException
            adapter.remove_policy_waiver("tenant-1", "connector", "res-1", "w-1")

        mock_req.put.assert_not_called()
        mock_req.delete.assert_not_called()

    def test_remove_raises_on_get_network_failure(self, adapter):
        """Network failure during GET raises PolicyRetrievalError."""
        from data.policyManagers.opa.opaPolicyManagerAdapter import PolicyRetrievalError

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests") as mock_req:
            mock_req.get.side_effect = requests.RequestException("connection refused")
            mock_req.RequestException = requests.RequestException
            with pytest.raises(PolicyRetrievalError, match="Failed to read OPA waiver data"):
                adapter.remove_policy_waiver("tenant-1", "connector", "res-1", "w-1")

    def test_remove_raises_on_non_200_get_response(self, adapter):
        """Non-200/non-404 GET response raises PolicyRetrievalError."""
        from data.policyManagers.opa.opaPolicyManagerAdapter import PolicyRetrievalError

        get_resp = _response(500)

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests") as mock_req:
            mock_req.get.return_value = get_resp
            mock_req.RequestException = requests.RequestException
            with pytest.raises(PolicyRetrievalError, match="OPA returned HTTP 500"):
                adapter.remove_policy_waiver("tenant-1", "connector", "res-1", "w-1")

    def test_remove_raises_on_put_network_failure(self, adapter):
        """Network failure during PUT raises PolicyRetrievalError."""
        from data.policyManagers.opa.opaPolicyManagerAdapter import PolicyRetrievalError

        existing = [
            {"waiver_id": "w-keep", "approved_by": "u1"},
            {"waiver_id": "w-remove", "approved_by": "u2"},
        ]
        get_resp = _response(200, {"result": existing})

        with patch("data.policyManagers.opa.opaPolicyManagerAdapter.requests") as mock_req:
            mock_req.get.return_value = get_resp
            mock_req.put.side_effect = requests.RequestException("timeout")
            mock_req.RequestException = requests.RequestException
            with pytest.raises(PolicyRetrievalError, match="Failed to update OPA waiver data"):
                adapter.remove_policy_waiver("tenant-1", "connector", "res-1", "w-remove")

    @pytest.mark.parametrize("tenant,waiver_type,resource_id,waiver_id", [
        ("", "connector", "res-1", "w-1"),
        ("t-1", "", "res-1", "w-1"),
        ("t-1", "connector", "", "w-1"),
        ("t-1", "connector", "res-1", ""),
    ])
    def test_remove_raises_value_error_for_missing_params(
        self, adapter, tenant, waiver_type, resource_id, waiver_id
    ):
        with pytest.raises(ValueError):
            adapter.remove_policy_waiver(tenant, waiver_type, resource_id, waiver_id)
