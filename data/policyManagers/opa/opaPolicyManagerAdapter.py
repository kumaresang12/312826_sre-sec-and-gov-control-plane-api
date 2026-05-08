"""OPA concrete implementation of PolicyManagerAdapter."""
import logging
import re

import requests

from app.config import get_config
from data.policyManagerAdapter import PolicyManagerAdapter, PolicyRetrievalError

logger = logging.getLogger(__name__)

# Only allow safe OPA path characters: alphanumeric, slash, underscore, hyphen, dot.
# Prevents path traversal and query-string injection.
_VALID_OPA_PATH = re.compile(r'^[a-zA-Z0-9_/.-]+$')
_BASE_PATH_PREFIX = "v1/data/data/v1/tenants/"
_STATUS_PATH = "v1/status"

class OpaPolicyManagerAdapter(PolicyManagerAdapter):
    """Retrieves policy data from an OPA instance via GET /v1/data/{path}."""

    def __init__(self) -> None:
        config = get_config()
        self._opa_url: str = config["opa"]["url"]

    def _request_json(self, relative_path: str, *, log_label: str) -> dict:
        """Execute a GET request against OPA and return the JSON body."""
        url = f"{self._opa_url}/{relative_path}"
        logger.info("Fetching OPA %s: GET %s", log_label, url)
        try:
            response = requests.get(url, timeout=30)
        except requests.RequestException as exc:
            logger.error("OPA request failed for %s: %s", log_label, exc)
            raise PolicyRetrievalError(
                f"Failed to reach OPA at '{url}': {exc}"
            ) from exc

        if response.status_code != 200:
            logger.error(
                "OPA returned non-200 for %s: status=%d",
                log_label, response.status_code,
            )
            raise PolicyRetrievalError(
                f"OPA returned HTTP {response.status_code} for {log_label}"
            )

        try:
            return response.json()
        except ValueError as exc:
            logger.error("OPA returned invalid JSON for %s", log_label)
            raise PolicyRetrievalError(
                f"OPA returned invalid JSON for {log_label}"
            ) from exc

    def get_policy(self, tenant_id: str, path: str) -> dict:
        """Retrieve raw policy document from OPA.

        Args:
            tenant_id: The tenant ID for which to retrieve the policy.
            path: The OPA policy path (e.g. 'authz/v1/decision').

        Returns:
            The JSON response body from OPA.

        Raises:
            PolicyRetrievalError: On invalid path, non-200 status, or network exception.
        """
        if not path or not _VALID_OPA_PATH.fullmatch(path):
            raise PolicyRetrievalError(
                f"Invalid OPA policy path: '{path}'. "
                "Only alphanumeric characters, '/', '-', '_', and '.' are allowed."
            )

        return self._request_json(
            f"{_BASE_PATH_PREFIX}{tenant_id}/{path}",
            log_label=f"policy '{path}'",
        )

    def get_policy_bundle_revision(
        self,
        tenant_id: str,
        bundle_name: str | None = None,
    ) -> str:
        """Resolve the deployed bundle revision from OPA status."""
        status_json = self._request_json(_STATUS_PATH, log_label="status")
        result = status_json.get("result")
        if not isinstance(result, dict):
            raise PolicyRetrievalError("OPA status response is missing 'result'.")

        bundles = result.get("bundles")
        if not isinstance(bundles, dict) or not bundles:
            raise PolicyRetrievalError("OPA status response is missing 'bundles'.")

        candidate_names: list[str] = []
        for candidate in (bundle_name, tenant_id, "riai-sec"):
            if candidate and candidate not in candidate_names:
                candidate_names.append(candidate)

        selected_bundle: dict | None = None
        selected_name: str | None = None
        for candidate in candidate_names:
            bundle = bundles.get(candidate)
            if isinstance(bundle, dict):
                selected_bundle = bundle
                selected_name = candidate
                break

        if selected_bundle is None and len(bundles) == 1:
            selected_name, selected_bundle = next(iter(bundles.items()))

        if not isinstance(selected_bundle, dict):
            raise PolicyRetrievalError(
                "OPA status response does not contain a matching bundle."
            )

        active_revision = selected_bundle.get("active_revision")
        if not isinstance(active_revision, str) or not active_revision.strip():
            raise PolicyRetrievalError(
                f"OPA status bundle '{selected_name or 'unknown'}' is missing 'active_revision'."
            )

        return active_revision.strip()
