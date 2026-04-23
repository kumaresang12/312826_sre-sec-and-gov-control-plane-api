from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException, Request, Header, Response, Path, Body
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from typing import Annotated, List, Optional, TypeVar
import jwt
import logging
import time
import uuid
from datetime import datetime, timezone

from service.databaseService import DatabaseService, DatabaseServiceError
from service.controlsService import ControlNotFoundError

from app.config import get_config
from data.keycloakAdapter import fetch_realm_public_key
import httpx
from service import authorizationService, controlsService, evidencePacksService
from service.authorizationService import extract_realm_from_issuer, validate_issuer, map_jwt_claims
from middleware.securityHeaders import SecurityHeadersMiddleware
from schemas.controls import ControlDefinition, ControlListResponse, GetControlParams, ListControlsParams
from schemas.evidence_packs import SearchEvidencePacksRequest, SearchEvidencePacksResponse, EvidencePackIdentifier, EvidencePackValidationResponse, ValidateEvidencePackRequest
from service.evidencePackExportService import (
    EvidencePackExportRequest,
    EvidencePackExportService,
    EvidencePackExportError,
)
from schemas.evidence_packs import GenerateEvidencePackOptions, GenerateEvidencePackRequest, GetEvidencePackParams
from service.evidencePackGenerationService import (
    EvidencePackGenerationError,
    evidencePackGenerationService,
)
from service.policyManagerService import PolicyManagerService
from service.evidencePackRetrievalService import (
    EvidencePackNotFoundError,
    EvidencePackRetrievalError,
    evidencePackRetrievalService,
)
from service.evidencePackValidateService import (
    EvidencePackValidateService,
    EvidencePackValidationConflictError,
    EvidencePackValidationExecutionError,
    EvidencePackValidationNotFoundError,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage the database connection pool for the lifetime of the application.

    The DatabaseService connects at startup. If connection fails, controls 
    endpoints will be unavailable (app.state.db remains None).
    """
    db = None
    try:
        db = DatabaseService()
        await db.connect()
        app.state.db = db
    except Exception as e:
        logger.warning("Failed to connect to DatabaseService: %s. Controls endpoints will be unavailable.", e)
        app.state.db = None
    
    try:
        yield
    finally:
        if db is not None:
            await db.disconnect()


app = FastAPI(title="Authorization Decision API", version="1.0.0", lifespan=lifespan)

security = HTTPBearer()

# Custom exception handler for HTTPException to follow API spec format
@app.exception_handler(HTTPException)
async def custom_http_exception_handler(request: Request, exc: HTTPException):
    """
    Custom exception handler that formats error responses according to API spec.
    - 400, 401, 403, 404, 422, 500: Return {error, message, timestamp}
    - 503: Keep default format {status, message, timestamp} per API spec
    - Other status codes: Keep default behavior
    - Always includes x-trace-id and x-request-id headers if present in request
    """
    # Extract trace headers from request (if present)
    headers = {}
    x_trace_id = request.headers.get("x-trace-id")
    x_request_id = request.headers.get("x-request-id")
    
    if x_trace_id:
        headers["x-trace-id"] = x_trace_id
    if x_request_id:
        headers["x-request-id"] = x_request_id
    
    # For error responses that should follow the ErrorResponse schema
    if exc.status_code in [400, 401, 403, 404, 422, 500]:
        # Map status codes to error types
        error_type_map = {
            400: "BAD_REQUEST",
            401: "UNAUTHORIZED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            422: "VALIDATION_ERROR",
            500: "INTERNAL_SERVER_ERROR"
        }
        
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": error_type_map.get(exc.status_code, "ERROR"),
                "message": str(exc.detail),
                "timestamp": int(time.time_ns())
            },
            headers=headers
        )
    
    # For other status codes, use default behavior but still include trace headers
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=headers
    )

# Custom exception handler for RequestValidationError (422 validation errors)
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """
    Custom exception handler for Pydantic validation errors.
    Returns a formatted error response with trace headers.
    """
    # Extract trace headers from request (if present)
    headers = {}
    x_trace_id = request.headers.get("x-trace-id")
    x_request_id = request.headers.get("x-request-id")
    
    if x_trace_id:
        headers["x-trace-id"] = x_trace_id
    if x_request_id:
        headers["x-request-id"] = x_request_id
    
    # Format validation errors into a readable message
    errors = exc.errors()
    if len(errors) == 1:
        # Single error - use just the message
        error = errors[0]
        message = error.get("msg", "Validation error")
    else:
        # Multiple errors - combine them
        error_messages = [e.get("msg", "Validation error") for e in errors]
        message = "; ".join(error_messages)
    
    return JSONResponse(
        status_code=422,
        content={
            "error": "VALIDATION_ERROR",
            "message": message,
            "timestamp": int(time.time_ns())
        },
        headers=headers
    )

# Custom exception handler for ControlNotFoundError and EvidencePackNotFoundError
@app.exception_handler(ControlNotFoundError)
@app.exception_handler(EvidencePackNotFoundError)
async def not_found_exception_handler(request: Request, exc: ControlNotFoundError | EvidencePackNotFoundError):
    """
    Custom exception handler for ControlNotFoundError and EvidencePackNotFoundError.
    Returns a 404 with appropriate error code and trace headers.
    """
    # Extract trace headers from request (if present)
    headers = {}
    x_trace_id = request.headers.get("x-trace-id")
    x_request_id = request.headers.get("x-request-id")
    
    if x_trace_id:
        headers["x-trace-id"] = x_trace_id
    if x_request_id:
        headers["x-request-id"] = x_request_id
    
    return JSONResponse(
        status_code=404,
        content={
            "error": exc.error_code,
            "message": exc.message,
            "timestamp": int(time.time_ns()),
        },
        headers=headers,
    )

def setup_app():
    config = get_config()
    logging.basicConfig(level=config.get('logLevel', 'INFO'))
    
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config['cors']['origins'],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    
    if config.get('apiFeatures', {}).get('enableSecurityHeaders', False):
        headers = config['apiFeatures']['securityHeaders']['defaultHeaders']
        app.add_middleware(SecurityHeadersMiddleware, headers=headers)
        logger.info("Security headers middleware enabled")
    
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
            raise HTTPException(status_code=401, detail="Token missing issuer claim")
        
        # Step 2: Validate issuer comes from our configured Keycloak instance
        if not validate_issuer(issuer):
            config = get_config()
            expected_url = config.get('keycloak', {}).get('url', 'configured Keycloak')
            logger.error(f"Token issuer '{issuer}' does not match configured Keycloak '{expected_url}'")
            raise HTTPException(status_code=401, detail="Token issuer not from trusted Keycloak instance")
        
        # Step 3: Extract realm from issuer URL
        realm = extract_realm_from_issuer(issuer)
        
        if not realm or realm == "unknown":
            logger.error(f"Failed to extract realm from issuer: {issuer}")
            raise HTTPException(status_code=401, detail="Invalid issuer format")
        
        logger.debug(f"Token from realm: {realm} (issuer: {issuer})")
        
        # Step 4: Fetch public key for this specific realm
        try:
            public_key = fetch_realm_public_key(realm)
        except Exception as e:
            logger.error(f"Failed to fetch public key for realm '{realm}': {str(e)}")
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
        
        logger.debug(f"Token verified for user: {payload.get('preferred_username')} in realm: {realm}")
        return payload
    except jwt.InvalidAlgorithmError as e:
        logger.error(f"Algorithm not supported: {str(e)}")
        raise HTTPException(status_code=401, detail="Token algorithm not supported")
    except jwt.ExpiredSignatureError:
        logger.error("Token has expired")
        raise HTTPException(status_code=401, detail="Token has expired")
    except jwt.InvalidTokenError as e:
        logger.error(f"Invalid token: {str(e)}")
        raise HTTPException(status_code=401, detail="Invalid token")
    except Exception as e:
        logger.error(f"Token verification failed: {str(e)}")
        raise HTTPException(status_code=401, detail="Token verification failed")


async def authorize_request(request: Request, uri: str, verb: str, trace_headers: dict) -> None:
    """
    Authorize an incoming request by calling the Decision API endpoint
    ``POST /v1/policies/decide`` over HTTP.  Raises HTTP 403 when the
    decision is "deny".

    Args:
        request:  The incoming FastAPI Request (used to forward the
                  Authorization header).
        uri:  The OPA policy URI to evaluate (e.g. "/controls", "/evidence-packs/{id}").
        verb: The HTTP method (GET, POST, PUT, …).
        trace_headers: Dict with "x-trace-id" and "x-request-id".
    """
    config = get_config()
    decision_api_url = config.get("decision_api_url", "http://localhost:8003")
    url = f"{decision_api_url}/v1/policies/decide"

    auth_header = request.headers.get("authorization", "")
    headers = {
        "Authorization": auth_header,
        "x-trace-id": trace_headers.get("x-trace-id", ""),
        "x-request-id": trace_headers.get("x-request-id", ""),
        "Content-Type": "application/json",
    }
    payload = {"data": {"api": {"uri": uri, "verb": verb}}}

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, json=payload, headers=headers, timeout=10)
    except httpx.TimeoutException as exc:
        logger.error("Decision API request timed out: %s", exc)
        raise HTTPException(status_code=503, detail="Authorization service unavailable")
    except httpx.RequestError as exc:
        logger.error("Decision API request failed: %s", exc)
        raise HTTPException(status_code=503, detail="Authorization service unavailable")

    # Handle unexpected HTTP errors (5xx, 4xx other than 403)
    if resp.status_code != 403 and resp.is_error:
        logger.error(
            "Decision API returned HTTP %s: %s",
            resp.status_code,
            resp.text,
        )
        raise HTTPException(
            status_code=503,
            detail=f"Authorization service error ({resp.status_code})",
        )

    try:
        body = resp.json()
    except ValueError as exc:
        logger.error("Decision API returned invalid JSON: %s", exc)
        raise HTTPException(status_code=503, detail="Invalid response from authorization service")

    result = body.get("result", {})
    if resp.status_code == 403 or result.get("decision") != "allow":
        reasons = result.get("reasons", [])
        logger.warning(
            "Authorization denied for %s %s — reasons: %s",
            verb, uri, reasons,
        )
        raise HTTPException(status_code=403, detail="Access denied by authorization policy")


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
    
    # Validate that either api or graphql is present
    if not auth_request.data:
        raise HTTPException(
            status_code=400,
            detail="Missing required field: data"
        )
    
    has_api = "api" in auth_request.data
    has_graphql = "graphql" in auth_request.data
    
    if not has_api and not has_graphql:
        raise HTTPException(
            status_code=400,
            detail="Missing required field: either data.api or data.graphql must be provided"
        )
    
    # Validate API request if present
    if has_api:
        api_data = auth_request.data["api"]
        if "uri" not in api_data or "verb" not in api_data:
            raise HTTPException(
                status_code=400,
                detail="Missing required fields: data.api.uri and data.api.verb"
            )
        
        if api_data["verb"] not in ["GET", "POST", "PUT", "DELETE", "PATCH"]:
            raise HTTPException(
                status_code=400,
                detail="Invalid HTTP verb. Must be one of: GET, POST, PUT, DELETE, PATCH"
            )
    
    # Validate GraphQL request if present
    if has_graphql:
        graphql_data = auth_request.data["graphql"]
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
    
    # Build headers dict for trace context
    headers = {
        "x-trace-id": x_trace_id,
        "x-request-id": x_request_id
    }
    
    result = authorizationService.evaluate_authorization_service(token_payload, auth_request.dict(), headers)
    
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


# ---------------------------------------------------------------------------
# Database adapter dependency (required by controls endpoints)
# ---------------------------------------------------------------------------


def get_adapter(request: Request):
    """FastAPI dependency that returns a connected DatabaseService.

    The service is stored on ``app.state.db`` by the lifespan handler.
    """
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(status_code=503, detail="Controls database is not configured")
    return db


async def verify_pack_tenant_access(
    pack_id: str = Path(...),
    token_payload: dict = Depends(verify_token),
    adapter=Depends(get_adapter),
) -> None:
    """
    FastAPI dependency that enforces tenant isolation on pack_id-scoped endpoints.

    Fetches the evidence pack row by pack_id alone, compares its tenant_id
    against the caller's tenant derived from the JWT issuer realm, and raises
    HTTP 403 if they differ.  Raises HTTP 404 if the pack does not exist.

    Security note: comparison is strict equality — no prefix or fuzzy matching.
    """
    user_tenant_id = extract_realm_from_issuer(token_payload.get("iss", ""))
    if not user_tenant_id or user_tenant_id == "unknown":
        raise HTTPException(status_code=401, detail="Cannot determine tenant from token issuer.")

    config = get_config()
    table = config["postgres"]["tables"]["evidence_packs"]
    try:
        uuid.UUID(pack_id)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid pack_id '{pack_id}': must be a valid UUID")
    try:
        rows = await adapter.find(
            table=table,
            filters=[{"field": "pack_id", "value": uuid.UUID(pack_id)}],
        )
    except (ValueError, DatabaseServiceError) as exc:
        logger.error("verify_pack_tenant_access: DB error for pack_id=%s: %s", pack_id, exc)
        raise HTTPException(status_code=500, detail="An unexpected server error occurred.")
    if not rows:
        raise EvidencePackNotFoundError(pack_id)

    pack_tenant_id = rows[0].get("tenant_id")
    if pack_tenant_id != user_tenant_id:
        logger.warning(
            "Tenant mismatch for pack_id=%s: token_tenant=%s pack_tenant=%s",
            pack_id, user_tenant_id, pack_tenant_id,
        )
        raise HTTPException(status_code=403, detail="Access denied - tenant mismatch")


# ---------------------------------------------------------------------------
# Controls catalog endpoints
# ---------------------------------------------------------------------------

TParams = TypeVar("TParams", bound=BaseModel)


def _parse_query_params(model: type[TParams], query_params) -> TParams:
    try:
        return model(**query_params)
    except ValidationError as e:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid query parameters: {e.errors()}"
        )

def _query_params_dependency(model: type[TParams]):
    def _dependency(request: Request) -> TParams:
        return _parse_query_params(model, request.query_params)
    return Depends(_dependency)

@app.get("/v1/controls", response_model=ControlListResponse)
async def list_controls_endpoint(
    params: Annotated[ListControlsParams, _query_params_dependency(ListControlsParams)],
    request: Request,
    response: Response,
    x_trace_id: str = Header(..., alias="x-trace-id"),
    x_request_id: str = Header(..., alias="x-request-id"),
    _token: dict = Depends(verify_token),
    adapter=Depends(get_adapter)
):
    """Return a paginated list of compliance controls.

    Supports optional filtering by ``control_set``, ``owner``, ``frequency``,
    and ``enabled`` (active/inactive). Requires a valid Keycloak Bearer token.
    """
    logger.debug(f"GET /v1/controls - Params: {params}, x-trace-id: {x_trace_id}, x-request-id: {x_request_id}")
    response.headers["x-trace-id"] = x_trace_id
    response.headers["x-request-id"] = x_request_id
    await authorize_request(request, "/controls", "GET", {"x-trace-id": x_trace_id, "x-request-id": x_request_id})
    try:
        result = await controlsService.list_control_service(adapter, params)
        logger.debug(f"Controls list result: count={len(result.controls)} page={result.pagination.page} total={result.pagination.total_count}")
        return result
    except DatabaseServiceError as exc:
        logger.error(f"DatabaseServiceError in list_controls_endpoint: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/v1/controls/{control_id}", response_model=ControlDefinition)
async def get_control_endpoint(
    _params: Annotated[GetControlParams, _query_params_dependency(GetControlParams)],
    request: Request,
    response: Response,
    x_trace_id: str = Header(..., alias="x-trace-id"),
    x_request_id: str = Header(..., alias="x-request-id"),
    control_id: str = Path(..., max_length=50, pattern=r"^[\w-]+$"),
    _token: dict = Depends(verify_token),
    adapter=Depends(get_adapter)
):
    """Fetch a single control by its ID.

    Returns 404 with error code ``CONTROL_NOT_FOUND`` when the ID does not
    exist. Requires a valid Keycloak Bearer token.
    """
    logger.debug(f"GET /v1/controls/{{control_id}} - control_id: {control_id}, x-trace-id: {x_trace_id}, x-request-id: {x_request_id}")
    response.headers["x-trace-id"] = x_trace_id
    response.headers["x-request-id"] = x_request_id
    await authorize_request(request, f"/controls/{control_id}", "GET", {"x-trace-id": x_trace_id, "x-request-id": x_request_id})
    try:
        result = await controlsService.get_control_service(adapter, control_id)
        logger.debug(f"Control fetched: control_id={control_id}")
        return result
    except ControlNotFoundError:
        # Let the custom exception handler handle it
        raise
    except DatabaseServiceError as exc:
        logger.error(f"DatabaseServiceError in get_control_endpoint: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------------------------------------------------------------------
# Evidence Packs Search endpoint
# ---------------------------------------------------------------------------


@app.post("/v1/evidence-packs:search", response_model=SearchEvidencePacksResponse)
async def search_evidence_packs_endpoint(
    request_body: SearchEvidencePacksRequest,
    request: Request,
    response: Response,
    x_trace_id: str = Header(..., alias="x-trace-id"),
    x_request_id: str = Header(..., alias="x-request-id"),
    token_payload: dict = Depends(verify_token),
    adapter=Depends(get_adapter)
):
    """Search evidence packs with filters, sorting, and pagination.
    
    Supports filtering by control_set, status (array), and time_range.
    Results are tenant-isolated based on the JWT token.
    Requires a valid Keycloak Bearer token.
    """
    logger.debug(
        f"POST /v1/evidence-packs:search - x-trace-id: {x_trace_id}, x-request-id: {x_request_id}"
    )
    
    # Set response headers
    response.headers["x-trace-id"] = x_trace_id
    response.headers["x-request-id"] = x_request_id
    await authorize_request(request, "/evidence-packs:search", "POST", {"x-trace-id": x_trace_id, "x-request-id": x_request_id})
    
    # Use tenant_id from filters if provided, otherwise extract from JWT token
    tenant_id = request_body.filters.tenant_id
    
    if not tenant_id:
        # Extract from JWT token if not provided in filters
        mapped_claims = map_jwt_claims(token_payload)
        tenant_id = mapped_claims.get("tenant_id")
        
        if not tenant_id:
            logger.error("Failed to extract tenant_id from JWT token")
            raise HTTPException(status_code=401, detail="Invalid token: missing tenant_id")
        
        logger.debug(f"Extracted tenant_id from token: {tenant_id}")
        # Set tenant_id in filters to enforce tenant isolation
        request_body.filters.tenant_id = tenant_id
    
    try:
        result = await evidencePacksService.search_evidence_packs_service(
            adapter, tenant_id, request_body
        )
        logger.debug(
            f"Evidence packs search result: count={len(result.evidence_packs)} "
            f"page={result.pagination.page} total={result.pagination.total_count}"
        )
        return result
    except DatabaseServiceError as exc:
        logger.error(f"DatabaseServiceError in search_evidence_packs_endpoint: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
        
        
# ---------------------------------------------------------------------------
# Evidence Pack endpoints
# ---------------------------------------------------------------------------

@app.get("/v1/evidence-packs/{pack_id}:export")
async def export_evidence_pack(
    pack_id: str,
    request: Request,
    response: Response,
    x_trace_id: str = Header(..., alias="x-trace-id"),
    x_request_id: str = Header(..., alias="x-request-id"),
    token_payload: dict = Depends(verify_token),
    adapter=Depends(get_adapter),
    _: None = Depends(verify_pack_tenant_access),
):
    """Export a fully assembled evidence pack by pack_id."""
    logger.info(f"GET /v1/evidence-packs/{pack_id}:export - URL: {request.url}")
    logger.debug(f"Headers: {dict(request.headers)}")

    # Set response headers
    response.headers["x-trace-id"] = x_trace_id
    response.headers["x-request-id"] = x_request_id
    await authorize_request(request, f"/evidence-packs/{pack_id}:export", "GET", {"x-trace-id": x_trace_id, "x-request-id": x_request_id})

    # Validate pack_id as UUID via Pydantic.
    try:
        EvidencePackExportRequest(pack_id=pack_id)
    except ValidationError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid pack_id '{pack_id}': must be a valid UUID"
        )

    # Use the app-wide adapter provided by the lifespan handler (via get_adapter).
    db = adapter
    try:
        service = EvidencePackExportService(db)
        result = await service.export(
            pack_id,
            token_payload=token_payload,
            trace_id=x_trace_id,
            request_id=x_request_id,
        )
    except EvidencePackExportError as exc:
        logger.error("EvidencePackExportError for pack %s: %s", pack_id, exc)
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred during evidence processing"
        )
    except EvidencePackNotFoundError:
        raise
    except Exception as exc:
        logger.error("Unexpected error exporting pack %s: %s", pack_id, exc)
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred during evidence processing"
        )

    # Return 400 for S3 PACK_NOT_FOUND errors, 200 for success.
    if "error" in result:
        if result["error"]["code"] == "PACK_NOT_FOUND":
            raise HTTPException(
                status_code=400,
                detail=f"Evidence pack '{pack_id}' not found"
            )
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred during evidence processing"
        )

    return result


@app.post("/v1/evidence-packs:generate", status_code=202)
async def generate_evidence_pack(
    request_body: GenerateEvidencePackRequest,
    request: Request,
    response: Response,
    x_trace_id: str = Header(..., alias="x-trace-id"),
    x_request_id: str = Header(..., alias="x-request-id"),
    token_payload: dict = Depends(verify_token),
    adapter=Depends(get_adapter),
):
    """Initiate evidence pack generation for a given control set and time window.
    Persists the pack with status 'generating', returns immediately with
    status 'in_progress', and runs evidence collection + validation in the
    background.  Poll GET /v1/evidence-packs/{pack_id} for the final status.
    """
    logger.info("POST /v1/evidence-packs:generate - URL: %s", request.url)
    logger.debug("Headers: %s, Body: %s", dict(request.headers), request_body.model_dump())

    response.headers["x-trace-id"] = x_trace_id
    response.headers["x-request-id"] = x_request_id
    await authorize_request(request, "/evidence-packs:generate", "POST", {"x-trace-id": x_trace_id, "x-request-id": x_request_id})

    # Derive tenant_id from JWT issuer: extract the realm from the 'iss' claim.
    # e.g. http://localhost:8080/realms/tenant_a -> tenant_a
    jwt_tenant_id = extract_realm_from_issuer(token_payload.get("iss", ""))
    if not jwt_tenant_id or jwt_tenant_id == "unknown":
        logger.error("Cannot determine tenant_id from token issuer for trace_id=%s", x_trace_id)
        raise HTTPException(status_code=401, detail="Cannot determine tenant from token issuer.")

    generated_by = token_payload.get("sub", "")
    pack_id = str(uuid.uuid4())
    requested_at = datetime.now(timezone.utc)

    s3_cfg = get_config().get("aws", {}).get("s3", {})
    from data.storage.s3 import S3StorageAdapter
    storage = S3StorageAdapter(s3_cfg)
    
    policy_manager = PolicyManagerService()

    time_start = request_body.time_window.start.astimezone(timezone.utc)
    time_end = request_body.time_window.end.astimezone(timezone.utc)

    db = adapter
    try:
        options = request_body.options
        result = await evidencePackGenerationService(
            pack_id=pack_id,
            tenant_id=jwt_tenant_id,
            control_set=request_body.control_set,
            time_start=time_start,
            time_end=time_end,
            generated_by=generated_by,
            requested_at=requested_at,
            db=db,
            storage=storage,
            policy_manager=policy_manager,
            max_events_per_control=options.max_events_per_control if options else GenerateEvidencePackOptions.model_fields["max_events_per_control"].default,
            include_raw_events=True,  # hardcoded until selective raw-event inclusion is implemented
        )
    except EvidencePackGenerationError as exc:
        logger.error("EvidencePackGenerationError for pack %s: %s", pack_id, exc)
        raise HTTPException(status_code=500, detail=str(exc))
    except Exception as exc:
        logger.error("Unexpected error generating pack %s: %s", pack_id, exc)
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred during evidence pack generation."
        )

    return result


@app.post(
    "/v1/evidence-packs/{pack_id}:validate",
    response_model=EvidencePackValidationResponse,
)
async def validate_evidence_pack(
    pack_id: str,
    request: Request,
    response: Response,
    validation_request: ValidateEvidencePackRequest | None = Body(default=None),
    x_trace_id: str = Header(..., alias="x-trace-id"),
    x_request_id: str = Header(..., alias="x-request-id"),
    _token: dict = Depends(verify_token),
    adapter=Depends(get_adapter),
    _: None = Depends(verify_pack_tenant_access),
):
    """Re-run validation for an existing evidence pack using the persisted artifact."""
    logger.info(f"POST /v1/evidence-packs/{pack_id}:validate - URL: {request.url}")
    logger.debug(f"Headers: {dict(request.headers)}")
    trace_headers = {"x-trace-id": x_trace_id, "x-request-id": x_request_id}
    response.headers.update(trace_headers)
    await authorize_request(request, f"/evidence-packs/{pack_id}:validate", "POST", trace_headers)

    try:
        EvidencePackIdentifier(pack_id=pack_id)
    except ValidationError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid pack_id '{pack_id}': must be a valid UUID",
        )

    service = EvidencePackValidateService(adapter)
    try:
        return await service.validate(pack_id, validation_request)
    except EvidencePackValidationNotFoundError as exc:
        return JSONResponse(
            status_code=404,
            content=ErrorResponse(
                error="PACK_NOT_FOUND",
                message=str(exc),
                timestamp=int(time.time_ns()),
            ).model_dump(),
            headers=trace_headers,
        )
    except EvidencePackValidationConflictError as exc:
        return JSONResponse(
            status_code=409,
            content=ErrorResponse(
                error="INVALID_VALIDATION_STATE",
                message=str(exc),
                timestamp=int(time.time_ns()),
            ).model_dump(),
            headers=trace_headers,
        )
    except (EvidencePackValidationExecutionError, DatabaseServiceError) as exc:
        logger.error("Failed to validate evidence pack %s: %s", pack_id, exc)
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred during evidence validation",
        )
    except Exception as exc:
        logger.error("Unhandled error validating evidence pack %s: %s", pack_id, exc)
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred during evidence validation",
        )


@app.get("/v1/evidence-packs/{pack_id}")
async def get_evidence_pack(
    params: Annotated[GetEvidencePackParams, _query_params_dependency(GetEvidencePackParams)],
    request: Request,
    response: Response,
    pack_id: str = Path(...),
    x_trace_id: str = Header(..., alias="x-trace-id"),
    x_request_id: Optional[str] = Header(None, alias="x-request-id"),
    token_payload: dict = Depends(verify_token),
    adapter=Depends(get_adapter),
    _: None = Depends(verify_pack_tenant_access),
):
    """Retrieve an evidence pack by ID.

    Returns an in-progress summary while the pack is generating/validating,
    or the full completed response once done. Use include_items=false to omit
    evidence_items, and include_validation_details=true to include validation
    findings.
    """
    logger.info("GET /v1/evidence-packs/%s - trace_id=%s", pack_id, x_trace_id)
    response.headers["x-trace-id"] = x_trace_id
    if x_request_id:
        response.headers["x-request-id"] = x_request_id
    await authorize_request(request, f"/evidence-packs/{pack_id}", "GET", {"x-trace-id": x_trace_id, "x-request-id": x_request_id or ""})

    try:
        uuid.UUID(pack_id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid pack_id '{pack_id}': must be a valid UUID"
        )

    db = adapter
    try:
        result = await evidencePackRetrievalService(
            pack_id=pack_id,
            include_items=params.include_items,
            include_validation_details=params.include_validation_details,
            db=db,
            trace_id=x_trace_id,
            request_id=x_request_id,
        )
    except EvidencePackNotFoundError:
        logger.warning("Evidence pack not found: pack_id=%s trace_id=%s", pack_id, x_trace_id)
        raise HTTPException(
            status_code=404,
            detail=f"Evidence pack '{pack_id}' not found"
        )
    except EvidencePackRetrievalError as exc:
        logger.error("EvidencePackRetrievalError: pack_id=%s error=%s", pack_id, exc)
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred while retrieving the evidence pack."
        )
    except Exception as exc:
        logger.error("Unexpected error retrieving pack %s: %s", pack_id, exc)
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred while retrieving the evidence pack."
        )

    return result
