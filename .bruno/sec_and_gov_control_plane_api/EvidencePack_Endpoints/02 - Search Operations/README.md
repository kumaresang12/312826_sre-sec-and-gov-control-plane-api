# Evidence Packs Search Endpoint - Bruno API Test Collection

This collection contains comprehensive API tests for the Evidence Packs Search endpoint (`POST /v1/evidence-packs:search`).

## Overview

The Evidence Packs Search API allows authenticated users to search for compliance evidence packs with flexible filtering, sorting, and pagination options. All searches are tenant-isolated based on the JWT token.

## Endpoint

**POST** `/v1/evidence-packs:search`

**Authentication:** Bearer JWT Token (Keycloak)

**Port:** `http://localhost:8003` (local development)

## Test Cases

### Authentication & Setup

| Test ID | Name | Description |
|---------|------|-------------|
| TC-EP-101 | CreateAdminToken | Obtains JWT token from Keycloak for authenticated requests |

### Successful Requests (200 OK)

| Test ID | Name | Description |
|---------|------|-------------|
| TC-EP-102 | SearchAllPacks | Basic search without filters - returns all packs for tenant |
| TC-EP-103 | FilterByControlSet | Filter evidence packs by control set (e.g., SOC2, PCI-DSS) |
| TC-EP-104 | FilterByStatus | Filter by status array (generated, validated, etc.) |
| TC-EP-105 | FilterByTimeRange | Filter by time window range (start_time/end_time) |
| TC-EP-106 | MultipleFiltersCombined | Combine control_set, status, and time_range filters |
| TC-EP-107 | SortByCreatedAtDesc | Sort results by created_at in descending order |
| TC-EP-108 | Pagination | Test pagination with custom page size |
| TC-EP-109 | NoResultsMatch | Verify empty results when no packs match filters |

### Validation Errors (422 Unprocessable Entity)

| Test ID | Name | Description |
|---------|------|-------------|
| TC-EP-110 | InvalidPageSize | page_size > 100 returns validation error |
| TC-EP-111 | InvalidStatus | Invalid status value returns validation error |
| TC-EP-112 | InvalidTimeRange | end_time < start_time returns validation error |
| TC-EP-113 | EmptyStatusArray | Empty status array returns validation error |
| TC-EP-115 | InvalidSortField | Invalid sort field returns validation error |
| TC-EP-116 | ExtraUnknownFields | Extra fields in request return validation error |

### Authorization Errors (401 Unauthorized)

| Test ID | Name | Description |
|---------|------|-------------|
| TC-EP-114 | UnauthorizedNoToken | Request without JWT token returns 401 |

## Request Schema

### Filters

```json
{
  "filters": {
    "control_set": "SOC2",                    // Optional: SOC2, PCI-DSS, ISO27001, etc.
    "status": ["generated", "validated"],     // Optional: Array of status values
    "time_range": {                           // Optional: Time window filter
      "start_time": "2025-01-01T00:00:00Z",
      "end_time": "2025-12-31T23:59:59Z"
    }
  }
}
```

**Note:** `tenant_id` is optional in filters and always extracted from JWT token for security.

### Sort

```json
{
  "sort": {
    "field": "created_at",        // requested_at | completed_at | created_at
    "order": "desc"               // asc | desc
  }
}
```

### Pagination

```json
{
  "pagination": {
    "page": 1,                    // Page number (>= 1)
    "page_size": 25               // Items per page (1-100)
  }
}
```

## Response Schema

### Success Response (200 OK)

```json
{
  "evidence_packs": [
    {
      "pack_id": "uuid",
      "tenant_id": "tenant_a",
      "control_set": "SOC2",
      "time_window": {
        "start": "2025-01-01T00:00:00Z",
        "end": "2025-03-31T23:59:59Z"
      },
      "status": "generated",
      "validation_status": "complete",
      "summary": {
        "total_controls": 25,
        "controls_complete": 23,
        "controls_warning": 2,
        "controls_incomplete": 0
      },
      "requested_by": "user-uuid",
      "requested_at": "2025-04-01T10:00:00Z",
      "completed_at": "2025-04-01T10:15:30Z",
      "created_at": "2025-04-01T10:00:00Z"
    }
  ],
  "pagination": {
    "page": 1,
    "page_size": 25,
    "total_count": 3,
    "total_pages": 1
  }
}
```

