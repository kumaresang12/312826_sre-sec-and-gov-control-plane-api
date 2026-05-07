"""
Waiver audit-event emission service.

Centralises building and publishing of audit events for the waiver
lifecycle endpoints.  Follows the same pattern as evidencePackAuditService
so every audit event flows to the same ``secgov.audit.events`` Kafka topic.

Every event envelope follows the shared schema:
    event_id, event_type, event_version, tenant_id, timestamp,
    actor_id, actor_roles, resource_type, resource_id, action, payload,
    trace_id, request_id, service, region,
    previous_event_hash, signature
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

import middleware.auditLogging as _audit_logging
from service.authorizationService import (
    extract_dynamic_roles,
    extract_realm_from_issuer,
)

logger = logging.getLogger(__name__)

# ── Event-type constants ───────────────────────────────────────────────────
EVENT_WAIVER_REQUESTED = "waiver.requested"
EVENT_WAIVER_APPROVED = "waiver.approved"
EVENT_WAIVER_REJECTED = "waiver.rejected"
EVENT_WAIVER_CANCELLED = "waiver.cancelled"
EVENT_WAIVER_RENEWAL_REQUESTED = "waiver.renewal_requested"
EVENT_WAIVER_EXPIRED = "waiver.expired"

_EVENT_VERSION = "1.0"
_SERVICE_NAME = "waiver-service"
_RESOURCE_TYPE = "waiver"


# ── Actor / tenant helpers ────────────────────────────────────────────────

def _resolve_tenant_id(
    token_payload: Optional[Mapping[str, Any]],
    explicit_tenant_id: Optional[str],
) -> str:
    if explicit_tenant_id:
        return explicit_tenant_id
    if token_payload:
        issuer = token_payload.get("iss", "")
        if issuer:
            realm = extract_realm_from_issuer(issuer)
            if realm and realm != "unknown":
                return realm
    return "unknown"


def _resolve_actor_id(token_payload: Optional[Mapping[str, Any]]) -> Optional[str]:
    if not token_payload:
        return None
    return token_payload.get("preferred_username") or token_payload.get("sub")


def _resolve_actor_roles(token_payload: Optional[Mapping[str, Any]]) -> list:
    if not token_payload:
        return []
    roles = token_payload.get("roles")
    if isinstance(roles, list):
        return roles
    try:
        return extract_dynamic_roles(dict(token_payload)) or []
    except Exception:
        return []


def _resolve_region(token_payload: Optional[Mapping[str, Any]]) -> str:
    if token_payload and token_payload.get("region"):
        return str(token_payload["region"])
    return "unknown"


# ── Envelope builder ──────────────────────────────────────────────────────

def build_event(
    *,
    event_type: str,
    action: str,
    waiver_id: str,
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    payload: Optional[Mapping[str, Any]] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build an audit event envelope for a waiver lifecycle transition."""
    merged_payload: Dict[str, Any] = {"waiver_id": waiver_id}
    if payload:
        for key, value in payload.items():
            if key == "waiver_id":
                continue
            merged_payload[key] = value

    return {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "event_version": _EVENT_VERSION,
        "tenant_id": _resolve_tenant_id(token_payload, tenant_id),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "actor_id": _resolve_actor_id(token_payload),
        "actor_roles": _resolve_actor_roles(token_payload),
        "resource_type": _RESOURCE_TYPE,
        "resource_id": waiver_id,
        "action": action,
        "payload": merged_payload,
        "trace_id": trace_id,
        "request_id": request_id,
        "service": _SERVICE_NAME,
        "region": _resolve_region(token_payload),
        "previous_event_hash": None,
        "signature": None,
    }


def _safe_publish(event: Dict[str, Any], *, context: str) -> None:
    """Fire-and-forget publish — audit failures never impact API response."""
    try:
        _audit_logging._publish_audit_event(event)
    except Exception as exc:
        logger.warning("Waiver audit publish failed (%s): %s", context, exc)


# ── Public emit helpers ───────────────────────────────────────────────────

def emit_waiver_requested(
    *,
    waiver_id: str,
    scope: Dict[str, Any],
    justification: str,
    expires_at: str,
    evidence_refs: Optional[list] = None,
    metadata: Optional[Dict[str, Any]] = None,
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit ``waiver.requested`` when a waiver request is created."""
    event = build_event(
        event_type=EVENT_WAIVER_REQUESTED,
        action="created",
        waiver_id=waiver_id,
        token_payload=token_payload,
        tenant_id=tenant_id,
        payload={
            "scope": scope,
            "justification": justification,
            "expires_at": expires_at,
            "evidence_refs": evidence_refs or [],
            "metadata": metadata or {},
            "status": "requested",
        },
        trace_id=trace_id,
        request_id=request_id,
    )
    try:
        _safe_publish(event, context="waiver.requested")
    except Exception as exc:
        logger.warning("Unexpected error in emit_waiver_requested: %s", exc)
    return event


def emit_waiver_expired(
    *,
    waiver_id: str,
    expires_at: Optional[str],
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit ``waiver.expired`` when a waiver is cleaned up after its expiry date.

    This event is fired by the expiry cron job — there is no live HTTP request
    context, so ``token_payload`` is intentionally omitted.  The actor fields
    will resolve to ``None`` / ``[]``, which is expected for system-initiated
    lifecycle events.
    """
    event = build_event(
        event_type=EVENT_WAIVER_EXPIRED,
        action="expired",
        waiver_id=waiver_id,
        token_payload=None,
        tenant_id=tenant_id,
        payload={"expires_at": expires_at},
        trace_id=trace_id,
        request_id=request_id,
    )
    try:
        _safe_publish(event, context="waiver.expired")
    except Exception as exc:
        logger.warning("Unexpected error in emit_waiver_expired: %s", exc)
    return event
