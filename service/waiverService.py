"""
Waiver service — business logic for waiver lifecycle management.

This module contains the create_waiver operation.
Additional operations (approve, reject, cancel, renew, search) will be
added in subsequent stories.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional

from service.databaseService import DatabaseService, DatabaseServiceError
from service.waiverAuditService import (
    emit_waiver_requested,
    emit_waiver_approved,
    emit_waiver_rejected,
    emit_waiver_cancelled,
    emit_waiver_renewal_requested,
)
from service.authorizationService import extract_realm_from_issuer
from service.policyManagerService import PolicyManagerService, PolicyManagerServiceError
from utils.waiverOpaMapper import build_opa_waiver_entry
from app.config import get_config

logger = logging.getLogger(__name__)

# Table name — configurable via POSTGRES_TABLE_WAIVERS env var
WAIVERS_TABLE = get_config()["postgres"]["tables"]["waivers"]

# Renewal window: waiver may be renewed within this many days of its expiry
_RENEWAL_WINDOW_DAYS = 30


class WaiverServiceError(Exception):
    """Generic waiver service error."""

    def __init__(self, message: str, code: str = "INTERNAL_ERROR"):
        self.message = message
        self.code = code
        super().__init__(message)


class WaiverDuplicateError(WaiverServiceError):
    """An active waiver with the same scope already exists."""

    def __init__(self, existing_waiver_id: str):
        self.existing_waiver_id = existing_waiver_id
        super().__init__(
            f"An active waiver with the same scope already exists: waiver_id={existing_waiver_id}",
            code="DUPLICATE_WAIVER",
        )


class WaiverForbiddenError(WaiverServiceError):
    """Caller lacks required role."""

    def __init__(self, message: str = "Caller does not have the required role for this operation"):
        super().__init__(message, code="FORBIDDEN")


class WaiverInvalidScopeError(WaiverServiceError):
    """Scope is malformed or uses disallowed values."""

    def __init__(self, message: str):
        super().__init__(message, code="INVALID_SCOPE")


class WaiverInvalidExpirationError(WaiverServiceError):
    """Expiration date is invalid."""

    def __init__(self, message: str):
        super().__init__(message, code="INVALID_EXPIRATION")


class WaiverNotFoundError(WaiverServiceError):
    """No waiver found for the given ID and tenant."""

    def __init__(self, waiver_id: str):
        self.waiver_id = waiver_id
        super().__init__(
            f"Waiver not found: waiver_id={waiver_id}",
            code="WAIVER_NOT_FOUND",
        )


class WaiverSelfApprovalError(WaiverServiceError):
    """Requester cannot approve their own waiver."""

    def __init__(self):
        super().__init__(
            "Self-approval is not permitted: approver cannot be the waiver requester",
            code="SELF_APPROVAL",
        )


class WaiverInvalidStatusError(WaiverServiceError):
    """Waiver is not in a valid status for the requested transition."""

    def __init__(self, waiver_id: str, current_status: str, expected_status: str):
        super().__init__(
            f"Waiver {waiver_id} is in status '{current_status}', expected '{expected_status}'",
            code="INVALID_STATUS",
        )


class WaiverCancelForbiddenError(WaiverServiceError):
    """Caller is not the original requester."""

    def __init__(self):
        super().__init__(
            "Only the original requester can cancel this waiver",
            code="CANCEL_FORBIDDEN",
        )

class WaiverRenewalWindowError(WaiverServiceError):
    """Renewal attempted outside the allowed ±30-day window around the waiver's expiry date."""

    def __init__(self, waiver_id: str, window_days: int = _RENEWAL_WINDOW_DAYS):
        super().__init__(
            f"Renewal is only allowed within {window_days} days of the expiry date for waiver {waiver_id}",
            code="RENEWAL_WINDOW",
        )


