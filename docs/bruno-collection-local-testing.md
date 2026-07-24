# Bruno Collection — Local Testing Guide

## Overview

The Bruno collection (`/.bruno/sec_and_gov_control_plane_api/`) is the primary tool for **provisioning multi-tenant Keycloak realms** and **running end-to-end API authorization tests** against the Control Plane API locally. It is self-contained and environment-driven — the same set of requests can be executed against any tenant by simply switching the active Bruno environment.

### What Problem It Solves

The API is a **multi-tenant authorization service**. Each tenant is represented as a Keycloak realm. For local testing, those realms do not exist by default — they must be built from scratch. The Bruno collection does this programmatically using Keycloak's Admin REST API. Once the realms are provisioned, the same collection's test cases verify that the Decision API (`POST /v1/policies/decide`) correctly evaluates OPA policies per-tenant.

---

## Prerequisites

Before using the collection, the following services must be running locally:

| Service | Default Port | Notes |
|---|---|---|
| **Keycloak** | `http://localhost:8080` | Local instance with default `admin` / `admin` credentials on the master realm |
| **OPA** | `http://localhost:8181` | Must have `tenant_a` and `tenant_b` policies loaded. `tenant_invalid` is intentionally **not** covered by OPA policy. |
| **Decision API** | `http://localhost:8003` | Run via `local_main.py` (see section below) |

### Starting the Decision API Locally

The `local_main.py` entry point pre-sets all environment variables for local development:

```bash
# From the project root
pip install -r requirements.txt

python local_main.py
# OR with auto-reload:
uvicorn local_main:app --reload --port 8003
```

On startup you will see:
```
============================================================
Starting Decision API in LOCAL DEVELOPMENT mode
============================================================
OPA URL: http://localhost:8181
Keycloak: http://localhost:8080
Log Level: DEBUG
============================================================

Make sure OPA port-forward is running:
  kubectl port-forward service/opa 8181:8181 -n opa
============================================================

Starting server on http://0.0.0.0:8003
============================================================
```

> If OPA is running as a Kubernetes deployment and not natively on your machine, use `kubectl port-forward service/opa 8181:8181 -n opa` in a separate terminal before starting the API.

---

## Collection Structure

```
.bruno/sec_and_gov_control_plane_api/
├── bruno.json                          # Collection manifest
├── environments/
│   ├── tenant_a_env.bru                # Environment: tenant_a
│   ├── tenant_b_env.bru                # Environment: tenant_b
│   └── tenant_invalid_env.bru          # Environment: tenant_invalid
├── 00-SetupKeycloak/
│   └── Tenant_X/                       # Reusable provisioning requests (50+ steps)
│       ├── CreateAdminToken.bru        # seq:1 — Get Keycloak master token
│       ├── CreateTenantRealm.bru       # seq:2 — Create realm
│       ├── CreateUser-AdminRole.bru    # seq:3 — Create admin user
│       ├── CreateUser-UserRole.bru
│       ├── CreateUser-ManagerRole.bru
│       ├── CreateUser-ViewerRole.bru
│       ├── CreateUser-InvalidRole.bru
│       ├── CreateClientMarketplaceWebCore.bru
│       ├── CreateClientMarketplaceBackendCore.bru
│       ├── CreateClientCanvasWebCore.bru
│       ├── CreateClientCanvasBackendCore.bru
│       ├── GetClient*.bru              # Capture auto-generated UUIDs/secrets
│       ├── CreateClientRole*.bru       # Create roles on clients
│       ├── CreateClientScope*.bru      # Create client scopes
│       ├── AddClientScopeMapper*.bru   # Wire scope mappers
│       ├── AddOptionalClientScope*.bru # Attach optional scopes to clients
│       └── AttachedClientRoleTo*.bru   # Assign roles to users
└── TenantA_Env/                        # Functional test cases
    ├── 01-MarketplaceAPIAccess/
    │   ├── CreateToken-Admin.bru       # seq:1
    │   ├── TC-API-001-*.bru            # seq:2
    │   ├── CreateToken-User.bru
    │   ├── TC-API-002-*.bru
    │   └── TC-API-003-*.bru
    ├── 02-CanvasAPIAccess/
    │   ├── CreateToken-Manager.bru
    │   ├── TC-API-004-*.bru
    │   ├── CreateToken-Viewer.bru
    │   ├── TC-API-005-*.bru
    │   └── TC-API-006-*.bru
    ├── 03-GraphQLOperations/
    │   ├── CreateToken-Admin.bru
    │   ├── TC-API-007-*.bru
    │   ├── CreateToken-User.bru
    │   ├── TC-API-008-*.bru
    │   └── TC-API-009-*.bru
    └── 04-InvalidRequest/
        ├── CreateToken-Admin.bru
        └── TC-API-010-*.bru
```

