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

class OpaPolicyManagerAdapter(PolicyManagerAdapter):
    """Retrieves policy data from an OPA instance via GET /v1/data/{path}."""

    def __init__(self) -> None:
        config = get_config()
        self._opa_url: str = config["opa"]["url"]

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

        url = f"{self._opa_url}/{_BASE_PATH_PREFIX}{tenant_id}/{path}"
        logger.info("Fetching OPA policy data: GET %s", url)
        try:
            response = requests.get(url, timeout=30)
        except requests.RequestException as exc:
            logger.error("OPA request failed for path '%s': %s", path, exc)
            raise PolicyRetrievalError(
                f"Failed to reach OPA at '{url}': {exc}"
            ) from exc

        if response.status_code != 200:
            # Response body is intentionally omitted from logs to prevent leaking
            # internal OPA state or policy details into log storage.
            logger.error(
                "OPA returned non-200 for path '%s': status=%d",
                path, response.status_code,
            )
            raise PolicyRetrievalError(
                f"OPA returned HTTP {response.status_code} for policy '{path}'"
            )

        return response.json()
