"""
Evidence pack audit-event emission service.

Centralises building and publishing of audit events for the evidence-pack
lifecycle endpoints (``/generate``, ``/validate``, ``/export``).  Reuses the
Kafka publishing helper (``_publish_audit_event``) already exposed by
``service.authorizationService`` so every audit event — decision-API or
evidence-API — flows to the same ``secgov.audit.events`` topic and is
consumed into the unified ``audit_events`` PostgreSQL table.

Every event envelope follows the shared schema:

    event_id, event_type, event_version, tenant_id, timestamp,
    actor_id, actor_roles, resource_type, resource_id, action, payload,
    trace_id, request_id, service, region,
    previous_event_hash, signature

The per-endpoint helper functions (``emit_generating``, ``emit_generated``,
``emit_validating``, ``emit_validated``, ``emit_incomplete``,
``emit_exported``) wrap ``_publish_audit_event`` and guarantee that audit
failures are swallowed (never affect the API response).
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Mapping, Optional

import middleware.auditLogging as _audit_logging
from service.authorizationService import (
    extract_dynamic_roles,
    extract_realm_from_issuer,
)

logger = logging.getLogger(__name__)

# ── Event-type constants ───────────────────────────────────────────────────
EVENT_GENERATING = "evidence.pack.generating"
EVENT_GENERATED = "evidence.pack.generated"
EVENT_VALIDATING = "evidence.pack.validating"
EVENT_VALIDATED = "evidence.pack.validated"
EVENT_INCOMPLETE = "evidence.pack.incomplete"
EVENT_EXPORTED = "evidence.pack.exported"

_EVENT_VERSION = "1.0"
_SERVICE_NAME = "evidence-service"
_RESOURCE_TYPE = "evidence_pack"


# ── Actor / tenant helpers ────────────────────────────────────────────────

def _resolve_tenant_id(
    token_payload: Optional[Mapping[str, Any]],
    explicit_tenant_id: Optional[str],
) -> str:
    """Prefer the explicit tenant_id; otherwise derive from the JWT issuer."""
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
    return (
        token_payload.get("preferred_username")
        or token_payload.get("sub")
    )


def _resolve_actor_roles(token_payload: Optional[Mapping[str, Any]]) -> list:
    if not token_payload:
        return []
    # Prefer explicit roles claim when present (e.g. mapped_claims re-used);
    # otherwise derive from resource_access / realm_access.
    roles = token_payload.get("roles")
    if isinstance(roles, list):
        return roles
    try:
        return extract_dynamic_roles(dict(token_payload)) or []
    except Exception:  # pragma: no cover - defensive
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
    pack_id: str,
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    payload: Optional[Mapping[str, Any]] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build an audit event envelope for an evidence-pack lifecycle transition.

    ``payload`` carries the event-specific details (pack_id, validation_status,
    parameters, …). ``pack_id`` is always included — the caller does not need
    to duplicate it in ``payload``.
    """
    merged_payload: Dict[str, Any] = {"pack_id": pack_id}
    if payload:
        for key, value in payload.items():
            if key == "pack_id":
                continue  # pack_id already set at root of payload dict
            merged_payload[key] = value

    return {
        # ── Envelope ────────────────────────────────────────────────
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "event_version": _EVENT_VERSION,
        "tenant_id": _resolve_tenant_id(token_payload, tenant_id),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        # ── Actor ───────────────────────────────────────────────────
        "actor_id": _resolve_actor_id(token_payload),
        "actor_roles": _resolve_actor_roles(token_payload),
        # ── Resource ────────────────────────────────────────────────
        "resource_type": _RESOURCE_TYPE,
        "resource_id": pack_id,
        "action": action,
        # ── Payload (event-specific context) ───────────────────────
        "payload": merged_payload,
        # ── Tracing ─────────────────────────────────────────────────
        "trace_id": trace_id,
        "request_id": request_id,
        # ── Provenance ──────────────────────────────────────────────
        "service": _SERVICE_NAME,
        "region": _resolve_region(token_payload),
        # ── Integrity (MVP — null) ──────────────────────────────────
        "previous_event_hash": None,
        "signature": None,
    }


def _safe_publish(event: Dict[str, Any], *, context: str) -> None:
    """Fire-and-forget publish with defensive error handling.

    The underlying ``_publish_audit_event`` already swallows its own Kafka
    errors; this wrapper adds a defensive catch so that any pre-publish
    construction failure in this module cannot impact the caller's response.
    """
    try:
        _audit_logging._publish_audit_event(event)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug(
            "Evidence-pack audit publish failed (%s): %s", context, exc
        )
        logger.warning("Evidence-pack audit event publish failed.")


