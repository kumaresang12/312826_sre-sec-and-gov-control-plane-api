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

import requests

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
            logger.debug("Policy retrieval failed for path '%s': %s", path, exc)
            logger.error("Policy retrieval failed.")
            raise PolicyManagerServiceError(
                "Policy retrieval failed."
            ) from exc

    def get_policy_bundle_revision(
        self,
        tenant_id: str,
        bundle_name: str | None = None,
    ) -> str:
        """Resolve the deployed bundle revision from OPA status."""
        try:
            return self._adapter.get_policy_bundle_revision(tenant_id, bundle_name)
        except PolicyRetrievalError as exc:
            logger.debug(
                "OPA bundle revision retrieval failed for tenant '%s' bundle '%s': %s",
                tenant_id,
                bundle_name,
                exc,
            )
            logger.error("Failed to retrieve deployed policy version.")
            raise PolicyManagerServiceError(
                "Failed to retrieve deployed policy version."
            ) from exc

    def sync_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_entry: dict,
    ) -> dict:
        """Sync an approved waiver entry to the configured policy manager."""
        logger.info(
            "Syncing waiver to OPA for tenant '%s' resource '%s' waiver type '%s'",
            tenant, resource_id, waiver_type
        )
        try:
            return self._adapter.sync_policy_waiver(
                tenant=tenant,
                waiver_type=waiver_type,
                resource_id=resource_id,
                waiver_entry=waiver_entry,
            )
        except (ValueError, PolicyRetrievalError, requests.RequestException, RuntimeError) as exc:
            logger.debug(
                "Policy engine waiver sync failed for tenant '%s' resource '%s': %s",
                tenant,
                resource_id,
                exc,
            )
            logger.error("Failed to sync waiver to policy engine.")
            raise PolicyManagerServiceError(
                "Failed to sync waiver to policy engine."
            ) from exc

    def remove_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_id: str,
    ) -> None:
        """Remove a waiver entry from the configured policy manager."""
        try:
            self._adapter.remove_policy_waiver(
                tenant=tenant,
                waiver_type=waiver_type,
                resource_id=resource_id,
                waiver_id=waiver_id,
            )
        except (ValueError, PolicyRetrievalError, requests.RequestException, RuntimeError) as exc:
            logger.debug(
                "Policy engine waiver removal failed for tenant '%s' resource '%s': %s",
                tenant,
                resource_id,
                exc,
            )
            logger.error("Failed to remove waiver from policy engine.")
            raise PolicyManagerServiceError(
                "Failed to remove waiver from policy engine."
            ) from exc
