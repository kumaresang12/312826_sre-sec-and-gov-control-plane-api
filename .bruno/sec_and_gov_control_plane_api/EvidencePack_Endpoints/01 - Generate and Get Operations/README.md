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

This is an **asynchronous** endpoint. A successful call (`202 Accepted`) means generation has been queued — not that the pack is ready. The response body contains a `pack_id` (and a `poll_url`) which are used to poll status via the GET endpoint.

### Response body

The `202` response includes the full initial pack record, not just the ID:

| Field | Description |
|---|---|
| `pack_id` | UUID to poll on the GET endpoint |
| `tenant_id` | Tenant derived from JWT issuer |
| `control_set` | Control set requested |
| `time_window` | `{ start, end }` |
| `status` | Always `generating` at creation |
| `requested_by` | JWT `sub` claim |
| `requested_at` | ISO-8601 creation timestamp |
| `estimated_completion_seconds` | Estimated generation time (default 120s) |
| `poll_url` | Relative URL for the GET endpoint |

> **TC-API-102** additionally stores the pack under `soc2_pack_id` for cross-folder reuse in validate/export scenarios.

---

> ### ⚠️ `pack_id` flow — read this first
> Running any of the happy-path generate cases (**TC-API-102**, **TC-API-103**, **TC-API-104**) automatically sets the `pack_id` environment variable in their `tests` script:
> ```js
> bru.setEnvVar("pack_id", body.pack_id);
> ```
> All GET test cases below (`TC-API-110` through `TC-API-115`) consume `{{pack_id}}` from that environment variable.
> **You must run a generate test before running any GET test**, or manually set `pack_id` in your environment/Vars tab first.

### Test cases

| Test case | Scenario | Expected status |
|---|---|---|
| TC-API-102 | SOC2 pack with raw events and max events options | 202 |
| TC-API-103 | SOC1 pack with no options block | 202 |
| TC-API-104 | SOC1 pack with `include_raw_events: false` | 202 |
| TC-API-105 | Missing `control_set` field | 422 |
| TC-API-106 | Missing `time_window` field | 422 |
| TC-API-107 | Invalid time window (`start` is after `end`) | 400 / 422 |
| TC-API-108 | No bearer token (unauthorized) | 401 / 403 |
| TC-API-109 | Empty request body `{}` | 422 |

---

## GET `/v1/evidence-packs/{pack_id}`

Retrieves the current status and details of a previously generated evidence pack.

### Behaviour

Because generation is asynchronous, polling may be required:

- While generation is in progress the response includes a `progress` object:

```json
"progress": {
  "controls_processed": 6,
  "total_controls": 12,
  "percentage": 50
}
```

Once complete, `status` moves to a terminal value and the full pack detail is returned, including `summary`, `validation_status`, `artifact_ref`, and (conditionally) `evidence_items` and `validation_details`.

### Query parameters

| Parameter | Type | Description |
|---|---|---|
| `include_items` | boolean | Include `evidence_items` array per control in the response (default: **true**) |
| `include_validation_details` | boolean | Include detailed validation findings per control (default: false) |

### How `pack_id` is resolved

> **`{{pack_id}}` is automatically set by the generate tests.** The GET tests below will use whichever pack was last generated in this session. If you want to target a specific pack, see **TC-API-116** below.

To target a different pack without re-running generate:

1. Open **TC-API-116-GetEvidencePackCustomPackId** in Bruno
2. Go to the **Vars** tab
3. Replace the `pack_id` value (`<REPLACE_WITH_YOUR_PACK_ID>`) with your target UUID
4. Run the request — the `vars:pre-request` block overrides the environment variable for that request only, leaving `{{pack_id}}` in all other tests unchanged

### Test cases

| Test case | Scenario | `pack_id` source | Expected status |
|---|---|---|---|
| TC-API-110 | Basic GET with default parameters | `{{pack_id}}` env var | 200 |
| TC-API-111 | GET with `include_items=true` (explicit) | `{{pack_id}}` env var | 200 — asserts `evidence_items` present |
| TC-API-112 | GET with `include_validation_details=true` | `{{pack_id}}` env var | 200 |
| TC-API-113 | Pack not found | Hardcoded `00000000-0000-0000-0000-000000000404` | 404 |
| TC-API-114 | Invalid pack ID format (not a UUID) | Hardcoded `not-a-uuid` in URL | 400 |
| TC-API-115 | No bearer token (unauthorized) | `{{pack_id}}` env var | 401 / 403 |
| TC-API-116 | **Custom pack ID** — set your own UUID in the Vars tab | `vars:pre-request` (manual override) | 200 |
