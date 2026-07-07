"""
Audit logging middleware.

Centralises decision audit event publishing for all ``POST /v1/policies/decide``
requests.  Rich audit events are built by the service layer and attached to
``request.state.audit_event``.  For requests rejected before reaching the
service (400 validation, 401 auth), the middleware builds a simplified
rejection audit event.

Security note:
    JWT decoding in the rejection path uses ``verify_signature=False`` solely
    to populate audit *actor* fields.  No authorisation decision relies on
    this unverified token — it is already rejected.
"""

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import jwt as pyjwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from config.config import get_config, get_decision_audit_mapper
from data.kafkaProducerAdapter import KafkaProducerAdapter, KafkaProducerError

logger = logging.getLogger(__name__)

# Path that requires audit logging
_DECIDE_PATH = "/v1/policies/decide"


class AuditLoggingMiddleware(BaseHTTPMiddleware):
    """
    Middleware that publishes audit events for every
    ``POST /v1/policies/decide`` request, regardless of whether the
    request reached the service layer.

    If the service layer built a rich audit event and stored it on
    ``request.state.audit_event``, that event is published as-is.
    Otherwise (e.g. 400 input-validation or 401 auth rejection), the
    middleware constructs a simplified rejection audit event.

    Accessibility: N/A (server-side middleware, no UI).
    """

    async def dispatch(self, request: Request, call_next):
        """Intercept decide requests, publish audit events post-response."""
        # Only audit POST /v1/policies/decide
        if request.method != "POST" or request.url.path != _DECIDE_PATH:
            return await call_next(request)

        start = time.perf_counter()

        # Cache request body before call_next (for rejection event building).
        # IMPORTANT: reading the body consumes the ASGI receive channel.
        # We must replace request._receive so downstream middleware and the
        # endpoint can re-read the body; otherwise uvicorn blocks on
        # receive() waiting for http.disconnect — causing a deadlock
        # (Starlette <0.36 BaseHTTPMiddleware bug).
        body_bytes = await request.body()

        async def _replay_receive():
            return {"type": "http.request", "body": body_bytes, "more_body": False}

        request._receive = _replay_receive

        response = await call_next(request)

        evaluation_time_ms = round((time.perf_counter() - start) * 1000, 2)

        # Check for rich audit event from service layer
        audit_event = getattr(request.state, "audit_event", None)

        if audit_event:
            # Service-layer event — publish as-is
            _publish_audit_event(audit_event)
        elif response.status_code in (400, 401, 500):
            # Rejection before service layer — build simplified event
            rejection_event = _build_rejection_audit_event(
                request=request,
                body_bytes=body_bytes,
                status_code=response.status_code,
                evaluation_time_ms=evaluation_time_ms,
            )
            if rejection_event:
                _publish_audit_event(rejection_event)

        return response


# ── Rejection audit event builder ──────────────────────────────────────────


