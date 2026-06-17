"""OPA concrete implementation of PolicyManagerAdapter."""
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

import requests

from app.config import get_config
from data.policyManagerAdapter import PolicyManagerAdapter, PolicyRetrievalError

logger = logging.getLogger(__name__)

# Only allow safe OPA path characters: alphanumeric, slash, underscore, hyphen, dot.
# Prevents path traversal and query-string injection.
_VALID_OPA_PATH = re.compile(r'^[a-zA-Z0-9_/.-]+$')
_VALID_OPA_PATH_SEGMENT = re.compile(r'^[a-zA-Z0-9_.-]+$')
_BASE_PATH_PREFIX = "v1/data/data/v1/tenants/"
_STATUS_PATH = "v1/status"
_OPA_TIMEOUT_SECONDS = 30
_MAX_SYNC_ATTEMPTS = 3
_RETRYABLE_STATUS_CODES = {409, 500, 502, 503, 504}


def _waiver_rule_name(waiver_type: str) -> str:
    return waiver_type if waiver_type.endswith("_waiver") else f"{waiver_type}_waiver"


def _normalize_utc_iso8601(value):
    if value is None:
        return None

    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError("Timestamp values must be strings or datetime instances")

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)

    return dt.isoformat().replace("+00:00", "Z")


def _is_retryable_response(response: requests.Response) -> bool:
    return response.status_code in _RETRYABLE_STATUS_CODES


def _sleep_before_retry(attempt: int) -> None:
    time.sleep(0.2 * (2 ** attempt))


def _validate_opa_path_segment(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} is required")

    segment = value.strip()
    if segment in {".", ".."} or not _VALID_OPA_PATH_SEGMENT.fullmatch(segment):
        raise ValueError(f"Invalid {field_name}: contains unsafe path characters")

    return segment


def _build_opa_waiver_url(
    opa_url: str,
    tenant: str,
    waiver_type: str,
    resource_id: str,
) -> str:
    safe_tenant = _validate_opa_path_segment(tenant, "tenant")
    safe_waiver_type = _validate_opa_path_segment(waiver_type, "waiver_type")
    rule_name = _waiver_rule_name(safe_waiver_type)
    safe_rule_name = _validate_opa_path_segment(rule_name, "waiver_type")
    safe_resource_id = _validate_opa_path_segment(resource_id, "resource_id")

    return (
        f"{opa_url}/{_BASE_PATH_PREFIX}"
        f"{quote(safe_tenant, safe='')}/waiver/{quote(safe_rule_name, safe='')}"
        f"/{quote(safe_resource_id, safe='')}"
    )