# ── Public emit helpers ───────────────────────────────────────────────────

def emit_generating(
    *,
    pack_id: str,
    parameters: Optional[Mapping[str, Any]] = None,
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit ``evidence.pack.generating`` when /generate begins.

    ``parameters`` is the caller-provided generation request (control_set,
    time_window, options, …).  It is persisted under ``payload.parameters``.
    """
    event = build_event(
        event_type=EVENT_GENERATING,
        action="generate",
        pack_id=pack_id,
        token_payload=token_payload,
        tenant_id=tenant_id,
        payload={"parameters": dict(parameters) if parameters else {}},
        trace_id=trace_id,
        request_id=request_id,
    )
    _safe_publish(event, context="generating")
    return event


def emit_generated(
    *,
    pack_id: str,
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit ``evidence.pack.generated`` when generation completes successfully."""
    event = build_event(
        event_type=EVENT_GENERATED,
        action="generate",
        pack_id=pack_id,
        token_payload=token_payload,
        tenant_id=tenant_id,
        payload=None,
        trace_id=trace_id,
        request_id=request_id,
    )
    _safe_publish(event, context="generated")
    return event


def emit_validating(
    *,
    pack_id: str,
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit ``evidence.pack.validating`` when /validate begins."""
    event = build_event(
        event_type=EVENT_VALIDATING,
        action="validate",
        pack_id=pack_id,
        token_payload=token_payload,
        tenant_id=tenant_id,
        payload=None,
        trace_id=trace_id,
        request_id=request_id,
    )
    _safe_publish(event, context="validating")
    return event


def emit_validated(
    *,
    pack_id: str,
    validation_status: Optional[str],
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit ``evidence.pack.validated`` with the final validation_status.

    If ``validation_status == 'incomplete'`` the caller should instead use
    :func:`emit_incomplete`; this helper makes no assumption and always
    records the provided status verbatim.
    """
    event = build_event(
        event_type=EVENT_VALIDATED,
        action="validate",
        pack_id=pack_id,
        token_payload=token_payload,
        tenant_id=tenant_id,
        payload={"validation_status": validation_status},
        trace_id=trace_id,
        request_id=request_id,
    )
    _safe_publish(event, context="validated")
    return event


def emit_incomplete(
    *,
    pack_id: str,
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit ``evidence.pack.incomplete`` when validation yields an incomplete pack."""
    event = build_event(
        event_type=EVENT_INCOMPLETE,
        action="validate",
        pack_id=pack_id,
        token_payload=token_payload,
        tenant_id=tenant_id,
        payload=None,
        trace_id=trace_id,
        request_id=request_id,
    )
    _safe_publish(event, context="incomplete")
    return event


def emit_exported(
    *,
    pack_id: str,
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit ``evidence.pack.exported`` when an export has been assembled."""
    event = build_event(
        event_type=EVENT_EXPORTED,
        action="export",
        pack_id=pack_id,
        token_payload=token_payload,
        tenant_id=tenant_id,
        payload=None,
        trace_id=trace_id,
        request_id=request_id,
    )
    _safe_publish(event, context="exported")
    return event


def emit_validation_outcome(
    *,
    pack_id: str,
    validation_status: Optional[str],
    token_payload: Optional[Mapping[str, Any]] = None,
    tenant_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Convenience emitter that routes to ``validated`` or ``incomplete``.

    Emits ``evidence.pack.incomplete`` when *validation_status* is the string
    ``"incomplete"`` (case-insensitive); otherwise emits
    ``evidence.pack.validated`` and includes the status in the payload.
    """
    if isinstance(validation_status, str) and validation_status.strip().lower() == "incomplete":
        return emit_incomplete(
            pack_id=pack_id,
            token_payload=token_payload,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    return emit_validated(
        pack_id=pack_id,
        validation_status=validation_status,
        token_payload=token_payload,
        tenant_id=tenant_id,
        trace_id=trace_id,
        request_id=request_id,
    )


__all__: Iterable[str] = (
    "EVENT_GENERATING",
    "EVENT_GENERATED",
    "EVENT_VALIDATING",
    "EVENT_VALIDATED",
    "EVENT_INCOMPLETE",
    "EVENT_EXPORTED",
    "build_event",
    "emit_generating",
    "emit_generated",
    "emit_validating",
    "emit_validated",
    "emit_incomplete",
    "emit_exported",
    "emit_validation_outcome",
)
