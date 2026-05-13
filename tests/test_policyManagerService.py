"""
Unit tests for service.policyManagerService.

Covers:
  - PolicyManagerService.get_policy              (existing method)
  - PolicyManagerService.get_policy_bundle_revision (new method, diff change)
"""
import pytest
from unittest.mock import MagicMock

from data.policyManagerAdapter import PolicyRetrievalError
from service.policyManagerService import PolicyManagerService, PolicyManagerServiceError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _service(adapter: MagicMock) -> PolicyManagerService:
    """Return a PolicyManagerService wired to the supplied mock adapter."""
    return PolicyManagerService(adapter=adapter)


# ===========================================================================
# get_policy
# ===========================================================================

class TestGetPolicy:
    """Tests for PolicyManagerService.get_policy (pre-existing method)."""

    def test_get_policy_happy_path_returns_adapter_result(self):
        """Returns whatever the underlying adapter returns."""
        adapter = MagicMock()
        adapter.get_policy.return_value = {"result": {"allow": True}}
        svc = _service(adapter)

        result = svc.get_policy("tenant-1", "authz/v1/decision")

        assert result == {"result": {"allow": True}}
        adapter.get_policy.assert_called_once_with("tenant-1", "authz/v1/decision")

    def test_get_policy_raises_service_error_on_retrieval_failure(self):
        """PolicyRetrievalError from the adapter is wrapped in PolicyManagerServiceError."""
        adapter = MagicMock()
        adapter.get_policy.side_effect = PolicyRetrievalError("OPA unreachable")
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError, match="Failed to retrieve policy"):
            svc.get_policy("tenant-1", "authz/v1/decision")

    def test_get_policy_error_preserves_original_cause(self):
        """The raised PolicyManagerServiceError chains the original PolicyRetrievalError."""
        adapter = MagicMock()
        original = PolicyRetrievalError("timeout")
        adapter.get_policy.side_effect = original
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError) as exc_info:
            svc.get_policy("tenant-1", "authz/v1/decision")

        assert exc_info.value.__cause__ is original


# ===========================================================================
# get_policy_bundle_revision (new in diff)
# ===========================================================================

class TestGetPolicyBundleRevision:
    """Tests for PolicyManagerService.get_policy_bundle_revision."""

    def test_returns_revision_string_from_adapter(self):
        """Delegates to the adapter and returns the revision string unchanged."""
        adapter = MagicMock()
        adapter.get_policy_bundle_revision.return_value = "sha256-abc123"
        svc = _service(adapter)

        result = svc.get_policy_bundle_revision("tenant-1", "my-bundle")

        assert result == "sha256-abc123"

    def test_passes_tenant_id_and_bundle_name_to_adapter(self):
        """Both tenant_id and bundle_name are forwarded to the adapter verbatim."""
        adapter = MagicMock()
        adapter.get_policy_bundle_revision.return_value = "rev-1"
        svc = _service(adapter)

        svc.get_policy_bundle_revision("tenant-42", "authz-bundle")

        adapter.get_policy_bundle_revision.assert_called_once_with("tenant-42", "authz-bundle")

    def test_none_bundle_name_forwarded_to_adapter(self):
        """bundle_name=None is a valid call; the adapter receives None."""
        adapter = MagicMock()
        adapter.get_policy_bundle_revision.return_value = "rev-2"
        svc = _service(adapter)

        svc.get_policy_bundle_revision("tenant-1", None)

        adapter.get_policy_bundle_revision.assert_called_once_with("tenant-1", None)

    def test_raises_policy_manager_service_error_on_retrieval_failure(self):
        """PolicyRetrievalError from the adapter is converted to PolicyManagerServiceError."""
        adapter = MagicMock()
        adapter.get_policy_bundle_revision.side_effect = PolicyRetrievalError("OPA status endpoint unavailable")
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError, match="Failed to retrieve deployed policy version"):
            svc.get_policy_bundle_revision("tenant-1", None)

    def test_error_message_includes_original_cause(self):
        """The PolicyManagerServiceError chains the underlying PolicyRetrievalError."""
        adapter = MagicMock()
        original = PolicyRetrievalError("connection refused")
        adapter.get_policy_bundle_revision.side_effect = original
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError) as exc_info:
            svc.get_policy_bundle_revision("tenant-1", None)

        assert exc_info.value.__cause__ is original

    def test_returns_empty_string_when_adapter_returns_empty_string(self):
        """If the adapter legitimately returns an empty string, it is passed through."""
        adapter = MagicMock()
        adapter.get_policy_bundle_revision.return_value = ""
        svc = _service(adapter)

        result = svc.get_policy_bundle_revision("tenant-1", None)

        assert result == ""