> The `TenantA_Env/` folder label is historical — the test cases themselves are environment-agnostic. By switching the active environment (e.g., to `tenant_b`), the same test folder exercises the same scenarios against `tenant_b`.

---

## Environments

The collection ships with three environments. Each environment drives the provisioning and test requests by overriding the same set of variables with tenant-specific values.

### `tenant_a` Environment

| Variable | Value | Notes |
|---|---|---|
| `tenant_realm_name` | `tenant_a` | Keycloak realm name |
| `tenant_region` | `us-west-2` | Region claim injected into JWT |
| `tenant_marketplace_web_core_client_name` | `marketplace-web-core` | Keycloak client ID for marketplace frontend |
| `tenant_marketplace_backend_core_client_name` | `marketplace-backend-core` | Keycloak client ID for marketplace backend |
| `tenant_canvas_web_core_client_name` | `canvas-web-core` | Keycloak client ID for canvas frontend |
| `tenant_canvas_backend_core_client_name` | `canvas-backend-core` | Keycloak client ID for canvas backend |
| `security_governance_api_url` | `http://localhost:8003/v1/policies/decide` | Target API endpoint |
| `keycloak_url` | `http://localhost:8080` | |
| `keycloak_adminuser` / `keycloak_adminpassword` | `admin` / `admin` | Keycloak master admin credentials |

**Secret variables** (not committed to source, set per session):
`tenant_password_admin`, `tenant_password_user`, `tenant_password_manager`, `tenant_password_viewer`, `tenant_password_invalid`, `tenant_marketplace_web_core_client_secret`, `tenant_marketplace_backend_core_client_secret`, `tenant_canvas_web_core_client_secret`, `tenant_canvas_backend_core_client_secret`

**Auto-generated variables** (populated by test scripts during provisioning):
`kc_admin_token`, `user_token`, `tenant_userid_admin`, `tenant_userid_user`, `tenant_userid_manager`, `tenant_userid_viewer`, `tenant_userid_invalid`, `tenant_marketplace_web_core_client_uuid`, `tenant_marketplace_backend_core_client_uuid`, `tenant_canvas_web_core_client_uuid`, `tenant_canvas_backend_core_client_uuid`, `tenant_admin_mwc_role_id`, `tenant_user_mwc_role_id`, `tenant_manager_cwc_role_id`, `tenant_viewer_cwc_role_id`, `tenant_invalid_mwc_role_id`, `tenant_manager_cbc_role_id`, `tenant_viewer_cbc_role_id`, scope UUIDs, `generated_uuid`

---

### `tenant_b` Environment

Identical structure to `tenant_a` with the following differences:

| Variable | `tenant_a` | `tenant_b` |
|---|---|---|
| `tenant_realm_name` | `tenant_a` | `tenant_b` |
| `tenant_region` | `us-west-2` | `eu-central-1` |
| `tenant_marketplace_web_core_client_name` | `marketplace-web-core` | `marketplace-web-app1` |
| `tenant_marketplace_backend_core_client_name` | `marketplace-backend-core` | `marketplace-backend-app1` |
| `tenant_canvas_web_core_client_name` | `canvas-web-core` | `canvas-web-app1` |
| `tenant_canvas_backend_core_client_name` | `canvas-backend-core` | `canvas-backend-app1` |

> `tenant_b` deliberately uses different client names (`-app1` suffix). This tests that the API's **dynamic role extraction** (which uses the `azp` JWT claim, not a hardcoded client name) works correctly regardless of tenant-specific client naming conventions. The OPA policy for `tenant_b` is expected to be configured and active.

---

### `tenant_invalid` Environment

| Variable | Value |
|---|---|
| `tenant_realm_name` | `tenant_invalid` |
| `tenant_region` | *(not set — no region variable)* |

`tenant_invalid` creates a fully provisioned Keycloak realm — users, clients, roles — exactly like `tenant_a`. However, **no OPA policy exists for this realm**. Its purpose is to prove that the system correctly denies authorization when a tenant's policy is absent. Tokens issued from this realm will authenticate successfully against Keycloak (the JWT is valid), but the Decision API will return a `deny` response because OPA has no matching policy for `tenant_invalid`.

