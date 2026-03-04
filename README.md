# Authorization Decision API

A JWT-based authorization API that evaluates access decisions using configurable claims mapping and OPA policies.

## Features

- **JWT Claims Mapping**: Configurable mapping of JWT claims to OPA request input
- **OPA Policy Evaluation**: Authorization decisions via Open Policy Agent
- **Health Monitoring**: Service health check with dependency status
- **Security Headers**: Optional response security headers middleware

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run the service
uvicorn app.main:app --reload --port 8003
```

## API Endpoints

### Authorization
- `POST /v1/policies/decide` - Evaluate authorization decision
- `GET /v1/policies/health` - Health check for authorization service

### Authorization Examples

**Evaluate Authorization Decision**
```bash
curl -X POST "http://localhost:8003/v1/policies/decide" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -H "x-trace-id: 550e8400-e29b-41d4-a716-446655440000" \
  -H "x-request-id: 7c9e6679-7425-40de-944b-e07fc1f90ae7" \
  -d '{
    "data": {
      "api": {
        "uri": "/api/v1/users/12345",
        "verb": "GET"
      }
    }
  }'
```

**Health Check**
```bash
curl "http://localhost:8003/v1/policies/health"
```

## Configuration

### JWT Mapper Settings
- `config/jwt-mapper.json`: Configurable JWT claims mapping
  - `claimMappings`: Maps JWT claims to OPA input fields
  - `requiredClaims`: List of required JWT claims for authorization

### OPA Settings
- `url`: OPA server URL for policy enforcement
- `authzPolicy`: Authorization policy path
- `policyVersion`: Policy version identifier

### Keycloak Settings
- `url`: Keycloak server URL
- `realm`: Keycloak realm name