class TestSyncPolicyWaiver:
    """Tests for PolicyManagerService.sync_policy_waiver."""

    def test_sync_policy_waiver_happy_path_returns_adapter_result(self):
        adapter = MagicMock()
        adapter.sync_policy_waiver.return_value = {
            "asset-123": [{"waiver_id": "waiver-1"}]
        }
        svc = _service(adapter)
        waiver_entry = {
            "waiver_id": "waiver-1",
            "expires_at": "2026-05-01T00:00:00Z",
            "approved_by": "approver@example.com",
        }

        result = svc.sync_policy_waiver(
            "tenant-1",
            "asset",
            "asset-123",
            waiver_entry,
        )

        assert result == {"asset-123": [{"waiver_id": "waiver-1"}]}
        adapter.sync_policy_waiver.assert_called_once_with(
            tenant="tenant-1",
            waiver_type="asset",
            resource_id="asset-123",
            waiver_entry=waiver_entry,
        )

    def test_sync_policy_waiver_when_adapter_raises_wraps_policy_manager_service_error(self):
        adapter = MagicMock()
        original = ValueError("waiver_entry missing required fields: approved_by")
        adapter.sync_policy_waiver.side_effect = original
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError, match="Failed to sync waiver to OPA") as exc_info:
            svc.sync_policy_waiver(
                "tenant-1",
                "asset",
                "asset-123",
                {"waiver_id": "waiver-1"},
            )

        assert exc_info.value.__cause__ is original

    def test_sync_policy_waiver_when_adapter_raises_runtime_error_wraps_policy_manager_service_error(self):
        adapter = MagicMock()
        original = RuntimeError("OPA waiver sync failed after 3 attempts")
        adapter.sync_policy_waiver.side_effect = original
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError, match="Failed to sync waiver to OPA") as exc_info:
            svc.sync_policy_waiver(
                "tenant-1",
                "asset",
                "asset-123",
                {"waiver_id": "waiver-1"},
            )

        assert exc_info.value.__cause__ is original

    def test_sync_policy_waiver_unexpected_exception_propagates(self):
        adapter = MagicMock()
        original = AttributeError("broken adapter")
        adapter.sync_policy_waiver.side_effect = original
        svc = _service(adapter)

        with pytest.raises(AttributeError, match="broken adapter"):
            svc.sync_policy_waiver(
                "tenant-1",
                "asset",
                "asset-123",
                {"waiver_id": "waiver-1"},
            )


# Generated by GitHub Copilot
class TestDeletePolicyWaiver:
    """Tests for PolicyManagerService.delete_policy_waiver."""

    def test_delete_policy_waiver_delegates_to_adapter(self):
        """All four arguments are forwarded to the adapter verbatim."""
        adapter = MagicMock()
        adapter.delete_policy_waiver.return_value = None
        svc = _service(adapter)

        svc.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-1")

        adapter.delete_policy_waiver.assert_called_once_with(
            tenant="tenant-1",
            waiver_type="asset",
            resource_id="asset-123",
            waiver_id="waiver-1",
        )

    def test_delete_policy_waiver_returns_none_on_success(self):
        """Return value is None (idempotent void operation)."""
        adapter = MagicMock()
        adapter.delete_policy_waiver.return_value = None
        svc = _service(adapter)

        result = svc.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-1")

        assert result is None

    def test_delete_policy_waiver_wraps_policy_retrieval_error(self):
        """PolicyRetrievalError from the adapter is wrapped in PolicyManagerServiceError."""
        from data.policyManagerAdapter import PolicyRetrievalError

        adapter = MagicMock()
        original = PolicyRetrievalError("OPA unreachable")
        adapter.delete_policy_waiver.side_effect = original
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError, match="Failed to delete waiver from OPA") as exc_info:
            svc.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-1")

        assert exc_info.value.__cause__ is original

    def test_delete_policy_waiver_wraps_value_error(self):
        """ValueError (e.g. invalid path segment) is wrapped in PolicyManagerServiceError."""
        adapter = MagicMock()
        original = ValueError("resource_id is required")
        adapter.delete_policy_waiver.side_effect = original
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError, match="Failed to delete waiver from OPA") as exc_info:
            svc.delete_policy_waiver("tenant-1", "asset", "", "waiver-1")

        assert exc_info.value.__cause__ is original

    def test_delete_policy_waiver_wraps_request_exception(self):
        """requests.RequestException is wrapped in PolicyManagerServiceError."""
        import requests

        adapter = MagicMock()
        original = requests.ConnectionError("network down")
        adapter.delete_policy_waiver.side_effect = original
        svc = _service(adapter)

        with pytest.raises(PolicyManagerServiceError, match="Failed to delete waiver from OPA") as exc_info:
            svc.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-1")

        assert exc_info.value.__cause__ is original

    def test_delete_policy_waiver_unexpected_exception_propagates(self):
        """Unexpected exceptions (not in the caught set) propagate unwrapped."""
        adapter = MagicMock()
        adapter.delete_policy_waiver.side_effect = AttributeError("broken adapter")
        svc = _service(adapter)

        with pytest.raises(AttributeError, match="broken adapter"):
            svc.delete_policy_waiver("tenant-1", "asset", "asset-123", "waiver-1")