## Status Values

- `generating` - Pack generation in progress
- `generated` - Pack successfully generated
- `validating` - Pack validation in progress
- `validated` - Pack validated successfully
- `incomplete` - Pack generation incomplete
- `failed` - Pack generation failed
- `exported` - Pack exported/delivered

## Validation Status Values

- `complete` - All validations passed
- `incomplete` - Some validations incomplete
- `failed` - Validation failed
- `null` - Not yet validated

## Running the Tests

### Prerequisites

1. **Keycloak** running on `http://localhost:8080`
2. **API Server** running on `http://localhost:8003`
3. **Test Data** inserted for the tenant (use `test_insert_data_tenant_a.py`)

### Execute Tests

1. Open Bruno API client
2. Select the `EvidencePacks_Search_Endpoint` folder
3. Choose environment: `tenant_riai-sec_env` (or tenant_a, tenant_b)
4. Run TC-EP-101 first to obtain JWT token
5. Run remaining tests (TC-EP-102 through TC-EP-116)

### Run All Tests

Use Bruno's "Run Folder" feature to execute all tests sequentially.

## Environment Variables

The following variables are configured in `tenant_riai-sec_env.bru`:

- `evidence_packs_search_url` - API endpoint URL
- `keycloak_url` - Keycloak server URL
- `tenant_realm_name` - Keycloak realm (e.g., riai-sec)
- `user_token` - JWT token (auto-generated by TC-EP-101)
- `generated_uuid` - Request/trace IDs (auto-generated)

## Security Features

### Tenant Isolation

- **JWT-based:** `tenant_id` extracted from JWT token realm
- **Enforced:** Request body `tenant_id` is ignored/overridden
- **Verified:** All returned packs belong to JWT tenant only

### Authentication

- **Required:** All requests must include valid JWT Bearer token
- **Validation:** Token signature, expiration, and issuer verified
- **401 Response:** Missing or invalid tokens return Unauthorized

## Test Data Setup

Use the provided test data scripts to populate evidence packs:

```bash
# Insert test data for tenant_a
.venv/bin/python test_insert_data_tenant_a.py
```

This creates sample evidence packs for testing:
- SOC2 packs (generated, incomplete)
- PCI-DSS pack (validated)
- Various time windows for time_range filtering

## Additional Testing Scripts

### Python Test Scripts

Located in the project root:

- `test_with_keycloak.py` - Basic JWT auth and endpoint testing
- `test_comprehensive.py` - Full feature validation (9 tests)
- `test_optional_tenant.py` - Tenant isolation verification

Run comprehensive tests:
```bash
.venv/bin/python test_comprehensive.py
```

## Coverage

The Bruno collection covers:

- ✅ All filter combinations (control_set, status, time_range)
- ✅ Sorting (all fields, both directions)
- ✅ Pagination (various page sizes)
- ✅ Validation errors (422)
- ✅ Authentication (401)
- ✅ Empty results
- ✅ Tenant isolation

**Total Tests:** 16 test cases

## Notes

- Tests are independent and can run in any order (after TC-EP-101)
- Each test generates unique trace/request IDs
- Response times are not validated (use for performance baseline)
- Tests assume local development environment

## Troubleshooting

**401 Unauthorized:**
- Run TC-EP-101 first to obtain token
- Check Keycloak is running on port 8080
- Verify realm exists in Keycloak

**422 Validation Error:**
- Check request body matches schema
- Verify enum values (status, sort fields)
- Ensure page_size ≤ 100

**Empty Results:**
- Verify test data exists for the tenant
- Run `test_insert_data_tenant_a.py` to insert sample data
- Check filter values match existing data

**Connection Refused:**
- Ensure API server is running on port 8003
- Check database is running on port 5433
- Verify all services are started