---

## Step-by-Step: Provisioning a Realm Locally

The `00-SetupKeycloak/Tenant_X/` folder must be run **once per tenant**, in **sequence order** (`seq:1` through `seq:N`). Switch to the target environment first.

### Phase 1 — Authentication

**`CreateAdminToken` (seq:1)**
```
POST {{keycloak_url}}/realms/master/protocol/openid-connect/token
grant_type=password, client_id=admin-cli, username=admin, password=admin
```
The `access_token` from the response is automatically saved to `{{kc_admin_token}}` via the Bruno test script. All subsequent provisioning requests use this token as `Bearer` auth.

### Phase 2 — Realm Creation

**`CreateTenantRealm` (seq:2)**
```
POST {{keycloak_url}}/admin/realms
{ "realm": "{{tenant_realm_name}}", "enabled": true }
```
Creates the isolated Keycloak realm for this tenant. The realm name maps 1:1 with the `tenant_id` the API will extract from the JWT's `iss` claim.

### Phase 3 — User Provisioning

**`CreateUser-AdminRole` / `UserRole` / `ManagerRole` / `ViewerRole` / `InvalidRole`**

Each request creates a user in the new realm:
```
POST {{keycloak_url}}/admin/realms/{{tenant_realm_name}}/users
{
  "username": "{{tenant_username_admin}}",
  "credentials": [{ "type": "password", "value": "{{tenant_password_admin}}" }]
}
```
The `Location` header in the `201 Created` response contains the new user's UUID. The Bruno test script parses this and saves it to `{{tenant_userid_admin}}` (and equivalents) for use in later role-assignment requests.

User roster per tenant:

| Username | Env Variable | Purpose |
|---|---|---|
| `admin_role_user` | `tenant_username_admin` | Has `admin` role on the marketplace client |
| `user_role_user` | `tenant_username_user` | Has `user` role on the marketplace client |
| `manager_role_user` | `tenant_username_manager` | Has `manager` role on the canvas clients |
| `viewer_role_user` | `tenant_username_viewer` | Has `viewer` role on the canvas clients |
| `invalid_role_user` | `tenant_username_invalid` | Has `invalid` role — for testing deny scenarios |

### Phase 4 — Client Creation

Four OIDC clients are created per tenant:

| Client | Variable | Type |
|---|---|---|
| `{{tenant_marketplace_web_core_client_name}}` | `tenant_marketplace_web_core_client_name` | Frontend (standard + direct access grants) |
| `{{tenant_marketplace_backend_core_client_name}}` | `tenant_marketplace_backend_core_client_name` | Backend API audience |
| `{{tenant_canvas_web_core_client_name}}` | `tenant_canvas_web_core_client_name` | Frontend |
| `{{tenant_canvas_backend_core_client_name}}` | `tenant_canvas_backend_core_client_name` | Backend API audience |

All clients are created with `serviceAccountsEnabled: true`, `directAccessGrantsEnabled: true`, and `publicClient: false` (confidential clients with secrets). `fullScopeAllowed` is set to `false` — scope access is explicitly managed through client scopes.

After creation, the `GetClient*.bru` requests fetch each client's details to capture the auto-generated UUIDs (`tenant_*_client_uuid`) and secrets (`tenant_*_client_secret`) into environment variables.

### Phase 5 — Role Creation

Client-level roles are created for the Marketplace Web Core and Canvas clients:

| Client | Roles |
|---|---|
| Marketplace Web Core | `admin`, `user`, `invalid` |
| Canvas Web Core | `manager`, `viewer` |
| Canvas Backend Core | `manager`, `viewer` |

The `GetAdminRole-MarketplaceWebCoreDetails.bru` and equivalent requests capture the auto-generated role UUIDs (`tenant_admin_mwc_role_id`, etc.) needed for the role-assignment step.

### Phase 6 — Client Scopes, Scope Mappers, Optional Scopes

Client scopes are created for each client (`CreateClientScope*.bru`), scope mappers are attached (`AddClientScopeMapper*.bru`), and the scopes are assigned as optional scopes on the relevant clients (`AddOptionalClientScope*.bru`). This wires up the `aud-<client-name>` scope mechanism — a token minted for `marketplace-web-core` can include `marketplace-backend-core` as an audience by requesting the `aud-marketplace-backend-core` scope.

