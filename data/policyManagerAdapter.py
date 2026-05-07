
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
    def delete_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_id: str,
    ) -> None:
        """Remove a single waiver entry (by waiver_id) from the policy engine.

        Must be a no-op when the waiver is not present (idempotent).
        Raises PolicyRetrievalError on network or policy engine failures.
        """
