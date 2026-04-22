"""
Policy manager service — business logic facade over the policy manager adapter.

Callers (routes, background services, etc.) interact with this service
rather than the adapter directly.  This keeps OPA / policy-engine details
out of the application layer and makes swapping the backend straightforward.

Usage example:

    from service.policyManagerService import PolicyManagerService

    svc = PolicyManagerService()
    policy = svc.get_policy("tenant_a", "authz/v1/decision")
"""
import logging

from data.policyManagerAdapter import PolicyManagerAdapter, PolicyRetrievalError
from data.policyManagers.opa.opaPolicyManagerAdapter import OpaPolicyManagerAdapter

logger = logging.getLogger(__name__)


class PolicyManagerServiceError(Exception):
    """Raised when a policy manager operation fails."""


def _build_adapter() -> PolicyManagerAdapter:
    """Construct the configured policy manager adapter from environment config."""
    return OpaPolicyManagerAdapter()


class PolicyManagerService:
    """
    Facade that exposes policy retrieval methods and delegates
    to the underlying PolicyManagerAdapter.

    Unlike DatabaseService this service is stateless — no connect/disconnect
    lifecycle is required.
    """

    def __init__(self, adapter: PolicyManagerAdapter | None = None) -> None:
        self._adapter: PolicyManagerAdapter = adapter or _build_adapter()

    # ------------------------------------------------------------------
    # Delegated methods
    # ------------------------------------------------------------------

    def get_policy(self, tenant_id: str, path: str) -> dict:
        """Retrieve a raw policy document from the policy engine.

        Args:
            tenant_id: The tenant ID for which to retrieve the policy.
            path: The policy path (e.g. 'authz/v1/decision').

        Returns:
            The JSON response body from the policy engine.

        Raises:
            PolicyManagerServiceError: On retrieval failure.
        """
        try:
            return self._adapter.get_policy(tenant_id, path)
        except PolicyRetrievalError as exc:
            logger.error("Policy retrieval failed for path '%s': %s", path, exc)
            raise PolicyManagerServiceError(
                f"Failed to retrieve policy '{path}': {exc}"
            ) from exc
