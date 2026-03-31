from fastapi import FastAPI, Depends, HTTPException, Request, Header, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional
import jwt
import logging
import time

from config.config import get_config
from config.otel_config import init_otel, get_tracer, get_meter
from data.keycloakAdapter import fetch_realm_public_key
from service import authorizationService
from service.authorizationService import extract_realm_from_issuer, validate_issuer
from middleware.securityHeaders import SecurityHeadersMiddleware
from middleware.requestLogging import RequestLoggingMiddleware
from middleware.auditLogging import AuditLoggingMiddleware

logger = logging.getLogger(__name__)
tracer = get_tracer("controller")
meter = get_meter("controller")

# Business metrics
token_validation_counter = meter.create_counter(
    "token.validations.total",
    description="Count of JWT token validation attempts",
    unit="1",
)

app = FastAPI(title="Authorization Decision API", version="1.0.0")

security = HTTPBearer()

# Custom exception handler for HTTPException to follow API spec format
@app.exception_handler(HTTPException)
async def custom_http_exception_handler(request: Request, exc: HTTPException):
    """
    Custom exception handler that formats error responses according to API spec.
    - 400, 401, 500: Return {error, message, timestamp}
    - Other status codes: Keep default behavior
    """
    # For error responses that should follow the ErrorResponse schema
    if exc.status_code in [400, 401, 500]:
        # Map status codes to error types
        error_type_map = {
            400: "BAD_REQUEST",
            401: "UNAUTHORIZED",
            500: "INTERNAL_SERVER_ERROR"
        }
        
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": error_type_map.get(exc.status_code, "ERROR"),
                "message": str(exc.detail),
                "timestamp": int(time.time_ns())
            }
        )
    
    # For other status codes, use default behavior
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail}
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Map Pydantic 422 validation errors to 400 BAD_REQUEST per API spec."""
    message = "; ".join(
        ".".join(str(l) for l in e["loc"]) + ": " + e["msg"]
        for e in exc.errors()
    )
    return JSONResponse(
        status_code=400,
        content={
            "error": "BAD_REQUEST",
            "message": message,
            "timestamp": int(time.time_ns())
        }
    )

def setup_app():
    # Initialise OpenTelemetry *before* anything else so console logging
    # and trace-context injection are active from the start.
    init_otel()

    config = get_config()
    # NOTE: logging.basicConfig removed – console setup is now handled
    # inside init_otel() → _setup_console_logging() which respects LOG_LEVEL.

    # Guard against re-adding middleware (e.g. when setup_app is called
    # multiple times in tests).  Starlette ≥0.28 raises RuntimeError if
    # middleware is added after the ASGI app has started.
    try:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=config['cors']['origins'],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        app.add_middleware(RequestLoggingMiddleware)
        app.add_middleware(AuditLoggingMiddleware)

        if config.get('apiFeatures', {}).get('enableSecurityHeaders', False):
            headers = config['apiFeatures']['securityHeaders']['defaultHeaders']
            app.add_middleware(SecurityHeadersMiddleware, headers=headers)
            logger.info("Security headers middleware enabled")
    except RuntimeError:
        logger.debug("Middleware already registered (app already started)")

    # Auto-instrument FastAPI (creates spans for every inbound request)
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app)
    except ImportError:
        logger.debug("opentelemetry-instrumentation-fastapi not installed")

    return config

config = setup_app()

class AuthorizationRequest(BaseModel):
    data: dict

class AuthorizationResponse(BaseModel):
    decision: str
    reasons: List[dict]
    tenant_id: str
    policy_version: str
    timestamp: int

class ErrorResponse(BaseModel):
    error: str
    message: str
    timestamp: int

def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """
    Verify JWT token with dynamic realm resolution.
    
    This function:
    1. Decodes token header to get issuer (without verification)
    2. Validates issuer comes from configured Keycloak instance
    3. Extracts realm from issuer URL
    4. Fetches public key for that specific realm
    5. Verifies token with the correct public key
    
    Args:
        credentials: HTTP Bearer credentials containing the JWT token
        
    Returns:
        Decoded and verified JWT payload
        
    Raises:
        HTTPException: If token verification fails
    """
    with tracer.start_as_current_span("verify_token") as span:
        try:
            token = credentials.credentials
            
            # Step 1: Decode token WITHOUT verification to extract issuer
            unverified_payload = jwt.decode(
                token, 
                options={"verify_signature": False}
            )
            issuer = unverified_payload.get('iss')
            
            if not issuer:
                logger.error("Token missing 'iss' (issuer) claim")
                token_validation_counter.add(1, {"status": "failure", "reason": "missing_issuer"})
                raise HTTPException(status_code=401, detail="Token missing issuer claim")
            
            span.set_attribute("token.issuer", issuer)

            # Step 2: Validate issuer comes from our configured Keycloak instance
            if not validate_issuer(issuer):
                config = get_config()
                expected_url = config.get('keycloak', {}).get('url', 'configured Keycloak')
                logger.error(f"Token issuer '{issuer}' does not match configured Keycloak '{expected_url}'")
                token_validation_counter.add(1, {"status": "failure", "reason": "untrusted_issuer"})
                raise HTTPException(status_code=401, detail="Token issuer not from trusted Keycloak instance")
            
            # Step 3: Extract realm from issuer URL
            realm = extract_realm_from_issuer(issuer)
            
            if not realm or realm == "unknown":
                logger.error(f"Failed to extract realm from issuer: {issuer}")
                token_validation_counter.add(1, {"status": "failure", "reason": "invalid_issuer_format"})
                raise HTTPException(status_code=401, detail="Invalid issuer format")
            
            span.set_attribute("token.realm", realm)
            logger.debug(f"Token from realm: {realm} (issuer: {issuer})")
            
            # Step 4: Fetch public key for this specific realm
            try:
                public_key = fetch_realm_public_key(realm)
            except Exception as e:
                logger.error(f"Failed to fetch public key for realm '{realm}': {str(e)}")
                token_validation_counter.add(1, {"status": "failure", "reason": "key_fetch_failed"})
                raise HTTPException(status_code=401, detail="Failed to fetch realm public key")
            
            # Step 5: NOW verify the token with the correct public key
            unverified_header = jwt.get_unverified_header(token)
            logger.debug(f"Token algorithm: {unverified_header.get('alg')}")
            
            payload = jwt.decode(
                token, 
                public_key, 
                algorithms=["RS256", "RS384", "RS512"], 
                options={"verify_aud": False}
            )
            
            span.set_attribute("token.user", payload.get('preferred_username', 'unknown'))
            logger.debug(f"Token verified for user: {payload.get('preferred_username')} in realm: {realm}")
            token_validation_counter.add(1, {"status": "success"})
            return payload
        except jwt.InvalidAlgorithmError as e:
            logger.error(f"Algorithm not supported: {str(e)}")
            token_validation_counter.add(1, {"status": "failure", "reason": "invalid_algorithm"})
            raise HTTPException(status_code=401, detail="Token algorithm not supported")
        except jwt.ExpiredSignatureError:
            logger.error("Token has expired")
            token_validation_counter.add(1, {"status": "failure", "reason": "expired"})
            raise HTTPException(status_code=401, detail="Token has expired")
        except jwt.InvalidTokenError as e:
            logger.error(f"Invalid token: {str(e)}")
            token_validation_counter.add(1, {"status": "failure", "reason": "invalid_token"})
            raise HTTPException(status_code=401, detail="Invalid token")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Token verification failed: {str(e)}")
            token_validation_counter.add(1, {"status": "failure", "reason": "unknown"})
            raise HTTPException(status_code=401, detail="Token verification failed")

@app.post("/v1/policies/decide")
def evaluate_authorization(
    auth_request: AuthorizationRequest, 
    request: Request,
    response: Response,
    x_trace_id: str = Header(..., alias="x-trace-id"),
    x_request_id: str = Header(..., alias="x-request-id"),
    token_payload: dict = Depends(verify_token)
):
    logger.info(f"POST /v1/policies/decide - URL: {request.url}")
    logger.debug(f"Headers: {dict(request.headers)}, Body: {auth_request.dict()}")
    
    # Set response headers
    response.headers["x-trace-id"] = x_trace_id
    response.headers["x-request-id"] = x_request_id
    
    has_api = "api" in auth_request.data
    has_graphql = "graphql" in auth_request.data
    has_agent = "agent" in auth_request.data
    has_connector = "connector" in auth_request.data
    has_tool = "tool" in auth_request.data
    has_model = "model" in auth_request.data

    # At least one request context must be provided
    if not any([has_api, has_graphql, has_agent, has_connector, has_tool, has_model]):
        raise HTTPException(
            status_code=400,
            detail="Missing required field: at least one of data.api, data.graphql, data.agent, data.connector, data.tool, or data.model must be provided"
        )

    # Validate API request if present
    if has_api:
        api_data = auth_request.data["api"]
        if not isinstance(api_data, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid format: data.api must be an object"
            )
        if "uri" not in api_data or "verb" not in api_data:
            raise HTTPException(
                status_code=400,
                detail="Missing required fields: data.api.uri and data.api.verb"
            )
        uri = api_data.get("uri", "")
        if not isinstance(uri, str) or not uri.startswith("/"):
            raise HTTPException(
                status_code=400,
                detail="Invalid value: data.api.uri must be a string starting with '/'"
            )
        if api_data["verb"] not in ["GET", "POST", "PUT", "DELETE", "PATCH"]:
            raise HTTPException(
                status_code=400,
                detail="Invalid HTTP verb. Must be one of: GET, POST, PUT, DELETE, PATCH"
            )

    # Validate GraphQL request if present
    if has_graphql:
        graphql_data = auth_request.data["graphql"]
        if not isinstance(graphql_data, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid format: data.graphql must be an object"
            )
        if "type" not in graphql_data or "operation" not in graphql_data:
            raise HTTPException(
                status_code=400,
                detail="Missing required fields: data.graphql.type and data.graphql.operation"
            )
        if graphql_data["type"] not in ["query", "mutation", "subscription"]:
            raise HTTPException(
                status_code=400,
                detail="Invalid GraphQL type. Must be one of: query, mutation, subscription"
            )
        if not isinstance(graphql_data["operation"], str) or not graphql_data["operation"].strip():
            raise HTTPException(
                status_code=400,
                detail="Invalid value: data.graphql.operation must be a non-empty string"
            )

    # Validate agent context if present
    if has_agent:
        agent_data = auth_request.data["agent"]
        if not isinstance(agent_data, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid format: data.agent must be an object"
            )
        if "agent_id" not in agent_data or not isinstance(agent_data["agent_id"], str) or not agent_data["agent_id"].strip():
            raise HTTPException(
                status_code=400,
                detail="Missing required field: data.agent.agent_id is required when agent context is provided"
            )
        if "source_agent_id" in agent_data:
            if not isinstance(agent_data["source_agent_id"], str) or not agent_data["source_agent_id"].strip():
                raise HTTPException(
                    status_code=400,
                    detail="Invalid value: data.agent.source_agent_id must be a non-empty string"
                )
        if "tools" in agent_data:
            if not isinstance(agent_data["tools"], list):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid format: data.agent.tools must be an array"
                )
            if any(not isinstance(t, str) or not t.strip() for t in agent_data["tools"]):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid format: data.agent.tools items must be non-empty strings"
                )
        if "connectors" in agent_data:
            if not isinstance(agent_data["connectors"], list):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid format: data.agent.connectors must be an array"
                )
            if any(not isinstance(c, str) or not c.strip() for c in agent_data["connectors"]):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid format: data.agent.connectors items must be non-empty strings"
                )

    # Validate connector context if present
    if has_connector:
        connector_data = auth_request.data["connector"]
        if not isinstance(connector_data, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid format: data.connector must be an object"
            )
        if "connector_id" not in connector_data or not isinstance(connector_data["connector_id"], str) or not connector_data["connector_id"].strip():
            raise HTTPException(
                status_code=400,
                detail="Missing required field: data.connector.connector_id is required when connector context is provided"
            )
        if "action" in connector_data and connector_data["action"] not in ["read", "write", "execute"]:
            raise HTTPException(
                status_code=400,
                detail="Invalid action: data.connector.action must be one of: read, write, execute"
            )

    # Validate tool context if present
    if has_tool:
        tool_data = auth_request.data["tool"]
        if not isinstance(tool_data, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid format: data.tool must be an object"
            )
        if "tool_id" not in tool_data or not isinstance(tool_data["tool_id"], str) or not tool_data["tool_id"].strip():
            raise HTTPException(
                status_code=400,
                detail="Missing required field: data.tool.tool_id is required when tool context is provided"
            )
        if "action" in tool_data and tool_data["action"] not in ["read", "write", "execute"]:
            raise HTTPException(
                status_code=400,
                detail="Invalid action: data.tool.action must be one of: read, write, execute"
            )

    # Validate model context if present
    if has_model:
        model_data = auth_request.data["model"]
        if not isinstance(model_data, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid format: data.model must be an object"
            )
        if "model_id" not in model_data or not isinstance(model_data["model_id"], str) or not model_data["model_id"].strip():
            raise HTTPException(
                status_code=400,
                detail="Missing required field: data.model.model_id is required when model context is provided"
            )
        if "usage_type" in model_data and model_data["usage_type"] not in ["chat", "summarization", "embeddings", "image_generation"]:
            raise HTTPException(
                status_code=400,
                detail="Invalid usage_type: data.model.usage_type must be one of: chat, summarization, embeddings, image_generation"
            )

    # Validate classification_context if present
    if "classification_context" in auth_request.data:
        class_ctx = auth_request.data["classification_context"]
        if not isinstance(class_ctx, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid format: data.classification_context must be an object"
            )
        if "data_class" in class_ctx and class_ctx["data_class"] not in ["public", "confidential", "restricted"]:
            raise HTTPException(
                status_code=400,
                detail="Invalid data classification: data.classification_context.data_class must be one of: public, confidential, restricted"
            )

    # Validate resource if present
    if "resource" in auth_request.data:
        resource_data = auth_request.data["resource"]
        if not isinstance(resource_data, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid format: data.resource must be an object"
            )
        if "target_region" in resource_data:
            if not isinstance(resource_data["target_region"], str) or not resource_data["target_region"].strip():
                raise HTTPException(
                    status_code=400,
                    detail="Invalid value: data.resource.target_region must be a non-empty string"
                )
    
    # Build headers dict for trace context
    headers = {
        "x-trace-id": x_trace_id,
        "x-request-id": x_request_id
    }
    
    result = authorizationService.evaluate_authorization_service(token_payload, auth_request.dict(), headers, audit_sink=request.state)
    
    # Set response headers
    response.headers["x-trace-id"] = x_trace_id
    response.headers["x-request-id"] = x_request_id
    
    if result["decision"] == "deny":
        return JSONResponse(
            status_code=403,
            content={"result": result},
            headers={
                "x-trace-id": x_trace_id,
                "x-request-id": x_request_id
            }
        )
    
    return {"result": result}

@app.get("/v1/policies/health")
def health_check(request: Request):
    logger.info(f"GET /v1/policies/health - URL: {request.url}")
    logger.debug(f"Headers: {dict(request.headers)}")
    
    result = authorizationService.health_check_service()
    
    if result["status"] == "unhealthy":
        raise HTTPException(status_code=503, detail=result)
    
    return result


@app.on_event("shutdown")
async def _flush_otel_providers():
    """Force-flush all OTEL providers on uvicorn shutdown.

    BatchSpanProcessor and BatchLogRecordProcessor hold records in memory for
    up to their export-interval (default 5 s) before sending.  Without an
    explicit flush here, any records buffered in that window are silently
    dropped when the process exits — they never reach the Kafka exporters.

    This hook runs before Python's atexit handlers, giving the Kafka producer
    time to complete delivery before the process tears down.
    """
    from opentelemetry import trace, metrics
    from opentelemetry._logs import get_logger_provider

    _log = logging.getLogger(__name__)

    try:
        trace.get_tracer_provider().force_flush(timeout_millis=10_000)
        _log.debug("OTEL TracerProvider flushed on shutdown")
    except Exception as exc:
        _log.warning("OTEL TracerProvider flush failed: %s", exc)

    try:
        get_logger_provider().force_flush(timeout_millis=10_000)
        _log.debug("OTEL LoggerProvider flushed on shutdown")
    except Exception as exc:
        _log.warning("OTEL LoggerProvider flush failed: %s", exc)

    try:
        metrics.get_meter_provider().shutdown()
        _log.debug("OTEL MeterProvider shut down on shutdown")
    except Exception as exc:
        _log.warning("OTEL MeterProvider shutdown failed: %s", exc)