### Phase 7 — Role Assignment

```
POST {{keycloak_url}}/admin/realms/{{tenant_realm_name}}/users/{{tenant_userid_admin}}/role-mappings/clients/{{tenant_marketplace_web_core_client_uuid}}
[{ "id": "{{tenant_admin_mwc_role_id}}", "name": "admin" }]
```

Each user gets their role attached to the appropriate client:

| User | Client | Role |
|---|---|---|
| `admin_role_user` | Marketplace Web Core | `admin` |
| `user_role_user` | Marketplace Web Core | `user` |
| `invalid_role_user` | Marketplace Web Core | `invalid` |
| `manager_role_user` | Canvas Web Core + Canvas Backend Core | `manager` |
| `viewer_role_user` | Canvas Web Core + Canvas Backend Core | `viewer` |

---

## Step-by-Step: Running Test Cases

Test cases live in `TenantA_Env/` (the folder name is a label; the content is environment-driven). Each sub-folder follows the same pattern — **first obtain a token, then execute the authorization test**.

### Token Acquisition Pattern

Every test subfolder begins with a `CreateToken-*` request:

```
POST {{keycloak_url}}/realms/{{tenant_realm_name}}/protocol/openid-connect/token
grant_type=password
client_id={{tenant_marketplace_web_core_client_name}}
client_secret={{tenant_marketplace_web_core_client_secret}}
username={{tenant_username_admin}}
password={{tenant_password_admin}}
scope=aud-{{tenant_marketplace_backend_core_client_name}}
```

The `access_token` is saved to `{{user_token}}`. The `scope` field is key here — by requesting `aud-<backend-client>`, the JWT will carry the backend client in its `aud` claim, which OPA policies validate.

### How the API Uses the Token

When the Decision API receives a request:
1. It decodes the JWT header to extract the `iss` (issuer) claim without verification.
2. It validates the issuer starts with `{{KEYCLOAK_URL}}` (e.g., `http://localhost:8080`).
3. It extracts the realm name from the issuer URL: `http://localhost:8080/realms/tenant_a` → `tenant_a`.
4. It fetches Keycloak's public key for that realm and verifies the token signature.
5. It maps the JWT claims — particularly using `azp` (the client the token was issued for) to dynamically extract the correct `resource_access.<azp>.roles` array.
6. It builds the OPA input and calls OPA at `http://localhost:8181{{OPA_AUTHZ_POLICY}}`.
7. It returns the OPA decision.

---

## Test Cases Reference

### 01 — Marketplace API Access

| TC | Description | User | API | Verb | Expected Decision |
|---|---|---|---|---|---|
| TC-API-001 | Admin creates marketplace product | `admin_role_user` | `/api/v1/marketplace/products/create` | `POST` | `allow` |
| TC-API-002 | Regular user creates marketplace order | `user_role_user` | `/api/v1/marketplace/orders/create` | `POST` | `allow` |
| TC-API-003 | Regular user attempts delete | `user_role_user` | `/api/v1/marketplace/products/*` | `DELETE` | `deny` |

### 02 — Canvas API Access

| TC | Description | User | API | Verb | Expected Decision |
|---|---|---|---|---|---|
| TC-API-004 | Manager creates canvas design | `manager_role_user` | `/api/v1/canvas/designs/create` | `POST` | `allow` |
| TC-API-005 | Viewer attempts to create canvas design | `viewer_role_user` | `/api/v1/canvas/designs/create` | `POST` | `deny` |
| TC-API-006 | Viewer lists canvas designs | `viewer_role_user` | `/api/v1/canvas/designs` | `GET` | `allow` |

### 03 — GraphQL Operations

| TC | Description | User | GraphQL Type | Operation | Expected Decision |
|---|---|---|---|---|---|
| TC-API-007 | Admin creates marketplace product via GraphQL | `admin_role_user` | `mutation` | `createProduct` | `allow` |
| TC-API-008 | Regular user queries marketplace products via GraphQL | `user_role_user` | `query` | *(marketplace query)* | `allow` |
| TC-API-009 | Regular user attempts GraphQL delete | `user_role_user` | `mutation` | *(delete)* | `deny` |

### 04 — Invalid Requests

| TC | Description | User | Scenario | Expected HTTP | Expected Error |
|---|---|---|---|---|---|
| TC-API-010 | Missing `uri` in API body | `admin_role_user` | `data.api.verb` present but `data.api.uri` absent | `400` | `BAD_REQUEST` |