def _row_to_response(row: dict) -> dict:
    """Convert a raw DB row dict into a WaiverResponse-compatible dict.

    Reconstructs the nested ``scope`` object from the flat DB columns and
    normalises all datetime/UUID values to strings for JSON serialisation.
    """
    scope: dict = {
        "resource_type": row.get("scope_resource_type"),
        "resource_id": row.get("scope_resource_id"),
        "action": row.get("scope_action"),
    }
    if row.get("scope_classification"):
        scope["classification"] = row["scope_classification"]
    if row.get("scope_region"):
        scope["region"] = row["scope_region"]
    if row.get("scope_model_id"):
        scope["model_id"] = row["scope_model_id"]
    if row.get("scope_usage_type"):
        scope["usage_type"] = row["scope_usage_type"]

    def _str(v: object) -> str | None:
        return str(v) if v is not None else None

    def _iso(v: object) -> str | None:
        if v is None:
            return None
        if hasattr(v, "isoformat"):
            return v.isoformat()
        return str(v)

    evidence_refs = row.get("evidence_refs") or []
    if not isinstance(evidence_refs, list):
        evidence_refs = list(evidence_refs)

    return {
        "waiver_id": _str(row.get("waiver_id")),
        "tenant_id": row.get("tenant_id"),
        "scope": scope,
        "justification": row.get("justification"),
        "status": row.get("status"),
        "requested_by": _str(row.get("requested_by")),
        "requested_at": _iso(row.get("requested_at")),
        "expires_at": _iso(row.get("expires_at")),
        "evidence_refs": evidence_refs,
        "approval_chain": [],
        "parent_waiver_id": _str(row.get("parent_waiver_id")),
        "renewal_count": row.get("renewal_count", 0),
        "metadata": row.get("metadata"),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def _row_to_summary(row: dict) -> dict:
    """Convert a raw DB row to a WaiverSummary-compatible dict.

    Identical to _row_to_response but omits ``justification`` and
    ``audit_trail``, enforcing the API contract that search results do not
    expose full justification text.  Use get_waiver_by_id for the complete
    record.
    """
    result = _row_to_response(row)
    result.pop("justification", None)
    return result


def _extract_tenant_id(token_payload: Dict[str, Any]) -> str:
    """Extract tenant_id from JWT issuer claim."""
    issuer = token_payload.get("iss", "")
    tenant_id = extract_realm_from_issuer(issuer)
    if not tenant_id or tenant_id == "unknown":
        raise WaiverServiceError("Cannot determine tenant from token", code="UNAUTHORIZED")
    return tenant_id


def _extract_user_id(token_payload: Dict[str, Any]) -> str:
    """Extract user identifier from JWT."""
    user_id = token_payload.get("sub") or token_payload.get("preferred_username")
    if not user_id:
        raise WaiverServiceError("Cannot determine user from token", code="UNAUTHORIZED")
    return user_id


async def check_duplicate_waiver(
    db: DatabaseService,
    tenant_id: str,
    scope: Dict[str, Any],
) -> None:
    """Check if a waiver with the same scope in a non-terminal status exists.

    Non-terminal statuses: requested, approved.
    Raises WaiverDuplicateError if a match is found.
    """
    # Non-terminal statuses — waivers that are still active or pending
    non_terminal_statuses = ["requested", "approved"]
    filters = [
        {"field": "tenant_id", "value": tenant_id},
        {"field": "scope_resource_type", "value": scope["resource_type"]},
        {"field": "scope_resource_id", "value": scope["resource_id"]},
        {"field": "scope_action", "value": scope["action"]},
    ]
    # Optional scope refinements
    if scope.get("classification"):
        filters.append({"field": "scope_classification", "value": scope["classification"]})
    if scope.get("region"):
        filters.append({"field": "scope_region", "value": scope["region"]})
    if scope.get("model_id"):
        filters.append({"field": "scope_model_id", "value": scope["model_id"]})
    if scope.get("usage_type"):
        filters.append({"field": "scope_usage_type", "value": scope["usage_type"]})

    try:
        existing = await db.find(table=WAIVERS_TABLE, filters=filters, limit=10)
    except DatabaseServiceError:
        logger.warning("Failed to check for duplicate waivers — proceeding with creation")
        return

    if existing:
        # Filter to non-terminal statuses in application layer
        active = [r for r in existing if r.get("status") in non_terminal_statuses]
        if active:
            existing_id = str(active[0].get("id", active[0].get("waiver_id", "unknown")))
            raise WaiverDuplicateError(existing_id)


async def create_waiver(
    db: DatabaseService,
    token_payload: Dict[str, Any],
    scope: Dict[str, Any],
    justification: str,
    expires_at: datetime,
    evidence_refs: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a new waiver request.

    Steps:
        1. Verify caller roles
        2. Extract tenant_id and user_id from JWT
        3. Check for duplicate active waivers
        4. Persist to database
        5. Emit waiver.requested audit event
        6. Return waiver response

    Returns:
        Dict matching the WaiverResponse schema.

    Raises:
        WaiverForbiddenError: Caller lacks required role.
        WaiverDuplicateError: Active waiver with same scope exists.
        WaiverServiceError: DB or other internal error.
    """
    # 1. Extract identity (role verification is handled by OPA via authorize_request)
    tenant_id = _extract_tenant_id(token_payload)
    user_id = _extract_user_id(token_payload)

    # 2. Check for duplicates
    await check_duplicate_waiver(db, tenant_id, scope)

    # 3. Build the waiver row
    waiver_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    # Normalise expires_at to UTC ISO string
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    else:
        expires_at = expires_at.astimezone(timezone.utc)
    expires_at_iso = expires_at.isoformat()

    # Calculate max_duration_days as ceiling of actual duration
    import math
    duration_seconds = (expires_at - now).total_seconds()
    max_duration_days = max(math.ceil(duration_seconds / 86400), 1)

    row = {
        "waiver_id": uuid.UUID(waiver_id),
        "tenant_id": tenant_id,
        "scope_resource_type": scope["resource_type"],
        "scope_resource_id": scope["resource_id"],
        "scope_action": scope["action"],
        "scope_classification": scope.get("classification"),
        "scope_region": scope.get("region"),
        "scope_model_id": scope.get("model_id"),
        "scope_usage_type": scope.get("usage_type"),
        "justification": justification,
        "status": "requested",
        "requested_by": user_id,
        "requested_at": now,
        "expires_at": expires_at,
        "max_duration_days": max_duration_days,
        "evidence_refs": evidence_refs or [],
        "parent_waiver_id": None,
        "renewal_count": 0,
        "created_at": now,
        "updated_at": now,
        "version": 1,
    }

    try:
        await db.insert(table=WAIVERS_TABLE, row=row)
    except DatabaseServiceError as exc:
        logger.error("Failed to insert waiver: %s", exc)
        raise WaiverServiceError(
            "Failed to create waiver request",
            code="INTERNAL_ERROR",
        ) from exc

    # 5. Emit audit event (fire-and-forget)
    try:
        emit_waiver_requested(
            waiver_id=waiver_id,
            scope=scope,
            justification=justification,
            expires_at=expires_at_iso,
            evidence_refs=evidence_refs,
            metadata=metadata,
            token_payload=token_payload,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as exc:
        logger.warning("Failed to emit waiver.requested audit event: %s", exc)

    # 6. Build response
    return {
        "waiver_id": waiver_id,
        "tenant_id": tenant_id,
        "scope": scope,
        "justification": justification,
        "status": "requested",
        "requested_by": user_id,
        "requested_at": now_iso,
        "expires_at": expires_at_iso,
        "evidence_refs": evidence_refs or [],
        "approval_chain": [],
        "parent_waiver_id": None,
        "renewal_count": 0,
        "metadata": metadata,
        "created_at": now_iso,
        "updated_at": now_iso,
    }


# ---------------------------------------------------------------------------
# Shared helpers for approve / reject
# ---------------------------------------------------------------------------

async def _fetch_waiver_for_transition(
    db: DatabaseService,
    tenant_id: str,
    waiver_id: str,
    expected_status: str = "requested",
) -> dict:
    """Fetch a waiver row and validate it belongs to the tenant and is in the expected status.

    Raises:
        WaiverServiceError: If waiver_id is not a valid UUID.
        WaiverNotFoundError: If no waiver matches the ID + tenant.
        WaiverInvalidStatusError: If the waiver is not in the expected status.
    """
    # Validate and parse UUID format
    try:
        waiver_uuid = uuid.UUID(waiver_id)
    except ValueError:
        raise WaiverServiceError(
            f"Invalid waiver_id format: {waiver_id}",
            code="INVALID_WAIVER_ID",
        )

    filters = [
        {"field": "waiver_id", "value": waiver_uuid},
        {"field": "tenant_id", "value": tenant_id},
    ]

    try:
        rows = await db.find(table=WAIVERS_TABLE, filters=filters, limit=1)
    except DatabaseServiceError as exc:
        logger.error("Failed to fetch waiver %s: %s", waiver_id, exc)
        raise WaiverServiceError("Failed to fetch waiver", code="INTERNAL_ERROR") from exc

    if not rows:
        raise WaiverNotFoundError(waiver_id)

    row = rows[0]
    current_status = row.get("status")
    if current_status != expected_status:
        raise WaiverInvalidStatusError(waiver_id, current_status, expected_status)

    return row


# ---------------------------------------------------------------------------
# Approve waiver
# ---------------------------------------------------------------------------

async def approve_waiver(
    db: DatabaseService,
    token_payload: Dict[str, Any],
    waiver_id: str,
    evidence_refs: List[str],
    notes: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Approve a waiver request.

    Steps:
        1. Extract identity from JWT
        2. Fetch waiver and validate status is 'requested'
        3. Block self-approval (requester != approver)
        4. Update DB: status → approved, set approved_by/approved_at
        5. Sync approved waiver to OPA
        6. Emit waiver.approved audit event
        7. Return updated waiver response

    Raises:
        WaiverSelfApprovalError: Approver is the requester.
        WaiverNotFoundError: Waiver not found for tenant.
        WaiverInvalidStatusError: Waiver not in 'requested' status.
        WaiverServiceError: DB or other internal error.
    """
    # 1. Extract identity
    tenant_id = _extract_tenant_id(token_payload)
    user_id = _extract_user_id(token_payload)

    # 2. Fetch and validate
    row = await _fetch_waiver_for_transition(db, tenant_id, waiver_id)

    # 3. Self-approval check
    if str(row.get("requested_by")) == str(user_id):
        raise WaiverSelfApprovalError()

    # 4. Update DB
    now = datetime.now(timezone.utc)
    waiver_uuid = uuid.UUID(waiver_id)
    updates = {
        "status": "approved",
        "approved_by": user_id,
        "approved_at": now,
        "approval_notes": notes,
        "approval_evidence_refs": evidence_refs,
        "updated_at": now,
    }

    try:
        await db.update(
            table=WAIVERS_TABLE,
            primary_key={"waiver_id": waiver_uuid, "tenant_id": tenant_id},
            updates=updates,
        )
    except DatabaseServiceError as exc:
        logger.error("Failed to approve waiver %s: %s", waiver_id, exc)
        raise WaiverServiceError(
            "Failed to approve waiver",
            code="INTERNAL_ERROR",
        ) from exc

    # Merge updates into row for response building
    row.update(updates)

    # 5. Sync to OPA (best-effort — approval is already persisted)
    try:
        opa_entry = build_opa_waiver_entry(row)
        policy_svc = PolicyManagerService()
        await asyncio.to_thread(
            policy_svc.sync_policy_waiver,
            tenant=tenant_id,
            waiver_type=row.get("scope_resource_type", "unknown"),
            resource_id=row.get("scope_resource_id", "unknown"),
            waiver_entry=opa_entry,
        )
        logger.info("Waiver %s synced to OPA for tenant %s", waiver_id, tenant_id)
    except (PolicyManagerServiceError, ValueError) as exc:
        logger.warning("OPA sync failed for waiver %s (approval persisted): %s", waiver_id, exc)

    # 6. Emit audit event
    scope = {
        "resource_type": row.get("scope_resource_type"),
        "resource_id": row.get("scope_resource_id"),
        "action": row.get("scope_action"),
    }
    if row.get("scope_classification"):
        scope["classification"] = row["scope_classification"]
    if row.get("scope_region"):
        scope["region"] = row["scope_region"]
    if row.get("scope_model_id"):
        scope["model_id"] = row["scope_model_id"]
    if row.get("scope_usage_type"):
        scope["usage_type"] = row["scope_usage_type"]

    try:
        emit_waiver_approved(
            waiver_id=waiver_id,
            scope=scope,
            approved_by=user_id,
            evidence_refs=evidence_refs,
            notes=notes,
            token_payload=token_payload,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as exc:
        logger.warning("Failed to emit waiver.approved audit event: %s", exc)

    # 7. Build response
    response = _row_to_response(row)
    response["approval_chain"] = [
        {
            "approver_id": user_id,
            "approved_at": now.isoformat(),
            "notes": notes,
            "evidence_refs": evidence_refs,
        }
    ]
    return response


# ---------------------------------------------------------------------------
# Reject waiver
# ---------------------------------------------------------------------------

async def reject_waiver(
    db: DatabaseService,
    token_payload: Dict[str, Any],
    waiver_id: str,
    reason: str,
    notes: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Reject a waiver request.

    Steps:
        1. Extract identity from JWT
        2. Fetch waiver and validate status is 'requested'
        3. Update DB: status → rejected, set rejected_by/rejected_at/rejection_reason
        4. Emit waiver.rejected audit event
        5. Return updated waiver response

    Note: Rejected waivers are NOT synced to OPA.

    Raises:
        WaiverNotFoundError: Waiver not found for tenant.
        WaiverInvalidStatusError: Waiver not in 'requested' status.
        WaiverServiceError: DB or other internal error.
    """
    # 1. Extract identity
    tenant_id = _extract_tenant_id(token_payload)
    user_id = _extract_user_id(token_payload)

    # 2. Fetch and validate
    row = await _fetch_waiver_for_transition(db, tenant_id, waiver_id)

    # 3. Update DB
    now = datetime.now(timezone.utc)
    waiver_uuid = uuid.UUID(waiver_id)
    updates = {
        "status": "rejected",
        "rejected_by": user_id,
        "rejected_at": now,
        "rejection_reason": reason,
        "updated_at": now,
    }

    try:
        await db.update(
            table=WAIVERS_TABLE,
            primary_key={"waiver_id": waiver_uuid, "tenant_id": tenant_id},
            updates=updates,
        )
    except DatabaseServiceError as exc:
        logger.error("Failed to reject waiver %s: %s", waiver_id, exc)
        raise WaiverServiceError(
            "Failed to reject waiver",
            code="INTERNAL_ERROR",
        ) from exc

    # Merge updates into row for response building
    row.update(updates)

    # 4. Emit audit event
    scope = {
        "resource_type": row.get("scope_resource_type"),
        "resource_id": row.get("scope_resource_id"),
        "action": row.get("scope_action"),
    }
    if row.get("scope_classification"):
        scope["classification"] = row["scope_classification"]
    if row.get("scope_region"):
        scope["region"] = row["scope_region"]
    if row.get("scope_model_id"):
        scope["model_id"] = row["scope_model_id"]
    if row.get("scope_usage_type"):
        scope["usage_type"] = row["scope_usage_type"]

    try:
        emit_waiver_rejected(
            waiver_id=waiver_id,
            scope=scope,
            rejected_by=user_id,
            reason=reason,
            notes=notes,
            token_payload=token_payload,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as exc:
        logger.warning("Failed to emit waiver.rejected audit event: %s", exc)

    # 5. Build response
    return _row_to_response(row)


async def cancel_waiver(
    db: DatabaseService,
    token_payload: Dict[str, Any],
    waiver_id: str,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Cancel a waiver request.

    Validation:
    - Status must be 'requested' or 'approved'
    - Caller must be the original requester (requested_by matches the user
      identity extracted from the JWT via _extract_user_id(token_payload),
      which may use ``sub`` or a fallback claim such as ``preferred_username``)

    If the waiver was approved, the OPA entry is removed.
    If the waiver was requested, only the DB status is updated.
    """
    tenant_id = _extract_tenant_id(token_payload)
    user_id = _extract_user_id(token_payload)

    # Fetch waiver — allow both 'requested' and 'approved'
    try:
        waiver_uuid = uuid.UUID(waiver_id)
    except ValueError:
        raise WaiverServiceError(
            f"Invalid waiver_id format: {waiver_id}",
            code="INVALID_WAIVER_ID",
        )

    # Normalize to canonical lowercase UUID string for all downstream usage
    waiver_id = str(waiver_uuid)

    filters = [
        {"field": "waiver_id", "value": waiver_uuid},
        {"field": "tenant_id", "value": tenant_id},
    ]

    try:
        rows = await db.find(table=WAIVERS_TABLE, filters=filters, limit=1)
    except DatabaseServiceError as exc:
        logger.error("Failed to fetch waiver %s: %s", waiver_id, exc)
        raise WaiverServiceError("Failed to fetch waiver", code="INTERNAL_ERROR") from exc

    if not rows:
        raise WaiverNotFoundError(waiver_id)

    row = rows[0]
    current_status = row.get("status")

    # Validate status — must be 'requested' or 'approved'
    if current_status not in ("requested", "approved"):
        raise WaiverInvalidStatusError(waiver_id, current_status, "requested or approved")

    # Validate caller is the original requester
    if str(row.get("requested_by")) != str(user_id):
        raise WaiverCancelForbiddenError()

    previous_status = current_status
    now = datetime.now(timezone.utc)
    updates = {
        "status": "cancelled",
        "cancelled_at": now,
        "updated_at": now,
    }

    try:
        await db.update(
            table=WAIVERS_TABLE,
            primary_key={"waiver_id": waiver_uuid, "tenant_id": tenant_id},
            updates=updates,
        )
    except DatabaseServiceError as exc:
        logger.error("Failed to cancel waiver %s: %s", waiver_id, exc)
        raise WaiverServiceError(
            "Failed to cancel waiver",
            code="INTERNAL_ERROR",
        ) from exc

    row.update(updates)

    # If the waiver was approved, remove it from OPA
    if previous_status == "approved":
        try:
            policy_svc = PolicyManagerService()
            await asyncio.to_thread(
                policy_svc.remove_policy_waiver,
                tenant=tenant_id,
                waiver_type=row.get("scope_resource_type", "unknown"),
                resource_id=row.get("scope_resource_id", "unknown"),
                waiver_id=waiver_id,
            )
            logger.info("Waiver %s removed from OPA for tenant %s", waiver_id, tenant_id)
        except Exception as exc:
            logger.warning("OPA removal failed for waiver %s (cancellation persisted): %s", waiver_id, exc)

    scope = {
        "resource_type": row.get("scope_resource_type"),
        "resource_id": row.get("scope_resource_id"),
        "action": row.get("scope_action"),
    }
    if row.get("scope_classification"):
        scope["classification"] = row["scope_classification"]
    if row.get("scope_region"):
        scope["region"] = row["scope_region"]

    try:
        emit_waiver_cancelled(
            waiver_id=waiver_id,
            scope=scope,
            previous_status=previous_status,
            token_payload=token_payload,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as exc:
        logger.warning("Failed to emit waiver.cancelled audit event: %s", exc)

    return _row_to_response(row)


async def renew_waiver(
    db: DatabaseService,
    token_payload: Dict[str, Any],
    waiver_id: str,
    justification: str,
    expires_at: datetime,
    evidence_refs: Optional[List[str]] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a renewal request for an existing approved waiver.

    A renewal creates a brand-new waiver row linked to the original via
    "parent_waiver_id".  The new waiver enters the standard "requested"
    status and must be approved before it becomes active.  The original
    waiver remains "approved" throughout the renewal workflow.

    Steps:
        1. Extract tenant_id and user_id from JWT
        2. Fetch the original waiver — must belong to the tenant and be "approved"
        3. Validate renewal window: now must be within ±30 days of original "expires_at"
        4. Normalise new "expires_at" to UTC (schema already validates future / ≤90-day)
        5. Persist new waiver row with "parent_waiver_id" and incremented "renewal_count"
        6. Emit "waiver.renewal_requested" audit event (fire-and-forget)
        7. Return the new waiver response dict

    Raises:
        WaiverNotFoundError: No waiver with the given ID exists for this tenant.
        WaiverInvalidStatusError: Original waiver is not in "approved" status.
        WaiverRenewalWindowError: Current time is outside the ±30-day renewal window.
        WaiverServiceError: Unexpected DB or internal error.
    """
    import math

    # 1. Extract identity (role checks are performed by OPA via authorize_request)
    tenant_id = _extract_tenant_id(token_payload)
    user_id = _extract_user_id(token_payload)

    # 2. Fetch original waiver — enforces tenant isolation and status == "approved"
    original_row = await _fetch_waiver_for_transition(
        db, tenant_id, waiver_id, expected_status="approved"
    )

    # 3. Check renewal window
    now = datetime.now(timezone.utc)
    original_expires_at = original_row.get("expires_at")
    if original_expires_at is not None:
        if getattr(original_expires_at, "tzinfo", None) is None:
            original_expires_at = original_expires_at.replace(tzinfo=timezone.utc)
        else:
            original_expires_at = original_expires_at.astimezone(timezone.utc)
        if abs(now - original_expires_at) > timedelta(days=_RENEWAL_WINDOW_DAYS):
            raise WaiverRenewalWindowError(waiver_id)

    # 4. Normalise new expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    else:
        expires_at = expires_at.astimezone(timezone.utc)
    expires_at_iso = expires_at.isoformat()

    duration_seconds = (expires_at - now).total_seconds()
    max_duration_days = max(math.ceil(duration_seconds / 86400), 1)

    # 5. Build and insert the new waiver row
    new_waiver_id = str(uuid.uuid4())
    now_iso = now.isoformat()

    # waiver_id was already validated and fetched as a UUID object by _fetch_waiver_for_transition
    parent_uuid = original_row.get("waiver_id")

    row = {
        "waiver_id": uuid.UUID(new_waiver_id),
        "tenant_id": tenant_id,
        "scope_resource_type": original_row.get("scope_resource_type"),
        "scope_resource_id": original_row.get("scope_resource_id"),
        "scope_action": original_row.get("scope_action"),
        "scope_classification": original_row.get("scope_classification"),
        "scope_region": original_row.get("scope_region"),
        "scope_model_id": original_row.get("scope_model_id"),
        "scope_usage_type": original_row.get("scope_usage_type"),
        "justification": justification,
        "status": "requested",
        "requested_by": user_id,
        "requested_at": now,
        "expires_at": expires_at,
        "max_duration_days": max_duration_days,
        "evidence_refs": evidence_refs or [],
        "parent_waiver_id": parent_uuid,
        "renewal_count": (original_row.get("renewal_count") or 0) + 1,
        "created_at": now,
        "updated_at": now,
        "version": 1,
    }

    try:
        await db.insert(table=WAIVERS_TABLE, row=row)
    except DatabaseServiceError as exc:
        logger.error("Failed to insert renewal waiver: %s", exc)
        raise WaiverServiceError(
            "Failed to create waiver renewal request",
            code="INTERNAL_ERROR",
        ) from exc

    # Derive scope from the inserted row via _row_to_response to stay consistent
    # with the rest of the API — any new scope fields added to _row_to_response
    # are automatically included here without additional changes.
    scope: Dict[str, Any] = _row_to_response(row)["scope"]

    # 6. Emit audit event (fire-and-forget)
    try:
        emit_waiver_renewal_requested(
            waiver_id=new_waiver_id,
            scope=scope,
            parent_waiver_id=waiver_id,
            justification=justification,
            expires_at=expires_at_iso,
            evidence_refs=evidence_refs,
            token_payload=token_payload,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as exc:
        logger.warning("Failed to emit waiver.renewal_requested audit event: %s", exc)

    # 7. Return response
    renewal_count = (original_row.get("renewal_count") or 0) + 1
    return {
        "waiver_id": new_waiver_id,
        "tenant_id": tenant_id,
        "scope": scope,
        "justification": justification,
        "status": "requested",
        "requested_by": user_id,
        "requested_at": now_iso,
        "expires_at": expires_at_iso,
        "evidence_refs": evidence_refs or [],
        "approval_chain": [],
        "parent_waiver_id": waiver_id,
        "renewal_count": renewal_count,
        "metadata": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
