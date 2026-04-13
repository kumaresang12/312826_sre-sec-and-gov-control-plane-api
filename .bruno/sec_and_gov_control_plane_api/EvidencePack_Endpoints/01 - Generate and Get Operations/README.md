# 01 - Generate and Get Operations

Covers the Bruno collection for the `/v1/evidence-packs:generate` and `/v1/evidence-packs/{pack_id}` endpoints.

---

## Prerequisites

Before running any request in this folder, run **TC-API-101-CreateAdminToken** first. This obtains a bearer token and stores it in the `user_token` environment variable, which all subsequent requests use for authentication.

---

## POST `/v1/evidence-packs:generate`

Triggers asynchronous generation of an evidence pack for a given control set and time window.

### Request parameters

| Field | Type | Required | Description |
|---|---|---|---|
| `control_set` | string | Yes | The compliance framework to generate against (e.g. `SOC1`, `SOC2`) |
| `time_window.start` | string | Yes | ISO 8601 UTC start timestamp |
| `time_window.end` | string | Yes | ISO 8601 UTC end timestamp. Must be after `start` |
| `options.include_raw_events` | boolean | No | Whether to embed raw audit events per control |
| `options.max_events_per_control` | integer | No | Maximum raw events to include per control |

### Behaviour

This is an **asynchronous** endpoint. A successful call (`200`/`201`) does not mean the pack is ready — it means generation has been queued. The response body contains a `pack_id` which is used to poll status via the GET endpoint.

### Automatic `pack_id` capture

The test scripts for the happy-path generate cases automatically capture the returned `pack_id` into the environment:

```js
bru.setEnvVar("pack_id", body.pack_id);
```

This means subsequent GET requests in this folder will automatically use the most recently generated pack without any manual copy-paste.

> **TC-API-110** additionally stores the pack under `soc2_pack_id` for cross-folder reuse in validate/export scenarios.

### Test cases

| Test case | Scenario | Expected status |
|---|---|---|
| TC-API-110 | SOC2 pack with raw events and max events options | 200 / 201 |
| TC-API-111 | SOC1 pack with no options block | 200 / 201 |
| TC-API-113 | SOC1 pack with `include_raw_events: false` | 200 / 201 |
| TC-API-114 | Missing `control_set` field | 422 |
| TC-API-115 | Missing `time_window` field | 422 |
| TC-API-116 | Invalid time window (`start` is after `end`) | 400 / 422 |
| TC-API-117 | No bearer token (unauthorized) | 401 / 403 |
| TC-API-118 | Empty request body `{}` | 422 |

---

## GET `/v1/evidence-packs/{pack_id}`

Retrieves the current status and details of a previously generated evidence pack.

### Behaviour

Because generation is asynchronous, polling may be required:

- While generation is in progress the response will include `"status": "in_progress"` (or equivalent pending state).
- Once complete, `"status": "completed"` is returned along with the full evidence pack detail including control results and (if requested) items and validation details.

### Query parameters

| Parameter | Type | Description |
|---|---|---|
| `include_items` | boolean | Include individual evidence items per control in the response |
| `include_validation_details` | boolean | Include detailed validation results per control |

### How `pack_id` is resolved

The GET tests resolve `{{pack_id}}` from the **environment variable** set by the generate tests above. To use a specific pack, either:

1. Run one of the generate test cases first (TC-API-110 / TC-API-111 / TC-API-113), or
2. Manually set `pack_id` in your Bruno environment before running the GET request.

### Test cases

| Test case | Scenario | `pack_id` source | Expected status |
|---|---|---|---|
| TC-API-119 | Basic GET with default parameters | `{{pack_id}}` env var | 200 |
| TC-API-120 | GET with `include_items=true` | `{{pack_id}}` env var | 200 |
| TC-API-121 | GET with `include_validation_details=true` | `{{pack_id}}` env var | 200 |
| TC-API-122 | Pack not found | Hardcoded `00000000-0000-0000-0000-000000000404` | 404 |
| TC-API-123 | Invalid pack ID format (not a UUID) | Hardcoded `not-a-uuid` in URL | 400 |
| TC-API-124 | No bearer token (unauthorized) | `{{pack_id}}` env var | 401 / 403 |