### 05 — Access Context

The `access_context` field provides fine-grained RBAC at the application level. It is **optional** — requests without it pass through this policy unchanged (backwards compatible). When included, `category` and `action` are always required. Role handling depends on the category: non-workspace categories require `role` (string), while the reserved `workspaces` category requires `roles` (non-empty array) and `id`.

**How it works:**
1. The calling service passes `access_context` in the request body alongside `api` / `graphql` / etc.
2. The Decision API validates the fields, builds a clean OPA payload containing only the fields relevant to the category, and forwards it.
3. OPA's `authz.v1.utility.access_context` policy looks up `data.data.v1.tenants[tenant_id].product_rules[product].access_context[category]` and checks whether `action` is in the role's `allowed_actions` list.
4. If the check fails, the full decision becomes `deny` with reason code `ACCESS_CONTEXT_ACTION_DENIED`.

| TC | Description | User | `access_context` | Expected Decision |
|---|---|---|---|---|
| TC-AC-001 | Owner views project metadata | `user_role_user` (canvas) | `category=project, action=project.metadata.view, role=owner` | `allow` |
| TC-AC-002 | Viewer attempts to edit project settings | `viewer_role_user` (canvas) | `category=project, action=project.settings.edit, role=viewer` | `deny` (`ACCESS_CONTEXT_ACTION_DENIED`) |
| TC-AC-003 | Viewer attempts to delete project content | `viewer_role_user` (canvas) | `category=project, action=project.content.delete, role=viewer` | `deny` (`ACCESS_CONTEXT_ACTION_DENIED`) |
| TC-AC-004 | Request without `access_context` (pass-through) | Any | *(omitted)* | `allow` (this policy does not deny) |

**Example request body for TC-AC-001 (non-workspace category):**
```json
{
  "data": {
    "api": {
      "uri": "/api/v1/canvas/projects/prj-1234",
      "verb": "GET"
    },
    "access_context": {
      "category": "project",
      "action": "project.metadata.view",
      "role": "owner"
    }
  }
}
```

**Example request body (workspace category):**
```json
{
  "data": {
    "api": {
      "uri": "/api/v1/canvas/projects/prj-1234",
      "verb": "DELETE"
    },
    "access_context": {
      "category": "workspace",
      "workspace_id": "workspace_finance",
      "action": "workspace.projects.delete",
      "roles": ["admin"]
    }
  }
}
```

**Validation rules (enforced at the API layer before OPA is called):**
- `access_context` must be an object if present
- `category` and `action` are always required and must be non-empty strings (max 100 characters)
- **Non-workspace categories**: `role` (string, max 100 characters) is required; any `workspace_id` present is silently dropped before the payload is forwarded to OPA
- **`workspace` category**: `workspace_id` (string, max 100 characters) and `roles` (non-empty array of non-empty strings, each max 100 characters) are required; any `role` string present is silently dropped before the payload is forwarded to OPA
- Missing or oversized fields return `400 BAD_REQUEST`

**OPA data location for canvas product rules:**
```
opa/data/v1/tenants/tenant_a/product_rules/canvas.json
  └── canvas.access_context.project.roles.owner.allowed_actions
  └── canvas.access_context.project.roles.editor.allowed_actions
  └── canvas.access_context.project.roles.viewer.allowed_actions
  └── canvas.access_context.workspace.roles.admin.allowed_actions
  └── canvas.access_context.workspace.roles.member.allowed_actions
```

---

## Executing the Full Local Test Cycle

### 1. Set Secret Variables

Before running, set the secret variables in Bruno for the target environment. These are not stored in source control. In the Bruno UI, open the environment editor and populate:

```
tenant_password_admin     = <choose a password>
tenant_password_user      = <choose a password>
tenant_password_manager   = <choose a password>
tenant_password_viewer    = <choose a password>
tenant_password_invalid   = <choose a password>
tenant_marketplace_web_core_client_secret      = (will be populated by GetClient* requests)
tenant_marketplace_backend_core_client_secret  = (will be populated by GetClient* requests)
tenant_canvas_web_core_client_secret           = (will be populated by GetClient* requests)
tenant_canvas_backend_core_client_secret       = (will be populated by GetClient* requests)
```

> Client secrets are set to `<AUTO_GENERATED>` in the env template. The `GetClient*.bru` requests automatically capture and store the Keycloak-generated secrets during provisioning.

