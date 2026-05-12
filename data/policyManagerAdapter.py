
"""Abstract base class for policy manager adapters (OPA, etc.)."""
from abc import ABC, abstractmethod


class PolicyRetrievalError(Exception):
    """Raised when a policy cannot be retrieved from the policy engine."""


class PolicyManagerAdapter(ABC):
    """Defines the contract for retrieving raw policy documents."""

    @abstractmethod
    def get_policy(self, tenant_id: str, path: str) -> dict:
        """Retrieve raw policy document. Raises PolicyRetrievalError on failure."""

    @abstractmethod
    def get_policy_bundle_revision(
        self,
        tenant_id: str,
        bundle_name: str | None = None,
    ) -> str:
        """Return the deployed bundle revision for the selected bundle."""

    @abstractmethod
    def sync_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_entry: dict,
    ) -> dict:
        """Sync a waiver entry to the policy engine and return the written waiver entry."""

    @abstractmethod
    def remove_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_id: str,
    ) -> None:
        """Remove a waiver entry from the policy engine by waiver_id."""
