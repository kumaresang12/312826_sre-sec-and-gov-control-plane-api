from fastapi import FastAPI, Depends, HTTPException, Request, Header
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional
import jwt
import requests
import logging
import time

from app.config import get_config
from service import authorizationService
from middleware.securityHeaders import SecurityHeadersMiddleware

logger = logging.getLogger(__name__)

app = FastAPI(title="Authorization Decision API", version="1.0.0")

security = HTTPBearer()

def get_public_key():
    config = get_config()
    url = f"{config['keycloak']['url']}/realms/{config['keycloak']['realm']}"
    response = requests.get(url)
    public_key = response.json()["public_key"]
    return f"-----BEGIN PUBLIC KEY-----\n{public_key}\n-----END PUBLIC KEY-----"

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
KEYCLOAK_PUBLIC_KEY = get_public_key()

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
    try:
        token = credentials.credentials
        # Decode header to check algorithm
        unverified_header = jwt.get_unverified_header(token)
        logger.debug(f"Token algorithm: {unverified_header.get('alg')}")
        
        # Support common Keycloak algorithms
        payload = jwt.decode(
            token, 
            KEYCLOAK_PUBLIC_KEY, 
            algorithms=["RS256", "RS384", "RS512"], 
            options={"verify_aud": False}
        )
        logger.debug(f"Token verified for user: {payload.get('preferred_username')}")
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

@app.post("/v1/policies/decide", response_model=AuthorizationResponse)
def evaluate_authorization(
    auth_request: AuthorizationRequest, 
    request: Request,
    x_trace_id: Optional[str] = Header(None),
    x_run_id: Optional[str] = Header(None),
    token_payload: dict = Depends(verify_token)
):
    logger.info(f"POST /v1/policies/decide - URL: {request.url}")
    logger.debug(f"Headers: {dict(request.headers)}, Body: {auth_request.dict()}")
    
    # Validate that either api or graphql is present
    if not auth_request.data:
        timestamp = int(time.time_ns())
        raise HTTPException(
            status_code=400,
            detail={
                "error": "BAD_REQUEST",
                "message": "Missing required field: data",
                "timestamp": timestamp
            }
        )
    
    has_api = "api" in auth_request.data
    has_graphql = "graphql" in auth_request.data
    
    if not has_api and not has_graphql:
        timestamp = int(time.time_ns())
        raise HTTPException(
            status_code=400,
            detail={
                "error": "BAD_REQUEST",
                "message": "Missing required field: either data.api or data.graphql must be provided",
                "timestamp": timestamp
            }
        )
    
    # Validate API request if present
    if has_api:
        api_data = auth_request.data["api"]
        if "uri" not in api_data or "verb" not in api_data:
            timestamp = int(time.time_ns())
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "BAD_REQUEST",
                    "message": "Missing required fields: data.api.uri and data.api.verb",
                    "timestamp": timestamp
                }
            )
        
        if api_data["verb"] not in ["GET", "POST", "PUT", "DELETE", "PATCH"]:
            timestamp = int(time.time_ns())
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "BAD_REQUEST",
                    "message": "Invalid HTTP verb. Must be one of: GET, POST, PUT, DELETE, PATCH",
                    "timestamp": timestamp
                }
            )
    
    # Validate GraphQL request if present
    if has_graphql:
        graphql_data = auth_request.data["graphql"]
        if "type" not in graphql_data or "operation" not in graphql_data:
            timestamp = int(time.time_ns())
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "BAD_REQUEST",
                    "message": "Missing required fields: data.graphql.type and data.graphql.operation",
                    "timestamp": timestamp
                }
            )
        
        if graphql_data["type"] not in ["query", "mutation", "subscription"]:
            timestamp = int(time.time_ns())
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "BAD_REQUEST",
                    "message": "Invalid GraphQL type. Must be one of: query, mutation, subscription",
                    "timestamp": timestamp
                }
            )
    
    # Build headers dict for trace context
    headers = {
        "x-trace-id": x_trace_id,
        "x-run-id": x_run_id
    }
    
    result = authorizationService.evaluate_authorization_service(token_payload, auth_request.dict(), headers)
    
    if result["decision"] == "deny":
        raise HTTPException(status_code=403, detail=result)
    
    return result

@app.get("/v1/policies/health")
def health_check(request: Request):
    logger.info(f"GET /v1/policies/health - URL: {request.url}")
    logger.debug(f"Headers: {dict(request.headers)}")
    
    result = authorizationService.health_check_service()
    
    if result["status"] == "unhealthy":
        raise HTTPException(status_code=503, detail=result)
    
    return result