### 2. Select the Target Environment

In Bruno's environment selector, choose `tenant_a`, `tenant_b`, or `tenant_invalid`.

### 3. Run the Setup Folder (First Time Only)

Open `00-SetupKeycloak/Tenant_X/` and run all requests **in sequence order** (Bruno respects `seq` metadata for ordering). Each request depends on variables written by the previous one — do not skip or reorder.

The full provisioning sequence:

```
seq 1  : CreateAdminToken               → saves kc_admin_token
seq 2  : CreateTenantRealm              → creates realm
seq 3  : CreateUser-AdminRole           → saves tenant_userid_admin
seq 4  : CreateUser-UserRole            → saves tenant_userid_user
seq 5  : CreateUser-ManagerRole         → saves tenant_userid_manager
seq 6  : CreateUser-ViewerRole          → saves tenant_userid_viewer
seq 7  : CreateUser-InvalidRole         → saves tenant_userid_invalid
seq 8  : CreateClientMarketplaceWebCore
seq 9  : CreateClientMarketplaceBackendCore
seq 10 : CreateClientCanvasWebCore
seq 11 : CreateClientCanvasBackendCore
seq 12 : GetClientMarketplaceWebCoreDetails      → saves MWC UUID + secret
seq 13 : GetClientMarketplaceBackendCoreDetails  → saves MBC UUID + secret
seq 14 : GetClientCanvasWebCoreDetails           → saves CWC UUID + secret
seq 15 : GetClientCanvasBackendCoreDetails       → saves CBC UUID + secret
seq 16 : CreateClientRoleMarketplaceWebCoreAdmin
seq 17 : CreateClientRoleMarketplaceWebCoreUser
seq 18 : CreateClientRoleMarketplaceWebCoreInvalid
seq 19 : CreateClientRoleCanvasWebCoreManager
seq 20 : CreateClientRoleCanvasWebCoreViewer
seq 21 : CreateClientRoleCanvasBackendCoreManager
seq 22 : CreateClientRoleCanvasBackendCoreViewer
seq 23 : GetAdminRole-MarketplaceWebCoreDetails  → saves mwc admin role id
seq 24 : GetUserRole-MarketplaceWebCoreDetails   → saves mwc user role id
seq 25 : GetInvalidRole-MarketplaceWebCoreDetails → saves mwc invalid role id
seq 26 : GetManagerRole-CanvasWebCoreDetails     → saves cwc manager role id
seq 27 : GetViewerRole-CanvasWebCoreDetails      → saves cwc viewer role id
seq 28 : GetManagerRole-CanvasBackendCoreDetails → saves cbc manager role id
seq 29 : GetViewerRole-CanvasBackendCoreDetails  → saves cbc viewer role id
seq 30 : AttachedClientRoleToAdminMWC
seq 31 : AttachedClientRoleToUserMWC
seq 32 : AttachedClientRoleToInvalidMWC
seq 33 : AttachedClientRoleToManagerCWC
seq 34 : AttachedClientRoleToViewerCWC
seq 35 : AttachedClientRoleToManagerCBC
seq 36 : AttachedClientRoleToViewerCBC
seq 37 : CreateClientScopeMarketplaceWebCore
seq 38 : CreateClientScopeMarketplaceBackendCore
seq 39 : CreateClientScopeCanvasWebCore
seq 40 : CreateClientScopeCanvasBackendCore
seq 41 : AddClientScopeMapperMWC
seq 42 : AddClientScopeMapperMBC
seq 43 : AddClientScopeMapperCWC
seq 44 : AddClientScopeMapperCBC
       : AddOptionalClientScope-MWC-1
       : AddOptionalClientScope-MWC-2
       : AddOptionalClientScope-MBC
       : AddOptionalClientScope-CWC-1
       : AddOptionalClientScope-CWC-2
       : AddOptionalClientScope-CBC-1
       : AddOptionalClientScope-CBC-2
```

### 4. Run Test Cases

After provisioning, open `TenantA_Env/` and run any test subfolder. Each subfolder is self-contained — the `CreateToken-*` request at the top of every folder acquires a fresh token before the TC request uses it.

All TC requests include a `script:pre-request` block that auto-generates a new UUID trace/run ID on each run:
```javascript
bru.setEnvVar("generated_uuid", uuidv4());
```

