import asyncio
import json
import time
import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from config.config import get_config, get_jwt_mapper, get_decision_audit_mapper
from data.opaAdapter import evaluate_policy
from data.kafkaProducerAdapter import KafkaProducerAdapter, KafkaProducerError

logger = logging.getLogger(__name__)


def extract_dynamic_roles(jwt_payload: Dict[str, Any]) -> List[str]:
    """
    Extract roles from JWT based on the aud (audience) claim for OBO tokens,
    falling back to azp (authorized party) for normal tokens, then realm roles.

    This allows the application to work with any Keycloak client (temporal, marketplace, etc.)
    without hardcoding the client name.

    Args:
        jwt_payload: The decoded JWT payload

    Returns:
        List of role strings
    """
    resource_access = jwt_payload.get('resource_access') or {}
    if not isinstance(resource_access, dict):
        resource_access = {}

    # OBO detection: Keycloak sets aud as a single string (the requested audience)
    # in token exchange flows. Normal tokens have aud as a list of service audiences
    # whose resource_access roles are unrelated service-level permissions — we skip those.
    aud_claim = jwt_payload.get('aud')
    azp = jwt_payload.get('azp')

    # Try aud-based roles first (OBO flow: aud is a single string and differs from azp)
    if isinstance(aud_claim, str) and aud_claim != azp:
        aud_roles = resource_access.get(aud_claim, {}).get('roles', [])
        if aud_roles:
            logger.debug(f"Extracted {len(aud_roles)} roles from audience client '{aud_claim}' (OBO flow)")
            return aud_roles

    # Try azp-based roles (normal flow)
    if azp:
        azp_roles = resource_access.get(azp, {}).get('roles', [])
        if azp_roles:
            logger.debug(f"Extracted {len(azp_roles)} roles from client '{azp}'")
            return azp_roles

    # Fallback to realm roles
    realm_roles = jwt_payload.get('realm_access', {}).get('roles', [])
    if realm_roles:
        logger.debug(f"Extracted {len(realm_roles)} realm roles as fallback")
        return realm_roles

    logger.warning("No roles found in JWT payload")
    return []


def extract_realm_from_issuer(issuer_url: str) -> str:
    """
    Extract realm name from Keycloak issuer URL.
    
    Example: "https://keycloak.com/realms/my-realm" -> "my-realm"
    
    Args:
        issuer_url: The issuer URL from JWT token
        
    Returns:
        Extracted realm name or "unknown" if extraction fails
    """
    try:
        if '/realms/' in issuer_url:
            return issuer_url.split('/realms/')[-1].strip('/')
        return "unknown"
    except Exception as e:
        logger.debug("Failed to extract realm from issuer: %s", e)
        logger.warning("Failed to extract realm from issuer.")
        return "unknown"


def validate_issuer(issuer_url: str) -> bool:
    """
    Validate that the JWT issuer URL comes from the configured Keycloak instance.
    This allows any realm from the trusted Keycloak instance without maintaining a whitelist.
    
    Args:
        issuer_url: The issuer URL from JWT token (e.g., "https://keycloak.com/realms/tenant_a")
        
    Returns:
        True if issuer is from the configured Keycloak instance, False otherwise
    """
    config = get_config()
    keycloak_url = config.get('keycloak', {}).get('url', '')
    
    if not keycloak_url or not issuer_url:
        return False
    
    # Normalize URLs (remove trailing slashes)
    keycloak_base = keycloak_url.rstrip('/')
    issuer_base = issuer_url.rstrip('/')
    
    # Check if issuer starts with the configured Keycloak URL
    # This ensures tokens only come from our trusted Keycloak instance
    return issuer_base.startswith(keycloak_base)


def load_jwt_mapper():
    """Load JWT claims mapper configuration."""
    try:
        return get_jwt_mapper()
    except Exception as e:
        logger.debug("Failed to load JWT mapper: %s", e)
        logger.error("Failed to load JWT mapper.")
        return None

def extract_claim_value(jwt_payload: Dict[str, Any], claim_path: str) -> Any:
    """Extract claim value using dot notation path."""
    try:
        keys = claim_path.split('.')
        value = jwt_payload
        for key in keys:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return None
        return value
    except Exception:
        return None

