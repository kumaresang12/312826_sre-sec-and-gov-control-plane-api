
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
