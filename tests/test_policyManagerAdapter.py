import pytest

from data.policyManagerAdapter import PolicyManagerAdapter


class ConcretePolicyManagerAdapter(PolicyManagerAdapter):
    def get_policy(self, tenant_id: str, path: str) -> dict:
        return {"tenant_id": tenant_id, "path": path}

    def get_policy_bundle_revision(self, tenant_id: str, bundle_name: str | None = None) -> str:
        return bundle_name or tenant_id

    def sync_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_entry: dict,
    ) -> dict:
        return {resource_id: [waiver_entry]}

    def remove_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_id: str,
    ) -> None:
        pass


class MissingSyncPolicyWaiverAdapter(PolicyManagerAdapter):
    def get_policy(self, tenant_id: str, path: str) -> dict:
        return {}

    def get_policy_bundle_revision(self, tenant_id: str, bundle_name: str | None = None) -> str:
        return "revision"


class TestPolicyManagerAdapter:
    def test_cannot_instantiate_abstract_class(self):
        with pytest.raises(TypeError):
            PolicyManagerAdapter()

    def test_missing_sync_policy_waiver_keeps_subclass_abstract(self):
        with pytest.raises(TypeError):
            MissingSyncPolicyWaiverAdapter()

    def test_concrete_sync_policy_waiver_returns_expected_document(self):
        adapter = ConcretePolicyManagerAdapter()
        waiver_entry = {"waiver_id": "waiver-1"}

        result = adapter.sync_policy_waiver(
            "tenant-1",
            "asset",
            "asset-123",
            waiver_entry,
        )

        assert result == {"asset-123": [waiver_entry]}