def map_jwt_claims(jwt_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Map JWT claims according to configuration."""
    mapper = load_jwt_mapper()
    if not mapper:
        return {}
    
    mapped_claims = {}
    for target_claim, source_path in mapper['claimMappings'].items():
        # Handle dynamic role extraction based on azp claim
        if target_claim == 'roles' and '{{azp}}' in source_path:
            value = extract_dynamic_roles(jwt_payload)
        else:
            value = extract_claim_value(jwt_payload, source_path)
        if value is not None:
            mapped_claims[target_claim] = value
    
    # Apply default values for missing claims
    if 'defaultValues' in mapper:
        for claim, default_value in mapper['defaultValues'].items():
            if claim not in mapped_claims or mapped_claims[claim] is None:
                mapped_claims[claim] = default_value
    
    # Extract realm name from issuer URL for tenant_id
    if 'tenant_id' in mapped_claims and isinstance(mapped_claims['tenant_id'], str):
        if '/realms/' in mapped_claims['tenant_id']:
            mapped_claims['tenant_id'] = extract_realm_from_issuer(mapped_claims['tenant_id'])
            logger.debug(f"Extracted tenant_id from issuer: {mapped_claims['tenant_id']}")
    
    return mapped_claims

def validate_required_claims(mapped_claims: Dict[str, Any]) -> List[str]:
    """Validate that all required claims are present."""
    mapper = load_jwt_mapper()
    if not mapper:
        return ["JWT mapper configuration not found"]
    
    missing_claims = []
    for required_claim in mapper['requiredClaims']:
        if required_claim not in mapped_claims or mapped_claims[required_claim] is None:
            missing_claims.append(required_claim)
    
    return missing_claims

def build_opa_input(mapped_claims: Dict[str, Any], request_data: Dict[str, Any], headers: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build OPA input from mapped claims, request data, and headers using template."""
    mapper = load_jwt_mapper()
    headers = headers or {}
    
    if not mapper or 'opaRequestMapping' not in mapper:
        # Fallback to default structure
        result = {
            "jwt": {
                "tenant_id": mapped_claims.get("tenant_id"),
                "roles": mapped_claims.get("roles", []),
                "azp": mapped_claims.get("azp"),
                "aud": mapped_claims.get("aud"),
                "sub": mapped_claims.get("sub")
            },
            "trace_context": {
                "trace_id": headers.get("x-trace-id"),
                "run_id": headers.get("x-request-id")
            }
        }
        # Add api or graphql based on what's present
        if "api" in request_data.get("data", {}):
            result["api"] = {
                "uri": request_data.get("data", {}).get("api", {}).get("uri"),
                "action": request_data.get("data", {}).get("api", {}).get("verb")
            }
        if "graphql" in request_data.get("data", {}):
            result["graphql"] = {
                "type": request_data.get("data", {}).get("graphql", {}).get("type"),
                "operation": request_data.get("data", {}).get("graphql", {}).get("operation")
            }
        if "agent" in request_data.get("data", {}):
            agent_data = request_data["data"]["agent"]
            result["agent"] = {
                "agent_id": agent_data.get("agent_id"),
                "source_agent_id": agent_data.get("source_agent_id"),
                "tools": agent_data.get("tools"),
                "connectors": agent_data.get("connectors")
            }
        if "connector" in request_data.get("data", {}):
            conn_data = request_data["data"]["connector"]
            result["connector"] = {
                "connector_id": conn_data.get("connector_id"),
                "action": conn_data.get("action")
            }
        if "tool" in request_data.get("data", {}):
            tool_data = request_data["data"]["tool"]
            result["tool"] = {
                "tool_id": tool_data.get("tool_id"),
                "action": tool_data.get("action")
            }
        if "model" in request_data.get("data", {}):
            model_data = request_data["data"]["model"]
            result["model"] = {
                "model_id": model_data.get("model_id"),
                "usage_type": model_data.get("usage_type")
            }
        if "metadata" in request_data.get("data", {}):
            result.setdefault("jsonRequest", {})["data"] = request_data["data"]["metadata"]
        if "classification_context" in request_data.get("data", {}):
            result["classification_context"] = request_data["data"]["classification_context"]
        if "access_context" in request_data.get("data", {}):
            result["access_context"] = request_data["data"]["access_context"]
        if "resource" in request_data.get("data", {}):
            result["resource"] = request_data["data"]["resource"]
        return result
    
    # Use template mapping
    template = mapper['opaRequestMapping']['input']
    
    def replace_placeholders(obj, claims, req_data, hdrs):
        if isinstance(obj, dict):
            result = {}
            for key, value in obj.items():
                result[key] = replace_placeholders(value, claims, req_data, hdrs)
            return result
        elif isinstance(obj, list):
            return [replace_placeholders(item, claims, req_data, hdrs) for item in obj]
        elif isinstance(obj, str) and obj.startswith('{{') and obj.endswith('}}'):
            placeholder = obj[2:-2].strip()
            if placeholder.startswith('request.'):
                # Handle request data placeholders
                path = placeholder[8:]  # Remove 'request.'
                keys = path.split('.')
                value = req_data
                for k in keys:
                    value = value.get(k) if isinstance(value, dict) else None
                return value
            elif placeholder.startswith('headers.'):
                # Handle header placeholders
                header_key = placeholder[8:]  # Remove 'headers.'
                return hdrs.get(header_key)
            else:
                # Handle claim placeholders
                return claims.get(placeholder)
        else:
            return obj
    
    opa_input = replace_placeholders(template, mapped_claims, request_data, headers)

    # Remove None values and empty objects to keep OPA input clean
    def clean_none_values(obj):
        if isinstance(obj, dict):
            cleaned = {}
            for k, v in obj.items():
                cleaned_v = clean_none_values(v)
                # Keep the value if it's not None and not an empty dict/list
                if cleaned_v is not None and cleaned_v != {} and cleaned_v != []:
                    cleaned[k] = cleaned_v
            return cleaned
        elif isinstance(obj, list):
            return [clean_none_values(item) for item in obj if item is not None]
        else:
            return obj
    
    return clean_none_values(opa_input)

def _derive_event_type(
    decision: str,
    waivers_applied: List[Any],
) -> str:
    """Derive the event_type based on decision outcome and waivers."""
    mapper = get_decision_audit_mapper()
    base = mapper.get("eventTypeBase", "policy.decision.made")
    suffixes = mapper.get("eventTypeSuffixes", {})

    if decision == "allow" and waivers_applied:
        return base + suffixes.get("allow_waived", ".allow.waived")
    if decision == "allow":
        return base + suffixes.get("allow", ".allow")
    return base + suffixes.get("deny", ".denied")


def _derive_resource_info(
    request_data: Dict[str, Any],
) -> tuple:
    """Derive resource_type, resource_id, and action from the request data.

    Returns:
        (resource_type, resource_id, action)
    """
    mapper = get_decision_audit_mapper()
    defaults = mapper.get("defaultValues", {})
    data = request_data.get("data", {})

    for rule in mapper.get("resourceTypeDetection", []):
        field_value = data.get(rule["requestField"])
        if isinstance(field_value, dict):
            resource_type = rule["type"]
            resource_id = field_value.get(rule["resourceIdField"], defaults.get("resource_id", "unknown"))
            action = field_value.get(rule["actionField"], defaults.get("action", "unknown"))
            return resource_type, resource_id, action

    return (
        defaults.get("resource_type", "unknown"),
        defaults.get("resource_id", "unknown"),
        defaults.get("action", "unknown"),
    )


def _build_audit_event(
    mapped_claims: Dict[str, Any],
    request_data: Dict[str, Any],
    response_payload: Dict[str, Any],
    headers: Optional[Dict[str, Any]] = None,
    evaluation_time_ms: int = 0,
    opa_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Build an audit event dict aligned to the unified audit_events schema.

    Uses the ``DECISION_AUDIT_MAPPER`` configuration to derive envelope
    fields (event_type, resource_type, action, service, etc.) and packs
    decision-specific context into the ``payload`` JSONB column.

    Args:
        mapped_claims: JWT claims mapped via the JWT mapper.
        request_data: Original authorization request body.
        response_payload: The authorization response dict.
        headers: Request headers (trace context).
        evaluation_time_ms: OPA evaluation latency.
        opa_result: Raw OPA evaluation result (for waivers_applied).
    """
    mapper = get_decision_audit_mapper()
    defaults = mapper.get("defaultValues", {})
    headers = headers or {}
    data = request_data.get("data", {})
    opa_result = opa_result or {}

    # Derive envelope fields
    decision = response_payload.get("decision", "deny")
    waivers_applied = opa_result.get("waivers_applied", [])
    event_type = _derive_event_type(decision, waivers_applied)
    resource_type, resource_id, action = _derive_resource_info(request_data)

    return {
        # ── Envelope ─────────────────────────────────────────────────
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "event_version": mapper.get("eventVersion", "1.0"),
        "tenant_id": mapped_claims.get("tenant_id", defaults.get("tenant_id", "unknown")),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        # Actor
        "actor_id": mapped_claims.get(mapper.get("actorIdClaim", "preferred_username")),
        "actor_roles": mapped_claims.get("roles", []),
        # Resource
        "resource_type": resource_type,
        "resource_id": resource_id,
        "action": action,
        # ── Payload (request/response only) ──────────────────────────
        "payload": {
            "request_payload": request_data,
            "response_payload": response_payload,
        },
        # ── Decision context ─────────────────────────────────────────
        "decision_id": str(uuid.uuid4()),
        "decision": decision,
        "policy_version": response_payload.get("policy_version", "v1.0.0"),
        "evaluation_time_ms": evaluation_time_ms,
        "denial_reasons": response_payload.get("reasons", []),
        "waivers_applied": waivers_applied,
        # ── JWT metadata ─────────────────────────────────────────────
        "client_azp": mapped_claims.get("azp"),
        "client_aud": mapped_claims.get("aud"),
        "actor_username": mapped_claims.get("preferred_username"),
        "source_region": data.get("region") or mapped_claims.get("region"),
        # ── Classification context ───────────────────────────────────
        "data_class": data.get("classification_context", {}).get("data_class") if isinstance(data.get("classification_context"), dict) else None,
        "target_region": data.get("resource", {}).get("target_region") if isinstance(data.get("resource"), dict) else None,
        # ── Access context ───────────────────────────────────────────
        "access_context_category": data.get("access_context", {}).get("category") if isinstance(data.get("access_context"), dict) else None,
        "access_context_action": data.get("access_context", {}).get("action") if isinstance(data.get("access_context"), dict) else None,
        "access_context_role": data.get("access_context", {}).get("role") if isinstance(data.get("access_context"), dict) else None,
        "access_context_workspace_id": data.get("access_context", {}).get("workspace_id") if isinstance(data.get("access_context"), dict) else None,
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
        "trace_id": headers.get("x-trace-id"),
        "request_id": headers.get("x-request-id"),
        # ── Provenance ───────────────────────────────────────────────
        "service": mapper.get("service", "decision-service"),
        "region": data.get("region") or mapped_claims.get("region") or defaults.get("region", "unknown"),
        # ── Integrity (MVP — null) ───────────────────────────────────
        "previous_event_hash": None,
        "signature": None,
    }


def _set_audit_event(audit_sink: Any, audit_event: Dict[str, Any]) -> None:
    """Store an audit event on the sink so the middleware can publish it."""
    if audit_sink is not None:
        try:
            audit_sink.audit_event = audit_event
        except Exception as exc:
            logger.debug("Failed to set audit event on sink: %s", exc)
            logger.warning("Failed to set audit event on sink.")


def evaluate_authorization_service(jwt_payload: Dict[str, Any], request_data: Dict[str, Any], headers: Optional[Dict[str, Any]] = None, audit_sink: Any = None) -> Dict[str, Any]:
    """
    Evaluate authorization decision using OPA.
    
    Args:
        jwt_payload: Decoded JWT token payload
        request_data: Authorization request data
        headers: Request headers (including trace context)
    
    Returns:
        Authorization response dictionary
    """
    timestamp = int(time.time_ns())
    mapped_claims: Dict[str, Any] = {}
    
    try:
        # Map JWT claims
        mapped_claims = map_jwt_claims(jwt_payload)
        logger.info(f"Mapped JWT claims: {json.dumps(mapped_claims, indent=2)}")
        
        # Validate required claims
        missing_claims = validate_required_claims(mapped_claims)
        if missing_claims:
            response = {
                "decision": "deny",
                "reasons": [{
                    "code": "JWT_VALIDATION_FAILED",
                    "message": f"JWT missing required claims: {', '.join(missing_claims)}",
                    "source": "jwt_validation"
                }],
                "waivers_applied": [],
                "tenant_id": mapped_claims.get("tenant_id", "unknown"),
                "policy_version": "v1.0.0",
                "timestamp": timestamp
            }
            _set_audit_event(audit_sink, _build_audit_event(mapped_claims, request_data, response, headers, evaluation_time_ms=0))
            return response
        
        # Build OPA input
        opa_input = build_opa_input(mapped_claims, request_data, headers)
        logger.info(
            f"Built OPA input for policy evaluation "
            f"(tenant_id={mapped_claims.get('tenant_id', 'unknown')!r}, "
            f"input_keys={list(opa_input.keys())})"
        )
        logger.debug(f"Full OPA input: {json.dumps(opa_input, indent=2)}")
        
        # Evaluate policy with timing
        config = get_config()
        policy_path = config.get('opa', {}).get('authzPolicy', 'authz/decision')

        opa_start = time.monotonic()
        result = evaluate_policy(policy_path, opa_input)
        evaluation_time_ms = int((time.monotonic() - opa_start) * 1000)

        _decision = result.get("decision") if result else None
        _policy_version = result.get("policy_version") if result else None
        logger.info(
            f"OPA evaluation result: decision={_decision!r}, "
            f"policy_version={_policy_version!r}, "
            f"evaluation_time_ms={evaluation_time_ms}"
        )
        logger.debug(f"Full OPA evaluation result: {json.dumps(result, indent=2) if result else 'None'}")
        if result is None:
            response = {
                "decision": "deny",
                "reasons": [{
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "Failed to evaluate authorization policy",
                    "source": "opa"
                }],
                "waivers_applied": [],
                "tenant_id": mapped_claims.get("tenant_id", "unknown"),
                "policy_version": "v1.0.0",
                "timestamp": timestamp
            }
            _set_audit_event(audit_sink, _build_audit_event(mapped_claims, request_data, response, headers, evaluation_time_ms))
            return response
        
        # Format response
        decision = "allow" if result.get("decision") == "allow" else "deny"
        reasons = result.get("reasons", [])
        waivers_applied = result.get("waivers_applied", [])

        if decision == "deny":
            # Use reasons from OPA result if available
            if not reasons and "reasons" not in result:
                reasons.append({
                    "code": "ACCESS_DENIED",
                    "message": "Access denied by policy",
                    "source": "policy"
                })

        response = {
            "decision": decision,
            "reasons": reasons,
            "waivers_applied": waivers_applied,
            "tenant_id": mapped_claims.get("tenant_id", "unknown"),
            "policy_version": result.get("policy_version", "v1.0.0"),
            "timestamp": result.get("timestamp", timestamp)
        }
        _set_audit_event(audit_sink, _build_audit_event(mapped_claims, request_data, response, headers, evaluation_time_ms, opa_result=result))
        return response
        
    except Exception as e:
        logger.debug("Authorization evaluation failed: %s", e)
        logger.error("Authorization evaluation failed.")
        response = {
            "decision": "deny",
            "reasons": [{
                "code": "INTERNAL_SERVER_ERROR",
                "message": "Internal server error during authorization",
                "source": "system"
            }],
            "waivers_applied": [],
            "tenant_id": "unknown",
            "policy_version": "v1.0.0",
            "timestamp": timestamp
        }
        _set_audit_event(audit_sink, _build_audit_event(mapped_claims, request_data, response, headers, evaluation_time_ms=0))
        return response

def health_check_service() -> Dict[str, Any]:
    """
    Check health of authorization service and dependencies.
    
    Returns:
        Health status dictionary
    """
    timestamp = int(time.time_ns())
    
    try:
        # Check OPA connectivity using direct HTTP request
        opa_status = "up"
        try:
            import requests
            config = get_config()
            opa_health_url = f"{config['opa']['url']}/health"
            response = requests.get(opa_health_url, timeout=5)
            if response.status_code != 200:
                opa_status = "down"
        except Exception as e:
            logger.debug("OPA health check failed: %s", e)
            logger.error("OPA health check failed.")
            opa_status = "down"
        
        # Check JWT mapper
        mapper_status = "up"
        try:
            mapper = load_jwt_mapper()
            if not mapper:
                mapper_status = "down"
        except Exception:
            mapper_status = "down"
        
        overall_status = "healthy" if opa_status == "up" and mapper_status == "up" else "degraded"
        
        return {
            "status": overall_status,
            "timestamp": timestamp,
            "dependencies": {
                "opa": opa_status,
                "jwt_mapper": mapper_status
            }
        }
        
    except Exception as e:
        logger.debug("Health check failed: %s", e)
        logger.error("Health check failed.")
        return {
            "status": "unhealthy",
            "message": "Health check failed",
            "timestamp": timestamp
        }


# ---------------------------------------------------------------------------
# Kafka audit publishing
# ---------------------------------------------------------------------------

def _publish_audit_event(audit_event: Dict[str, Any]) -> None:
    """
    Publish an audit event to Kafka (fire-and-forget).

    A Kafka failure is logged but never propagated — the caller's
    response must not be affected by audit publishing issues.
    """
    try:
        config = get_config()
        topic = config.get("kafka", {}).get("auditTopic", "secgov.audit.events")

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
    """Async helper — obtains the producer singleton and sends the message."""
    try:
        producer = await KafkaProducerAdapter.get_instance()
        await producer.send_message(
            topic=topic,
            value=audit_event,
            key=audit_event.get("tenant_id"),
            headers={"event_type": audit_event.get("event_type", "audit")},
        )
        logger.info("Audit event published: event_id=%s", audit_event.get("event_id"))
    except KafkaProducerError as exc:
        logger.debug("Kafka delivery failed for audit event: %s", exc)
        logger.error("Kafka delivery failed for audit event.")
    except Exception as exc:
        logger.debug("Unexpected error publishing audit event: %s", exc)
        logger.error("Unexpected error publishing audit event.")