TC requests with `tests {}` blocks assert the expected decision:
```javascript
// Allow scenarios
expect(result.decision).to.equal("allow");

// Deny scenarios  
expect(result.decision).to.equal("deny");

// Bad request scenarios
expect(result.error).to.equal("BAD_REQUEST");
```

---

## Multi-Tenant Testing Matrix

By repeating the setup and test steps across all three environments, you cover the following scenarios:

| Environment | OPA Policy Exists | Realm Exists in KC | Expected Behavior |
|---|---|---|---|
| `tenant_a` | Yes | Yes (after setup) | Full allow/deny per role and endpoint |
| `tenant_b` | Yes | Yes (after setup) | Same policy coverage, different client names / region |
| `tenant_invalid` | **No** | Yes (after setup) | All requests denied — policy isolation validated |

This matrix is the core of the multi-tenant supportability proof: tenant isolation means `tenant_a` policies never bleed into `tenant_b`, and an absent policy (`tenant_invalid`) never becomes a backdoor permit.

---

## Architecture Relationship

```
Bruno Environment (tenant_a / tenant_b / tenant_invalid)
         │
         ▼
00-SetupKeycloak/Tenant_X/
  [Keycloak Admin API calls]
         │  creates
         ▼
  Keycloak Realm (tenant_a | tenant_b | tenant_invalid)
  └── Clients (marketplace-web-core, canvas-web-core, ...)
  └── Users (admin_role_user, user_role_user, ...)
  └── Roles (admin, user, manager, viewer, invalid)
         │
         │  issues JWT
         ▼
TenantA_Env/CreateToken-* requests
  [Keycloak token endpoint]
         │  saves user_token
         ▼
TenantA_Env/TC-API-XXX requests
  [POST http://localhost:8003/v1/policies/decide]
         │  Bearer: {{user_token}}
         ▼
  Decision API (local_main.py)
  ├── Validates JWT issuer → extracts realm (= tenant_id)
  ├── Fetches Keycloak public key for realm
  ├── Verifies JWT signature
  ├── Maps claims (azp → resource_access.<azp>.roles)
  └── Calls OPA (http://localhost:8181)
             │
             ▼
        OPA Policy
        authz/v1/decision/decision
        (tenant_a / tenant_b policies loaded)
        (tenant_invalid: no policy → deny)
             │
             ▼
      allow / deny response
```

---

## Common Issues and Troubleshooting

### `kc_admin_token` is empty / 401 on admin calls
- Confirm Keycloak is running at `http://localhost:8080`.
- Confirm the master admin credentials are `admin` / `admin`.
- Re-run `CreateAdminToken` first — the token expires.

### `CreateTenantRealm` returns 409 Conflict
- The realm already exists from a previous run. You can either delete it in the Keycloak Admin UI at `http://localhost:8080/admin` and re-run, or skip Phase 2 and continue from Phase 3.

### `tenant_*_client_uuid` or `tenant_*_role_id` is `<AUTO_GENERATED>`
- The `GetClient*.bru` or `GetRole*.bru` requests were not run after the create steps. Run them in order — they parse the response and save the UUIDs.

### Token endpoint returns empty `access_token`
- The client secret (`tenant_*_client_secret`) is still `<AUTO_GENERATED>`. The `GetClient*Details.bru` requests populate it. Confirm those ran successfully before attempting token creation.

### Decision API returns `401 Token issuer not from trusted Keycloak instance`
- The `KEYCLOAK_URL` env var must match the base of the JWT `iss` claim exactly. `local_main.py` sets this to `http://localhost:8080`. If your Keycloak is on a different port or address, update `KEYCLOAK_URL` before starting the API.

### Decision API returns `deny` with `INTERNAL_SERVER_ERROR` from OPA
- OPA is not reachable at `http://localhost:8181`. Either start OPA locally or run `kubectl port-forward service/opa 8181:8181 -n opa`.

### `tenant_invalid` tests return `allow`
- This means an OPA policy matching `tenant_invalid` was loaded. Verify the OPA bundle does not include a `tenant_invalid` policy.

---

## Notes on Secret Variables

Bruno's `vars:secret` block marks variables as sensitive — they are not written to `.bru` files on disk. You must set them manually in Bruno's environment editor each session, or use Bruno's `.env` file support to persist them locally (add `.env` to `.gitignore`).

The variables that start as `<AUTO_GENERATED>` in the environment file are **not secrets** — they are placeholders updated at runtime by Bruno's `bru.setEnvVar()` test scripts. They do not need to be pre-populated.