def _build_rejection_audit_event(
    request: Request,
    body_bytes: bytes,
    status_code: int,
    evaluation_time_ms: float,
) -> Optional[Dict[str, Any]]:
    """
    Build a simplified audit event for requests rejected before reaching
    the authorization service (e.g. 400 validation, 401 auth).

    Args:
        request: The Starlette request object.
        body_bytes: Cached raw request body.
        status_code: HTTP status code of the response.
        evaluation_time_ms: Wall-clock time for the full request cycle.

    Returns:
        Audit event dict or None if building fails entirely.
    """
    mapper = get_decision_audit_mapper()
    defaults = mapper.get("defaultValues", {})

    # ── Determine rejection reason ────────────────────────────────────────
    if status_code == 401:
        reason_code = "AUTHENTICATION_FAILED"
        reason_message = "JWT verification failed"
        reason_source = "authentication"
    elif status_code == 400:
        reason_code = "INPUT_VALIDATION_FAILED"
        reason_message = "Request rejected by input validation"
        reason_source = "input_validation"
    else:
        reason_code = "INTERNAL_SERVER_ERROR"
        reason_message = "Internal server error"
        reason_source = "system"

    denial_reasons = [{
        "code": reason_code,
        "message": reason_message,
        "source": reason_source,
    }]

    # ── Parse request body (best-effort) ──────────────────────────────────
    request_data: Dict[str, Any] = {}
    try:
        if body_bytes:
            request_data = json.loads(body_bytes)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass

    data = request_data.get("data", {}) if isinstance(request_data, dict) else {}

    # ── Extract actor info from JWT (best-effort, unverified) ─────────────
    actor_id = None
    actor_roles: list = []
    tenant_id = defaults.get("tenant_id", "unknown")
    azp = None
    aud = None

    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:]
        try:
            unverified = pyjwt.decode(token, options={"verify_signature": False})
            actor_id = unverified.get("preferred_username")
            azp = unverified.get("azp")
            aud = unverified.get("aud")
            issuer = unverified.get("iss", "")
            if "/realms/" in issuer:
                tenant_id = issuer.split("/realms/")[-1].strip("/")
            # Extract roles (client → realm fallback)
            if azp:
                actor_roles = (
                    unverified.get("resource_access", {})
                    .get(azp, {})
                    .get("roles", [])
                )
            if not actor_roles:
                actor_roles = unverified.get("realm_access", {}).get("roles", [])
        except Exception:
            pass  # JWT is invalid — audit with defaults

    # ── Derive resource info from request body ────────────────────────────
    resource_type = defaults.get("resource_type", "unknown")
    resource_id = defaults.get("resource_id", "unknown")
    action = defaults.get("action", "unknown")

    if isinstance(data, dict):
        for rule in mapper.get("resourceTypeDetection", []):
            field_value = data.get(rule["requestField"])
            if isinstance(field_value, dict):
                resource_type = rule["type"]
                resource_id = field_value.get(rule["resourceIdField"], resource_id)
                action = field_value.get(rule["actionField"], action)
                break

    event_type = (
        mapper.get("eventTypeBase", "policy.decision.made")
        + mapper.get("eventTypeSuffixes", {}).get("deny", ".denied")
    )

    return {
        # ── Envelope ──────────────────────────────────────────────────
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "event_version": mapper.get("eventVersion", "1.0"),
        "tenant_id": tenant_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        # Actor
        "actor_id": actor_id,
        "actor_roles": actor_roles,
        # Resource
        "resource_type": resource_type,
        "resource_id": resource_id,
        "action": action,
        # ── Payload (request/response only) ──────────────────────────
        "payload": {
            "request_payload": request_data or None,
            "response_payload": None,
        },
        # ── Decision context ─────────────────────────────────────────
        "decision_id": str(uuid.uuid4()),
        "decision": "deny",
        "policy_version": "N/A",
        "evaluation_time_ms": evaluation_time_ms,
        "denial_reasons": denial_reasons,
        "waivers_applied": [],
        # ── JWT metadata ─────────────────────────────────────────────
        "client_azp": azp,
        "client_aud": aud,
        "actor_username": actor_id,
        "source_region": data.get("region") if isinstance(data, dict) else None,
        # ── Classification context ───────────────────────────────────
        "data_class": (
            data.get("classification_context", {}).get("data_class")
            if isinstance(data.get("classification_context"), dict) else None
        ),
        "target_region": (
            data.get("resource", {}).get("target_region")
            if isinstance(data.get("resource"), dict) else None
        ),
        # ── Access context ───────────────────────────────────────────
        "access_context_category": (
            data.get("access_context", {}).get("category")
            if isinstance(data.get("access_context"), dict) else None
        ),
        "access_context_action": (
            data.get("access_context", {}).get("action")
            if isinstance(data.get("access_context"), dict) else None
        ),
        "access_context_role": (
            data.get("access_context", {}).get("role")
            if isinstance(data.get("access_context"), dict) else None
        ),
        # ── API context ──────────────────────────────────────────────
        "api_uri": data.get("api", {}).get("uri") if isinstance(data.get("api"), dict) else None,
        "api_verb": data.get("api", {}).get("verb") if isinstance(data.get("api"), dict) else None,
        # ── GraphQL context ──────────────────────────────────────────
        "graphql_type": data.get("graphql", {}).get("type") if isinstance(data.get("graphql"), dict) else None,
        "graphql_operation": data.get("graphql", {}).get("operation") if isinstance(data.get("graphql"), dict) else None,
        # ── Agent / Connector / Tool / Model context ─────────────────
        "agent_id": data.get("agent", {}).get("agent_id") if isinstance(data.get("agent"), dict) else None,
        "connector_id": data.get("connector", {}).get("connector_id") if isinstance(data.get("connector"), dict) else None,
        "tool_id": data.get("tool", {}).get("tool_id") if isinstance(data.get("tool"), dict) else None,
        "model_id": data.get("model", {}).get("model_id") if isinstance(data.get("model"), dict) else None,
        "model_usage_type": data.get("model", {}).get("usage_type") if isinstance(data.get("model"), dict) else None,
        # ── Tracing ──────────────────────────────────────────────────
        "trace_id": request.headers.get("x-trace-id"),
        "request_id": request.headers.get("x-request-id"),
        # ── Provenance ───────────────────────────────────────────────
        "service": mapper.get("service", "decision-service"),
        "region": (
            (data.get("region") if isinstance(data, dict) else None)
            or defaults.get("region", "unknown")
        ),
        # ── Integrity (MVP — null) ───────────────────────────────────
        "previous_event_hash": None,
        "signature": None,
    }


# ── Publishing helpers (moved from authorizationService) ───────────────────


def _publish_audit_event(audit_event: Dict[str, Any]) -> None:
    """
    Publish an audit event to Kafka (fire-and-forget).

    A Kafka failure is logged but never propagated — the authorization
    response must not be affected by audit publishing issues.
    """
    try:
        config = get_config()
        kafka_config = config.get("kafka")
        if kafka_config is None:
            logger.debug("Kafka not configured — skipping audit publish")
            return
        topic = kafka_config.get("auditTopic", "secgov.audit.events")

        loop: Optional[asyncio.AbstractEventLoop] = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            pass

        if loop and loop.is_running():
            loop.create_task(_async_publish(topic, audit_event))
        else:
            asyncio.run(_async_publish(topic, audit_event))
    except Exception as exc:
        logger.debug("Failed to publish audit event: %s", exc)
        logger.error("Failed to publish audit event.")


async def _async_publish(topic: str, audit_event: Dict[str, Any]) -> None:
    """Async helper that obtains the producer singleton and sends the message."""
    try:
        producer = await KafkaProducerAdapter.get_instance()
        await producer.send_message(
            topic=topic,
            value=audit_event,
            key=audit_event.get("tenant_id"),
            headers={"event_type": "decision_audit"},
        )
        logger.info("Audit event published: event_id=%s", audit_event.get("event_id"))
    except KafkaProducerError as exc:
        logger.debug("Kafka delivery failed for audit event: %s", exc)
        logger.error("Kafka delivery failed for audit event.")
    except Exception as exc:
        logger.debug("Unexpected error publishing audit event: %s", exc)
        logger.error("Unexpected error publishing audit event.")