class OpaPolicyManagerAdapter(PolicyManagerAdapter):
    """Retrieves policy data from an OPA instance via GET /v1/data/{path}."""

    def __init__(self) -> None:
        config = get_config()
        self._opa_url: str = config["opa"]["url"]
        self._opa_token: str = config.get("opa", {}).get("token", "")

    def _build_headers(self) -> dict[str, str]:
        """Build HTTP headers including authorization token if configured."""
        headers = {"Content-Type": "application/json"}
        if self._opa_token:
            headers["Authorization"] = f"Bearer {self._opa_token}"
        return headers

    def _request_json(self, relative_path: str, *, log_label: str) -> dict:
        """Execute a GET request against OPA and return the JSON body."""
        url = f"{self._opa_url}/{relative_path}"
        logger.info("Fetching OPA %s: GET %s", log_label, url)
        try:
            response = requests.get(url, headers=self._build_headers(), timeout=_OPA_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            logger.error("OPA request failed for %s: %s", log_label, exc)
            raise PolicyRetrievalError(
                f"Failed to reach OPA at '{url}': {exc}"
            ) from exc

        if response.status_code == 401:
            logger.error("OPA authentication failed for %s: HTTP 401", log_label)
            raise PolicyRetrievalError(
                f"OPA authentication failed for {log_label} (HTTP 401)"
            )

        if response.status_code == 403:
            logger.error("OPA authorization denied for %s: HTTP 403", log_label)
            raise PolicyRetrievalError(
                f"OPA authorization denied for {log_label} (HTTP 403)"
            )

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

    def sync_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_entry: dict,
    ) -> dict:
        """
        Add a waiver entry to OPA using JSON Patch against the parent waiver document.

        Args:
            tenant: Tenant identifier.
            waiver_type: Waiver type, with or without the '_waiver' suffix.
            resource_id: Resource identifier whose array receives the waiver entry.
            waiver_entry: OPA waiver entry containing waiver_id, expires_at,
                approved_by, and optional audit fields such as requester and
                approved_time.

        Returns:
            The normalized waiver entry that was written to OPA.

        Raises:
            ValueError: If required data is missing or invalid.
            requests.HTTPError: On non-retryable OPA HTTP failures.
            requests.RequestException: On OPA network failures after retries.
            RuntimeError: If all retry attempts are exhausted.
        """
        if not tenant:
            raise ValueError("tenant is required")
        if not resource_id:
            raise ValueError("resource_id is required")
        if not waiver_type:
            raise ValueError("waiver_type is required")
        if not isinstance(waiver_entry, dict):
            raise ValueError("waiver_entry must be a dictionary")

        required_fields = ("waiver_id", "expires_at", "approved_by")
        missing_fields = [
            field for field in required_fields if not waiver_entry.get(field)
        ]
        if missing_fields:
            raise ValueError(
                f"waiver_entry missing required fields: {', '.join(missing_fields)}"
            )

        url = _build_opa_waiver_url(self._opa_url, tenant, waiver_type, resource_id)

        normalized_entry = dict(waiver_entry)
        normalized_entry["expires_at"] = _normalize_utc_iso8601(
            normalized_entry["expires_at"]
        )
        if normalized_entry.get("approved_time"):
            normalized_entry["approved_time"] = _normalize_utc_iso8601(
                normalized_entry["approved_time"]
            )

        append_patch = [
            {"op": "add", "path": "/-", "value": normalized_entry}
        ]

        patch_headers = {
            "Content-Type": "application/json-patch+json"
        }
        if self._opa_token:
            patch_headers["Authorization"] = f"Bearer {self._opa_token}"

        last_exc: Exception | None = None

        for attempt in range(_MAX_SYNC_ATTEMPTS):
            try:
                # Step 1: PATCH /- — append to existing array
                patch_response = requests.patch(
                    url,
                    json=append_patch,
                    headers=patch_headers,
                    timeout=_OPA_TIMEOUT_SECONDS,
                )

                if _is_retryable_response(patch_response):
                    last_exc = requests.HTTPError(
                        f"OPA returned HTTP {patch_response.status_code} for PATCH {url}",
                        response=patch_response,
                    )
                    _sleep_before_retry(attempt)
                    continue

                if patch_response.status_code == 401:
                    logger.error("OPA authentication failed for waiver sync: HTTP 401")
                    raise requests.HTTPError("OPA authentication failed (HTTP 401)", response=patch_response)

                if patch_response.status_code == 403:
                    logger.error("OPA authorization denied for waiver sync: HTTP 403")
                    raise requests.HTTPError("OPA authorization denied (HTTP 403)", response=patch_response)

                if patch_response.ok:
                    return normalized_entry

                # Step 2: Array missing — PUT creates it (OPA creates intermediate nodes)
                if patch_response.status_code in {400, 404}:
                    put_response = requests.put(
                        url,
                        json=[normalized_entry],
                        headers=self._build_headers(),
                        timeout=_OPA_TIMEOUT_SECONDS,
                    )

                    if _is_retryable_response(put_response):
                        last_exc = requests.HTTPError(
                            f"OPA returned HTTP {put_response.status_code} for PUT {url}",
                            response=put_response,
                        )
                        _sleep_before_retry(attempt)
                        continue

                    if put_response.status_code == 401:
                        logger.error("OPA authentication failed for waiver PUT: HTTP 401")
                        raise requests.HTTPError("OPA authentication failed (HTTP 401)", response=put_response)

                    if put_response.status_code == 403:
                        logger.error("OPA authorization denied for waiver PUT: HTTP 403")
                        raise requests.HTTPError("OPA authorization denied (HTTP 403)", response=put_response)

                    put_response.raise_for_status()
                    return normalized_entry

                patch_response.raise_for_status()

            except requests.HTTPError:
                raise
            except requests.RequestException as exc:
                last_exc = exc
                if attempt == _MAX_SYNC_ATTEMPTS - 1:
                    raise
                _sleep_before_retry(attempt)

        raise RuntimeError(
            f"OPA waiver sync failed after {_MAX_SYNC_ATTEMPTS} attempts"
        ) from last_exc

    def remove_policy_waiver(
        self,
        tenant: str,
        waiver_type: str,
        resource_id: str,
        waiver_id: str,
    ) -> None:
        """Remove a waiver entry from OPA by waiver_id.

        Reads the current resource array, filters out the matching waiver_id,
        and writes back. If the array becomes empty the resource key is removed.
        """
        if not tenant:
            raise ValueError("tenant is required")
        if not resource_id:
            raise ValueError("resource_id is required")
        if not waiver_type:
            raise ValueError("waiver_type is required")
        if not waiver_id:
            raise ValueError("waiver_id is required")

        resource_url = _build_opa_waiver_url(self._opa_url, tenant, waiver_type, resource_id=resource_id)

        # 1. Read existing entries
        # NOTE: This uses a GET-filter-PUT pattern which is not fully atomic.
        # OPA's Data API does not support JSON Patch removal by value.
        # The risk of lost updates is minimal given low concurrency on waiver
        # mutations per resource. If higher concurrency is required, consider
        # a locking mechanism or an external store with atomic operations.
        try:
            response = requests.get(resource_url, headers=self._build_headers(), timeout=_OPA_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            raise PolicyRetrievalError(f"Failed to read OPA waiver data: {exc}") from exc

        if response.status_code == 401:
            logger.error("OPA authentication failed for waiver read: HTTP 401")
            raise PolicyRetrievalError("OPA authentication failed for waiver read (HTTP 401)")

        if response.status_code == 403:
            logger.error("OPA authorization denied for waiver read: HTTP 403")
            raise PolicyRetrievalError("OPA authorization denied for waiver read (HTTP 403)")

        if response.status_code == 404 or (response.status_code == 200 and not response.json().get("result")):
            logger.info("No OPA entries found for %s/%s — nothing to remove", waiver_type, resource_id)
            return

        if response.status_code != 200:
            raise PolicyRetrievalError(f"OPA returned HTTP {response.status_code} reading waiver data")

        entries = response.json().get("result", [])
        if not isinstance(entries, list):
            logger.warning("OPA waiver data for %s/%s is not an array — skipping removal", waiver_type, resource_id)
            return

        # 2. Filter out the cancelled waiver
        updated_entries = [e for e in entries if str(e.get("waiver_id")) != str(waiver_id)]

        if len(updated_entries) == len(entries):
            logger.info(
                "Waiver %s not found in OPA (%s/%s) — nothing to remove",
                waiver_id, waiver_type, resource_id,
            )
            return

        # 3. Write back
        if updated_entries:
            # Replace the resource array
            put_data = updated_entries
            try:
                put_resp = requests.put(
                    resource_url, json=put_data,
                    headers=self._build_headers(),
                    timeout=_OPA_TIMEOUT_SECONDS,
                )
                if put_resp.status_code == 401:
                    logger.error("OPA authentication failed for waiver update: HTTP 401")
                    raise PolicyRetrievalError("OPA authentication failed for waiver update (HTTP 401)")
                if put_resp.status_code == 403:
                    logger.error("OPA authorization denied for waiver update: HTTP 403")
                    raise PolicyRetrievalError("OPA authorization denied for waiver update (HTTP 403)")
                put_resp.raise_for_status()
            except requests.RequestException as exc:
                raise PolicyRetrievalError(f"Failed to update OPA waiver data: {exc}") from exc
        else:
            # Array is empty — remove the resource key entirely
            try:
                del_resp = requests.delete(resource_url, headers=self._build_headers(), timeout=_OPA_TIMEOUT_SECONDS)
                if del_resp.status_code == 401:
                    logger.error("OPA authentication failed for waiver delete: HTTP 401")
                    raise PolicyRetrievalError("OPA authentication failed for waiver delete (HTTP 401)")
                if del_resp.status_code == 403:
                    logger.error("OPA authorization denied for waiver delete: HTTP 403")
                    raise PolicyRetrievalError("OPA authorization denied for waiver delete (HTTP 403)")
                del_resp.raise_for_status()
            except requests.RequestException as exc:
                raise PolicyRetrievalError(f"Failed to delete OPA waiver resource: {exc}") from exc

        logger.info("Removed waiver %s from OPA (%s/%s)", waiver_id, waiver_type, resource_id)
