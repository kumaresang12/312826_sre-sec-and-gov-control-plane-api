
"""
Unit tests for POST /v1/evidence-packs:generate endpoint and its underlying
evidencePackGenerationService function.

Test organisation:
  TestGenerateEndpointSuccess        — happy-path HTTP-level tests
  TestGenerateEndpointRequestValidation — schema / header validation
  TestGenerateEndpointAuthAndTenant  — authentication & tenant-isolation
  TestGenerateEndpointServiceErrors  — service-layer error mappings
  TestEvidencePackGenerationServiceEntry — direct service function tests
  TestEvidencePackGenerationInternals   — helper / internal function tests
  TestRunGenerationBackgroundTask    — background task failure-handling
  TestCreateEvidencePackRow          — DB-insert helper tests
  TestBuildAuditEventFilters         — filter-builder unit tests
  TestNormalizeCsvFilename           — filename-normaliser unit tests
  TestEventsToCsv                    — CSV serialisation unit tests
"""
import asyncio
import json
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app, get_adapter, verify_token
from service.evidencePackGenerationService import (
    EvidencePackGenerationError,
    _AUDIT_EVENT_COLUMNS,
    _ESTIMATED_COMPLETION_SECONDS,
    _build_audit_event_filters,
    _enrich_events_with_waiver_data,
    _events_to_csv,
    _flatten_waivers_applied,
    _fnmatch_to_sql_like,
    _generate_pack_content,
    _is_valid_uuid,
    _normalize_csv_filename,
    _run_generation,
    evidencePackGenerationService,
)
from service.policyManagerService import PolicyManagerServiceError

# ---------------------------------------------------------------------------
# Shared constants
# ---------------------------------------------------------------------------

PACK_ID = "550e8400-e29b-41d4-a716-446655440000"
TENANT_ID = "tenant-abc"
USER_SUB = "user-uuid-001"

MOCK_TOKEN_PAYLOAD = {
    "sub": USER_SUB,
    "preferred_username": "test.user",
    "iss": f"https://keycloak.example.com/realms/{TENANT_ID}",
}

TRACE_HEADERS = {
    "x-trace-id": "trace-gen-001",
    "x-request-id": "req-gen-001",
}

_TIME_START = datetime(2025, 1, 1, tzinfo=timezone.utc)
_TIME_END = datetime(2025, 3, 31, 23, 59, 59, tzinfo=timezone.utc)

_VALID_BODY = {
    "control_set": "SOC2",
    "time_window": {
        "start": "2025-01-01T00:00:00Z",
        "end": "2025-03-31T23:59:59Z",
    },
}

_SERVICE_RESULT = {
    "pack_id": PACK_ID,
    "tenant_id": TENANT_ID,
    "control_set": "SOC2",
    "time_window": {
        "start": _TIME_START.isoformat(),
        "end": _TIME_END.isoformat(),
    },
    "status": "in_progress",
    "requested_by": USER_SUB,
    "requested_at": "2025-04-01T10:00:00+00:00",
    "estimated_completion_seconds": _ESTIMATED_COMPLETION_SECONDS,
    "poll_url": f"/v1/evidence-packs/{PACK_ID}",
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_storage():
    """Return a mock S3StorageAdapter that satisfies the interface check."""
    s = MagicMock()
    s.zipUploadStreaming = MagicMock(return_value=f"s3://bucket/evidence-pack-{PACK_ID}.zip")
    s.listFilesInZip = MagicMock(return_value=[])
    s.bucket_name = "bucket"
    return s


@pytest.fixture()
def mock_adapter():
    """Async mock database adapter."""
    adapter = MagicMock()
    adapter.find = AsyncMock(return_value=[])
    adapter.insert = AsyncMock(return_value=None)
    adapter.update = AsyncMock(return_value=None)
    return adapter


@pytest.fixture()
def mock_storage():
    return _make_storage()


@pytest.fixture()
def authed_client(mock_adapter):
    """TestClient with auth and DB adapter overridden; trace headers pre-set."""
    app.dependency_overrides[verify_token] = lambda: MOCK_TOKEN_PAYLOAD

    async def _get_adapter():
        return mock_adapter

    app.dependency_overrides[get_adapter] = _get_adapter

    with patch("app.main.DatabaseService", return_value=AsyncMock()), \
         patch("app.main.authorize_request", new_callable=AsyncMock):
        with TestClient(app) as client:
            client.headers.update(TRACE_HEADERS)
            yield client

    app.dependency_overrides.pop(verify_token, None)
    app.dependency_overrides.pop(get_adapter, None)


@pytest.fixture()
def unauthed_client():
    """TestClient with no auth override — enforces real token validation."""
    with patch("app.main.DatabaseService", return_value=AsyncMock()):
        with TestClient(app, raise_server_exceptions=False) as client:
            client.headers.update(TRACE_HEADERS)
            yield client


# ===========================================================================
# Happy-path endpoint tests
# ===========================================================================


class TestGenerateEndpointSuccess:
    """Verify the correct 202 Accepted response for well-formed requests."""

    def test_returns_202_status(self, authed_client):
        """A fully valid request returns HTTP 202."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        assert response.status_code == 202

    def test_response_status_field_is_in_progress(self, authed_client):
        """The response body must carry status='in_progress'."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            data = authed_client.post(
                "/v1/evidence-packs:generate", json=_VALID_BODY
            ).json()

        assert data["status"] == "in_progress"

    def test_response_includes_pack_id(self, authed_client):
        """Response must contain a pack_id."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            data = authed_client.post(
                "/v1/evidence-packs:generate", json=_VALID_BODY
            ).json()

        assert "pack_id" in data
        assert data["pack_id"] == PACK_ID

    def test_response_includes_poll_url(self, authed_client):
        """Response must include a poll_url pointing at the GET endpoint."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            data = authed_client.post(
                "/v1/evidence-packs:generate", json=_VALID_BODY
            ).json()

        assert "poll_url" in data
        assert data["poll_url"].startswith("/v1/evidence-packs/")

    def test_response_includes_estimated_completion_seconds(self, authed_client):
        """Response must include estimated_completion_seconds as an integer."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            data = authed_client.post(
                "/v1/evidence-packs:generate", json=_VALID_BODY
            ).json()

        assert isinstance(data.get("estimated_completion_seconds"), int)
        assert data["estimated_completion_seconds"] == _ESTIMATED_COMPLETION_SECONDS

    def test_response_includes_all_required_fields(self, authed_client):
        """All required top-level fields are present in the 202 response."""
        required = {
            "pack_id", "tenant_id", "control_set", "time_window",
            "status", "requested_by", "requested_at",
            "estimated_completion_seconds", "poll_url",
        }
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            data = authed_client.post(
                "/v1/evidence-packs:generate", json=_VALID_BODY
            ).json()

        assert required.issubset(data.keys())

    def test_trace_id_echoed_in_response_header(self, authed_client):
        """x-trace-id is forwarded to the response headers."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        assert response.headers.get("x-trace-id") == TRACE_HEADERS["x-trace-id"]

    def test_request_id_echoed_in_response_header(self, authed_client):
        """x-request-id is forwarded to the response headers."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        assert response.headers.get("x-request-id") == TRACE_HEADERS["x-request-id"]

    def test_service_called_with_correct_control_set(self, authed_client):
        """The service is invoked with the control_set from the request body."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ) as mock_svc:
            authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        call_kwargs = mock_svc.call_args.kwargs
        assert call_kwargs["control_set"] == "SOC2"

    def test_service_called_with_correct_time_window(self, authed_client):
        """The service is invoked with the UTC-normalised time window."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ) as mock_svc:
            authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        kw = mock_svc.call_args.kwargs
        assert kw["time_start"] == _TIME_START
        assert kw["time_end"] == _TIME_END

    def test_default_control_set_is_baseline(self, authed_client):
        """When control_set is omitted the schema default 'baseline' is used."""
        body = {
            "time_window": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-03-31T23:59:59Z",
            },
        }
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value={**_SERVICE_RESULT, "control_set": "baseline"},
        ) as mock_svc:
            authed_client.post("/v1/evidence-packs:generate", json=body)

        assert mock_svc.call_args.kwargs["control_set"] == "baseline"

    def test_options_max_events_forwarded_to_service(self, authed_client):
        """options.max_events_per_control is forwarded to the service."""
        body = {**_VALID_BODY, "options": {"max_events_per_control": 250}}
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ) as mock_svc:
            authed_client.post("/v1/evidence-packs:generate", json=body)

        assert mock_svc.call_args.kwargs["max_events_per_control"] == 250

    def test_no_options_passes_default_max_events(self, authed_client):
        """When options is omitted, max_events_per_control defaults to 1000."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ) as mock_svc:
            authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        assert mock_svc.call_args.kwargs["max_events_per_control"] == 1000

    def test_empty_options_passes_default_max_events(self, authed_client):
        """When options is provided but max_events_per_control is omitted, default 1000 is used."""
        body = {**_VALID_BODY, "options": {}}
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ) as mock_svc:
            authed_client.post("/v1/evidence-packs:generate", json=body)

        assert mock_svc.call_args.kwargs["max_events_per_control"] == 1000


# ===========================================================================
# Request-validation tests
# ===========================================================================


class TestGenerateEndpointRequestValidation:
    """Ensure Pydantic schema and header constraints are enforced."""

    def test_returns_400_when_body_is_absent(self, authed_client):
        """No body → 400 Unprocessable Entity."""
        response = authed_client.post("/v1/evidence-packs:generate")
        assert response.status_code == 400

    def test_returns_202_when_body_has_no_tenant_id(self, authed_client):
        """A body without tenant_id is accepted — tenant comes from the JWT."""
        body = {
            "control_set": "SOC2",
            "time_window": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-03-31T23:59:59Z",
            },
        }
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=body)
        assert response.status_code == 202

    def test_returns_400_when_time_window_missing(self, authed_client):
        """time_window is required."""
        body = {"control_set": "SOC2"}
        assert authed_client.post("/v1/evidence-packs:generate", json=body).status_code == 400

    def test_returns_400_when_time_window_start_missing(self, authed_client):
        """time_window.start is required."""
        body = {
            "control_set": "SOC2",
            "time_window": {"end": "2025-03-31T23:59:59Z"},
        }
        assert authed_client.post("/v1/evidence-packs:generate", json=body).status_code == 400

    def test_returns_400_when_time_window_end_missing(self, authed_client):
        """time_window.end is required."""
        body = {
            "control_set": "SOC2",
            "time_window": {"start": "2025-01-01T00:00:00Z"},
        }
        assert authed_client.post("/v1/evidence-packs:generate", json=body).status_code == 400

    def test_returns_400_when_end_before_start(self, authed_client):
        """end must not precede start."""
        body = {
            "control_set": "SOC2",
            "time_window": {
                "start": "2025-06-01T00:00:00Z",
                "end": "2025-01-01T00:00:00Z",
            },
        }
        assert authed_client.post("/v1/evidence-packs:generate", json=body).status_code == 400

    def test_returns_400_when_control_set_is_blank(self, authed_client):
        """Blank control_set is rejected by the schema validator."""
        body = {**_VALID_BODY, "control_set": ""}
        assert authed_client.post("/v1/evidence-packs:generate", json=body).status_code == 400

    def test_returns_400_when_max_events_less_than_one(self, authed_client):
        """max_events_per_control must be >= 1."""
        body = {**_VALID_BODY, "options": {"max_events_per_control": 0}}
        assert authed_client.post("/v1/evidence-packs:generate", json=body).status_code == 400

    def test_returns_400_when_max_events_exceeds_10000(self, authed_client):
        """max_events_per_control must be <= 10000."""
        body = {**_VALID_BODY, "options": {"max_events_per_control": 10001}}
        assert authed_client.post("/v1/evidence-packs:generate", json=body).status_code == 400

    def test_returns_202_when_max_events_is_exactly_10000(self, authed_client):
        """max_events_per_control == 10000 is the valid upper boundary."""
        body = {**_VALID_BODY, "options": {"max_events_per_control": 10000}}
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=body)
        assert response.status_code == 202

    def test_returns_202_when_max_events_is_exactly_one(self, authed_client):
        """max_events_per_control == 1 is the valid lower boundary."""
        body = {**_VALID_BODY, "options": {"max_events_per_control": 1}}
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=body)
        assert response.status_code == 202

    def test_null_max_events_coerced_to_default(self, authed_client):
        """JSON null for max_events_per_control is treated as 'not provided' and coerced to 1000."""
        body = {**_VALID_BODY, "options": {"max_events_per_control": None}}
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ) as mock_svc:
            response = authed_client.post("/v1/evidence-packs:generate", json=body)
        assert response.status_code == 202
        assert mock_svc.call_args.kwargs["max_events_per_control"] == 1000

    def test_missing_x_trace_id_header_returns_4xx(self, mock_adapter):
        """x-trace-id is a required header; omitting it should return 4xx."""
        app.dependency_overrides[verify_token] = lambda: MOCK_TOKEN_PAYLOAD

        async def _get_adapter():
            return mock_adapter

        app.dependency_overrides[get_adapter] = _get_adapter

        with patch("app.main.DatabaseService", return_value=AsyncMock()):
            with TestClient(app, raise_server_exceptions=False) as client:
                with patch(
                    "app.main.evidencePackGenerationService",
                    new_callable=AsyncMock,
                    return_value=_SERVICE_RESULT,
                ):
                    response = client.post(
                        "/v1/evidence-packs:generate",
                        json=_VALID_BODY,
                        headers={"x-request-id": "req-001"},
                    )

        app.dependency_overrides.pop(verify_token, None)
        app.dependency_overrides.pop(get_adapter, None)

        assert response.status_code in (400, 400)

    def test_accepts_iso8601_z_suffix_in_time_window(self, authed_client):
        """'Z' suffix is accepted and treated as UTC."""
        body = {
            "control_set": "SOC2",
            "time_window": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-03-31T23:59:59Z",
            },
        }
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_SERVICE_RESULT,
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=body)

        assert response.status_code == 202


# ===========================================================================
# Auth and tenant tests
# ===========================================================================


class TestGenerateEndpointAuthAndTenant:
    """Verify authentication and tenant-derivation rules are enforced."""

    def test_returns_4xx_without_bearer_token(self, unauthed_client):
        """Requests without a Bearer token are rejected with 401 (HTTPBearer auto_error=False + explicit guard)."""
        response = unauthed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)
        assert response.status_code == 401

    def test_returns_401_when_realm_not_derivable_from_issuer(self, mock_adapter):
        """401 is returned when the JWT issuer contains no recognisable realm."""
        bad_payload = {"sub": "user-001", "iss": "https://keycloak.example.com/no-realm"}
        app.dependency_overrides[verify_token] = lambda: bad_payload

        async def _get_adapter():
            return mock_adapter

        app.dependency_overrides[get_adapter] = _get_adapter

        with patch(
            "service.authorizationService.extract_realm_from_issuer",
            return_value="unknown",
        ):
            with patch("app.main.DatabaseService", return_value=AsyncMock()):
                with patch("app.main.authorize_request", new_callable=AsyncMock):
                    with TestClient(app) as client:
                        client.headers.update(TRACE_HEADERS)
                        response = client.post(
                            "/v1/evidence-packs:generate", json=_VALID_BODY
                        )

        app.dependency_overrides.pop(verify_token, None)
        app.dependency_overrides.pop(get_adapter, None)

        assert response.status_code == 401

    def test_returns_401_when_issuer_is_empty(self, mock_adapter):
        """Empty issuer produces an unknown realm → 401."""
        bad_payload = {"sub": "user-001", "iss": ""}
        app.dependency_overrides[verify_token] = lambda: bad_payload

        async def _get_adapter():
            return mock_adapter

        app.dependency_overrides[get_adapter] = _get_adapter

        with patch("app.main.DatabaseService", return_value=AsyncMock()):
            with patch("app.main.authorize_request", new_callable=AsyncMock):
                with TestClient(app) as client:
                    client.headers.update(TRACE_HEADERS)
                    response = client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        app.dependency_overrides.pop(verify_token, None)
        app.dependency_overrides.pop(get_adapter, None)

        assert response.status_code == 401


# ===========================================================================
# Service-error → HTTP-error mapping tests
# ===========================================================================


class TestGenerateEndpointServiceErrors:
    """Verify that service exceptions are mapped to the correct HTTP status codes."""

    def test_returns_500_on_generation_error(self, authed_client):
        """EvidencePackGenerationError surfaces as HTTP 500."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            side_effect=EvidencePackGenerationError("storage write failed"),
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        assert response.status_code == 500

    def test_500_response_follows_error_schema(self, authed_client):
        """A 500 response body contains the standard {error, message, timestamp} shape."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            side_effect=EvidencePackGenerationError("oops"),
        ):
            data = authed_client.post(
                "/v1/evidence-packs:generate", json=_VALID_BODY
            ).json()

        assert "error" in data
        assert "message" in data
        assert "timestamp" in data

    def test_returns_500_on_runtime_error(self, authed_client):
        """An uncaught RuntimeError in the service surfaces as HTTP 500."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            side_effect=RuntimeError("unexpected crash"),
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        assert response.status_code == 500

    def test_returns_500_on_value_error(self, authed_client):
        """A ValueError from the service surfaces as HTTP 500."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            side_effect=ValueError("unexpected value"),
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=_VALID_BODY)

        assert response.status_code == 500


# ===========================================================================
# evidencePackGenerationService entry-point tests
# ===========================================================================


class TestEvidencePackGenerationServiceEntry:
    """Tests for the public evidencePackGenerationService coroutine directly."""

    @pytest.mark.asyncio
    async def test_returns_in_progress_immediately(self, mock_storage):
        """The service returns an in_progress dict without waiting for the background."""
        mock_db = AsyncMock()
        with patch(
            "service.evidencePackGenerationService._create_evidence_pack_row",
            new_callable=AsyncMock,
        ):
            with patch("asyncio.create_task"):
                result = await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=_TIME_START,
                    time_end=_TIME_END,
                    generated_by=USER_SUB,
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        assert result["status"] == "in_progress"

    @pytest.mark.asyncio
    async def test_result_contains_pack_id(self, mock_storage):
        """Returned dict carries the supplied pack_id."""
        mock_db = AsyncMock()
        with patch(
            "service.evidencePackGenerationService._create_evidence_pack_row",
            new_callable=AsyncMock,
        ):
            with patch("asyncio.create_task"):
                result = await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=_TIME_START,
                    time_end=_TIME_END,
                    generated_by=USER_SUB,
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        assert result["pack_id"] == PACK_ID

    @pytest.mark.asyncio
    async def test_result_poll_url_references_pack_id(self, mock_storage):
        """poll_url in the result contains the correct pack_id path segment."""
        mock_db = AsyncMock()
        with patch(
            "service.evidencePackGenerationService._create_evidence_pack_row",
            new_callable=AsyncMock,
        ):
            with patch("asyncio.create_task"):
                result = await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=_TIME_START,
                    time_end=_TIME_END,
                    generated_by=USER_SUB,
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        assert result["poll_url"] == f"/v1/evidence-packs/{PACK_ID}"

    @pytest.mark.asyncio
    async def test_estimated_completion_seconds_in_result(self, mock_storage):
        """Returned dict carries estimated_completion_seconds == 120."""
        mock_db = AsyncMock()
        with patch(
            "service.evidencePackGenerationService._create_evidence_pack_row",
            new_callable=AsyncMock,
        ):
            with patch("asyncio.create_task"):
                result = await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=_TIME_START,
                    time_end=_TIME_END,
                    generated_by=USER_SUB,
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        assert result["estimated_completion_seconds"] == _ESTIMATED_COMPLETION_SECONDS

    @pytest.mark.asyncio
    async def test_raises_type_error_when_storage_missing_zip_method(self):
        """Storage objects without zipUploadStreaming raise TypeError."""
        mock_db = AsyncMock()
        bad_storage = MagicMock(spec=[])  # no attributes

        with pytest.raises(TypeError, match="zipUploadStreaming"):
            await evidencePackGenerationService(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                generated_by=USER_SUB,
                requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                db=mock_db,
                storage=bad_storage,
            )

    @pytest.mark.asyncio
    async def test_raises_type_error_when_storage_missing_list_method(self):
        """Storage objects without listFilesInZip raise TypeError."""
        mock_db = AsyncMock()
        bad_storage = MagicMock(spec=["zipUploadStreaming"])  # missing listFilesInZip

        with pytest.raises(TypeError, match="listFilesInZip"):
            await evidencePackGenerationService(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                generated_by=USER_SUB,
                requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                db=mock_db,
                storage=bad_storage,
            )

    @pytest.mark.asyncio
    async def test_create_evidence_pack_row_called_once_per_request(self, mock_storage):
        """The DB insert helper is called exactly once per generation request."""
        mock_db = AsyncMock()
        with patch(
            "service.evidencePackGenerationService._create_evidence_pack_row",
            new_callable=AsyncMock,
        ) as mock_create:
            with patch("asyncio.create_task"):
                await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=_TIME_START,
                    time_end=_TIME_END,
                    generated_by=USER_SUB,
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        mock_create.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_background_task_is_scheduled(self, mock_storage):
        """asyncio.create_task is called exactly once to schedule background work."""
        mock_db = AsyncMock()
        with patch(
            "service.evidencePackGenerationService._create_evidence_pack_row",
            new_callable=AsyncMock,
        ):
            with patch("asyncio.create_task") as mock_task:
                await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=_TIME_START,
                    time_end=_TIME_END,
                    generated_by=USER_SUB,
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        mock_task.assert_called_once()

    @pytest.mark.asyncio
    async def test_create_row_called_with_correct_pack_id(self, mock_storage):
        """The DB insert helper receives the exact pack_id supplied by the caller."""
        mock_db = AsyncMock()
        with patch(
            "service.evidencePackGenerationService._create_evidence_pack_row",
            new_callable=AsyncMock,
        ) as mock_create:
            with patch("asyncio.create_task"):
                await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=_TIME_START,
                    time_end=_TIME_END,
                    generated_by=USER_SUB,
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs.get("pack_id") == PACK_ID

    @pytest.mark.asyncio
    async def test_create_row_called_with_correct_tenant_id(self, mock_storage):
        """The DB insert helper receives the correct tenant_id."""
        mock_db = AsyncMock()
        with patch(
            "service.evidencePackGenerationService._create_evidence_pack_row",
            new_callable=AsyncMock,
        ) as mock_create:
            with patch("asyncio.create_task"):
                await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=_TIME_START,
                    time_end=_TIME_END,
                    generated_by=USER_SUB,
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs.get("tenant_id") == TENANT_ID


# ===========================================================================
# Background task error-handling tests (_run_generation)
# ===========================================================================


class TestRunGenerationBackgroundTask:
    """Verify _run_generation marks the pack 'failed' when generation throws."""

    @pytest.mark.asyncio
    async def test_marks_pack_failed_on_generation_exception(self, mock_storage):
        """Any exception during _generate_pack_content triggers a status='failed' update."""
        mock_db = AsyncMock()
        mock_db.update = AsyncMock(return_value=None)

        with patch(
            "service.evidencePackGenerationService._generate_pack_content",
            new_callable=AsyncMock,
            side_effect=RuntimeError("disk full"),
        ):
            await _run_generation(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                generated_by=USER_SUB,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        mock_db.update.assert_awaited()
        update_call = mock_db.update.call_args
        assert update_call.kwargs["updates"]["status"] == "failed"

    @pytest.mark.asyncio
    async def test_does_not_raise_when_generation_fails(self, mock_storage):
        """_run_generation must swallow errors (fire-and-forget contract)."""
        mock_db = AsyncMock()
        mock_db.update = AsyncMock(return_value=None)

        with patch(
            "service.evidencePackGenerationService._generate_pack_content",
            new_callable=AsyncMock,
            side_effect=Exception("unexpected"),
        ):
            # Should not propagate the exception
            await _run_generation(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                generated_by=USER_SUB,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

    @pytest.mark.asyncio
    async def test_no_db_update_when_generation_succeeds(self, mock_storage):
        """If _generate_pack_content succeeds, the failure-path update is not called."""
        mock_db = AsyncMock()
        mock_db.update = AsyncMock(return_value=None)

        with patch(
            "service.evidencePackGenerationService._generate_pack_content",
            new_callable=AsyncMock,
            return_value=None,
        ):
            await _run_generation(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                generated_by=USER_SUB,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        mock_db.update.assert_not_awaited()


# ===========================================================================
# _create_evidence_pack_row helper tests
# ===========================================================================


class TestCreateEvidencePackRow:
    """Tests for the _create_evidence_pack_row DB-insert helper."""

    @pytest.mark.asyncio
    async def test_inserts_with_generating_status(self):
        """New pack rows are always inserted with status='generating'."""
        from service.evidencePackGenerationService import _create_evidence_pack_row

        mock_db = AsyncMock()
        await _create_evidence_pack_row(
            db=mock_db,
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            control_set="SOC2",
            time_start=_TIME_START,
            time_end=_TIME_END,
            generated_by=USER_SUB,
        )

        insert_call = mock_db.insert.call_args
        assert insert_call.kwargs["row"]["status"] == "generating"

    @pytest.mark.asyncio
    async def test_inserts_into_evidence_packs_table(self):
        """The insert targets the 'evidence_packs' table."""
        from service.evidencePackGenerationService import _create_evidence_pack_row

        mock_db = AsyncMock()
        await _create_evidence_pack_row(
            db=mock_db,
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            control_set="SOC2",
            time_start=_TIME_START,
            time_end=_TIME_END,
            generated_by=USER_SUB,
        )

        assert mock_db.insert.call_args.kwargs["table"] == "evidence_packs"

    @pytest.mark.asyncio
    async def test_pack_id_stored_as_uuid_object(self):
        """pack_id is converted to a uuid.UUID before insertion."""
        from service.evidencePackGenerationService import _create_evidence_pack_row

        mock_db = AsyncMock()
        await _create_evidence_pack_row(
            db=mock_db,
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            control_set="SOC2",
            time_start=_TIME_START,
            time_end=_TIME_END,
            generated_by=USER_SUB,
        )

        inserted_pack_id = mock_db.insert.call_args.kwargs["row"]["pack_id"]
        assert isinstance(inserted_pack_id, uuid.UUID)
        assert str(inserted_pack_id) == PACK_ID

    @pytest.mark.asyncio
    async def test_generated_by_stored_as_uuid_when_valid(self):
        """A valid UUID string in generated_by is stored as uuid.UUID."""
        from service.evidencePackGenerationService import _create_evidence_pack_row

        mock_db = AsyncMock()
        valid_user_id = "12345678-1234-1234-1234-123456789012"
        await _create_evidence_pack_row(
            db=mock_db,
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            control_set="SOC2",
            time_start=_TIME_START,
            time_end=_TIME_END,
            generated_by=valid_user_id,
        )

        inserted = mock_db.insert.call_args.kwargs["row"]["generated_by"]
        assert isinstance(inserted, uuid.UUID)

    @pytest.mark.asyncio
    async def test_generated_by_stored_as_none_for_non_uuid(self):
        """A non-UUID generated_by value is stored as None."""
        from service.evidencePackGenerationService import _create_evidence_pack_row

        mock_db = AsyncMock()
        await _create_evidence_pack_row(
            db=mock_db,
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            control_set="SOC2",
            time_start=_TIME_START,
            time_end=_TIME_END,
            generated_by="not-a-uuid",
        )

        inserted = mock_db.insert.call_args.kwargs["row"]["generated_by"]
        assert inserted is None

    @pytest.mark.asyncio
    async def test_control_set_stored_correctly(self):
        """The control_set value is preserved in the inserted row."""
        from service.evidencePackGenerationService import _create_evidence_pack_row

        mock_db = AsyncMock()
        await _create_evidence_pack_row(
            db=mock_db,
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            control_set="HIPAA",
            time_start=_TIME_START,
            time_end=_TIME_END,
            generated_by=USER_SUB,
        )

        assert mock_db.insert.call_args.kwargs["row"]["control_set"] == "HIPAA"

    @pytest.mark.asyncio
    async def test_initial_counters_are_zero(self):
        """Counters (total_controls, etc.) start at 0 for a new pack."""
        from service.evidencePackGenerationService import _create_evidence_pack_row

        mock_db = AsyncMock()
        await _create_evidence_pack_row(
            db=mock_db,
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            control_set="SOC2",
            time_start=_TIME_START,
            time_end=_TIME_END,
            generated_by=USER_SUB,
        )

        row = mock_db.insert.call_args.kwargs["row"]
        assert row["total_controls"] == 0
        assert row["controls_with_evidence"] == 0
        assert row["controls_missing_evidence"] == 0
        assert row["total_audit_events"] == 0

    @pytest.mark.asyncio
    async def test_generation_trigger_is_manual(self):
        """The generation_trigger field defaults to 'manual'."""
        from service.evidencePackGenerationService import _create_evidence_pack_row

        mock_db = AsyncMock()
        await _create_evidence_pack_row(
            db=mock_db,
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            control_set="SOC2",
            time_start=_TIME_START,
            time_end=_TIME_END,
            generated_by=USER_SUB,
        )

        assert mock_db.insert.call_args.kwargs["row"]["generation_trigger"] == "manual"


# ===========================================================================
# _build_audit_event_filters helper tests
# ===========================================================================


class TestBuildAuditEventFilters:
    """Tests for the _build_audit_event_filters function."""

    def test_always_includes_event_type_filter(self):
        """The output always contains an event_type equality filter."""
        filters = _build_audit_event_filters("policy.decision", None, _TIME_START, _TIME_END)
        event_type_filters = [f for f in filters if f.get("field") == "event_type"]
        assert len(event_type_filters) == 1
        assert event_type_filters[0]["value"] == "policy.decision"

    def test_always_includes_timestamp_gte_filter(self):
        """The output always contains a timestamp >= (gte) filter."""
        filters = _build_audit_event_filters("event", None, _TIME_START, _TIME_END)
        gte = [f for f in filters if f.get("field") == "timestamp" and f.get("operator") == "gte"]
        assert len(gte) == 1
        assert gte[0]["value"] == _TIME_START

    def test_always_includes_timestamp_lte_filter(self):
        """The output always contains a timestamp <= (lte) filter."""
        filters = _build_audit_event_filters("event", None, _TIME_START, _TIME_END)
        lte = [f for f in filters if f.get("field") == "timestamp" and f.get("operator") == "lte"]
        assert len(lte) == 1
        assert lte[0]["value"] == _TIME_END

    def test_none_raw_filter_produces_three_base_filters(self):
        """With no raw_filter, exactly three base filters are emitted."""
        filters = _build_audit_event_filters("event_type", None, _TIME_START, _TIME_END)
        assert len(filters) == 3

    def test_raw_filter_adds_payload_filter(self):
        """A raw_filter key/value pair is added as a payload.{key} filter."""
        filters = _build_audit_event_filters(
            "event", {"action": "deny"}, _TIME_START, _TIME_END
        )
        payload_filters = [f for f in filters if f.get("field") == "payload.action"]
        assert len(payload_filters) == 1
        assert payload_filters[0]["value"] == "deny"

    def test_reason_code_filter_targets_denial_reasons(self):
        """A reason_code key is mapped to payload.response_payload.reasons with json_array_key."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": "R001"}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 1
        assert rc_filters[0]["json_array_key"] == "code"
        assert rc_filters[0]["value"] == "R001"

    def test_reason_code_list_uses_in_operator(self):
        """A list reason_code builds a single IN filter covering all codes."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": ["R001", "R002"]}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 1
        assert rc_filters[0]["json_array_key"] == "code"
        assert rc_filters[0]["operator"] == "in"
        assert rc_filters[0]["value"] == ["R001", "R002"]

    def test_reason_code_list_skips_empty_items(self):
        """Empty and whitespace-only strings in a reason_code list are stripped; all-empty list is dropped."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": ["", ""]}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 0

    def test_reason_code_list_skips_whitespace_only_items(self):
        """Whitespace-only strings in a reason_code list are stripped and dropped."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": [" ", "  "]}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 0

    def test_reason_code_list_strips_whitespace_from_valid_items(self):
        """Whitespace surrounding valid codes is stripped before the filter is built."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": ["  R001  ", " R002 "]}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 1
        assert rc_filters[0]["value"] == ["R001", "R002"]

    def test_reason_code_whitespace_only_scalar_is_skipped(self):
        """A whitespace-only scalar reason_code is silently dropped (no filter added)."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": "   "}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 0

    def test_reason_code_scalar_whitespace_is_stripped(self):
        """Surrounding whitespace on a scalar reason_code is stripped before the filter is built."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": "  R001  "}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 1
        assert rc_filters[0]["value"] == "R001"

    def test_reason_code_list_with_some_empty_items_keeps_valid(self):
        """Valid codes are kept even when the list also contains empty strings."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": ["R001", ""]}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 1
        assert rc_filters[0]["value"] == ["R001"]

    def test_empty_reason_code_is_skipped(self):
        """An empty reason_code value is silently dropped (no filter added)."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": ""}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 0

    def test_none_reason_code_is_skipped(self):
        """A None reason_code value is silently dropped."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": None}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 0

    def test_zero_reason_code_is_kept(self):
        """reason_code == 0 is a valid (falsy but non-empty) value and must be kept."""
        filters = _build_audit_event_filters(
            "event", {"reason_code": 0}, _TIME_START, _TIME_END
        )
        rc_filters = [f for f in filters if f.get("field") == "payload.response_payload.reasons"]
        assert len(rc_filters) == 1

    def test_wildcard_pattern_uses_like_operator(self):
        """A pattern containing '*' triggers a LIKE filter, not an equality filter."""
        filters = _build_audit_event_filters("auth.*", None, _TIME_START, _TIME_END)
        event_type_filters = [f for f in filters if f.get("field") == "event_type"]
        assert len(event_type_filters) == 1
        assert event_type_filters[0].get("operator") == "like"
        assert "%" in event_type_filters[0]["value"]

    def test_question_mark_wildcard_uses_like_operator(self):
        """A pattern containing '?' also triggers a LIKE filter."""
        filters = _build_audit_event_filters("auth.?", None, _TIME_START, _TIME_END)
        event_type_filters = [f for f in filters if f.get("field") == "event_type"]
        assert event_type_filters[0].get("operator") == "like"

    def test_multiple_raw_filters_all_appended(self):
        """Multiple payload filters are all appended."""
        raw = {"action": "deny", "resource_type": "policy"}
        filters = _build_audit_event_filters("event", raw, _TIME_START, _TIME_END)
        payload_keys = {f["field"] for f in filters if f["field"].startswith("payload.")}
        assert "payload.action" in payload_keys
        assert "payload.resource_type" in payload_keys


# ===========================================================================
# _normalize_csv_filename helper tests
# ===========================================================================


class TestNormalizeCsvFilename:
    """Tests for the _normalize_csv_filename helper."""

    def test_json_extension_replaced_with_csv(self):
        assert _normalize_csv_filename("policy_decisions.json") == "policy_decisions.csv"

    def test_csv_extension_preserved(self):
        assert _normalize_csv_filename("events.csv") == "events.csv"

    def test_no_extension_appends_csv(self):
        assert _normalize_csv_filename("audit_events") == "audit_events.csv"

    def test_path_prefix_stripped(self):
        assert _normalize_csv_filename("controls/evidence/events.json") == "events.csv"

    def test_windows_backslash_path_stripped(self):
        assert _normalize_csv_filename("controls\\evidence\\events.json") == "events.csv"

    def test_leading_trailing_whitespace_stripped(self):
        assert _normalize_csv_filename("  events.json  ") == "events.csv"

    def test_uppercase_converted_to_lowercase(self):
        assert _normalize_csv_filename("Events.JSON") == "events.csv"

    def test_already_normalized_filename_unchanged(self):
        assert _normalize_csv_filename("access_logs.csv") == "access_logs.csv"


# ===========================================================================
# _is_valid_uuid helper tests
# ===========================================================================


class TestIsValidUuid:
    """Tests for the _is_valid_uuid helper."""

    def test_standard_uuid4_string_is_valid(self):
        assert _is_valid_uuid("550e8400-e29b-41d4-a716-446655440000") is True

    def test_non_uuid_string_is_invalid(self):
        assert _is_valid_uuid("not-a-uuid") is False

    def test_empty_string_is_invalid(self):
        assert _is_valid_uuid("") is False

    def test_none_is_invalid(self):
        assert _is_valid_uuid(None) is False  # type: ignore[arg-type]

    def test_integer_is_invalid(self):
        assert _is_valid_uuid(12345) is False  # type: ignore[arg-type]

    def test_uuid_without_hyphens_is_valid(self):
        assert _is_valid_uuid("550e8400e29b41d4a716446655440000") is True


# ===========================================================================
# Waiver enrichment helper tests
# ===========================================================================


WAIVER_ID = "11111111-1111-1111-1111-111111111111"
REQUESTED_BY = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
APPROVED_BY = "9d998c28-2c1e-4383-93ba-d2a14d16e3d4"


def _event_with_waivers(waivers_applied: list[dict]) -> dict:
    return {
        "event_id": uuid.uuid4(),
        "tenant_id": TENANT_ID,
        "timestamp": "2026-01-02T03:04:05+00:00",
        "payload": {
            "response_payload": {
                "decision": "allow",
                "waivers_applied": waivers_applied,
            }
        },
    }


@pytest.mark.asyncio
async def test_enrich_events_minimal_mode_waiver_event_sets_ids_without_db_lookup():
    mock_db = AsyncMock()
    events = [_event_with_waivers([{"waiver_id": WAIVER_ID, "approved_by": APPROVED_BY}])]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "minimal", mock_db)

    assert enriched[0]["waiver_ids"] == json.dumps([WAIVER_ID])
    assert "waiver_metadata" not in enriched[0]
    mock_db.find.assert_not_called()


@pytest.mark.asyncio
async def test_enrich_events_minimal_mode_non_waiver_event_sets_empty_ids_array():
    mock_db = AsyncMock()
    events = [_event_with_waivers([])]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "minimal", mock_db)

    assert enriched[0]["waiver_ids"] == ""
    assert "waiver_metadata" not in enriched[0]
    mock_db.find.assert_not_called()


@pytest.mark.asyncio
async def test_enrich_events_expanded_mode_uses_db_row_metadata():
    approved_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    mock_db = AsyncMock()
    mock_db.find.return_value = [{
        "waiver_id": uuid.UUID(WAIVER_ID),
        "requested_by": uuid.UUID(REQUESTED_BY),
        "approved_by": uuid.UUID(APPROVED_BY),
        "approved_at": approved_at,
        "status": "approved",
        "evidence_refs": [],
    }]
    events = [_event_with_waivers([{"waiver_id": WAIVER_ID, "approved_by": APPROVED_BY}])]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "expanded", mock_db)

    assert enriched[0]["waiver_ids"] == json.dumps([WAIVER_ID])
    assert json.loads(enriched[0]["waiver_metadata"]) == [{
        "waiver_id": WAIVER_ID,
        "requested_by": REQUESTED_BY,
        "approved_by": APPROVED_BY,
        "approved_at": "2026-01-01T00:00:00Z",
        "waiver_override_timestamp": "2026-01-02T03:04:05+00:00",
        "evidence_refs": [],
    }]


@pytest.mark.asyncio
async def test_enrich_events_expanded_mode_omits_none_metadata_fields():
    mock_db = AsyncMock()
    mock_db.find.return_value = [{
        "waiver_id": uuid.UUID(WAIVER_ID),
        "requested_by": None,
        "approved_by": None,
        "approved_at": None,
        "status": "approved",
        "evidence_refs": None,
    }]
    events = [_event_with_waivers([{"waiver_id": WAIVER_ID}])]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "expanded", mock_db)

    assert json.loads(enriched[0]["waiver_metadata"]) == [{
        "waiver_id": WAIVER_ID,
        "waiver_override_timestamp": "2026-01-02T03:04:05+00:00",
    }]


@pytest.mark.asyncio
async def test_enrich_events_expanded_mode_empty_waivers_uses_empty_cells():
    mock_db = AsyncMock()
    events = [_event_with_waivers([])]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "expanded", mock_db)

    assert enriched[0]["waiver_ids"] == ""
    assert enriched[0]["waiver_metadata"] == ""


@pytest.mark.asyncio
async def test_enrich_events_expanded_mode_falls_back_when_waiver_not_in_db():
    missing_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    mock_db = AsyncMock()
    mock_db.find.return_value = []
    events = [_event_with_waivers([{"waiver_id": missing_id, "approved_by": APPROVED_BY}])]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "expanded", mock_db)

    assert json.loads(enriched[0]["waiver_metadata"]) == [{
        "waiver_id": missing_id,
        "approved_by": APPROVED_BY,
        "waiver_override_timestamp": "2026-01-02T03:04:05+00:00",
        "evidence_refs": [],
    }]


@pytest.mark.asyncio
async def test_enrich_events_expanded_mode_ignores_invalid_waiver_ids_in_lookup():
    valid_id = WAIVER_ID
    invalid_id = "waiver-tool-002"
    approved_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    mock_db = AsyncMock()
    mock_db.find.return_value = [{
        "waiver_id": uuid.UUID(valid_id),
        "requested_by": uuid.UUID(REQUESTED_BY),
        "approved_by": uuid.UUID(APPROVED_BY),
        "approved_at": approved_at,
        "status": "approved",
        "evidence_refs": [],
    }]
    events = [_event_with_waivers([
        {"waiver_id": valid_id, "approved_by": APPROVED_BY},
        {"waiver_id": invalid_id, "approved_by": APPROVED_BY},
    ])]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "expanded", mock_db)

    assert mock_db.find.call_count == 1
    find_filters = mock_db.find.call_args.kwargs["filters"]
    waiver_filter = next(f for f in find_filters if f["field"] == "waiver_id")
    assert waiver_filter["value"] == [valid_id]

    metadata = json.loads(enriched[0]["waiver_metadata"])
    assert metadata[0]["waiver_id"] == valid_id
    assert metadata[1]["waiver_id"] == invalid_id


@pytest.mark.asyncio
async def test_enrich_events_expanded_mode_serializes_datetime_event_timestamp():
    approved_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    event_timestamp = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    mock_db = AsyncMock()
    mock_db.find.return_value = [{
        "waiver_id": uuid.UUID(WAIVER_ID),
        "requested_by": uuid.UUID(REQUESTED_BY),
        "approved_by": uuid.UUID(APPROVED_BY),
        "approved_at": approved_at,
        "status": "approved",
        "evidence_refs": [],
    }]
    events = [{
        "event_id": uuid.uuid4(),
        "tenant_id": TENANT_ID,
        "timestamp": event_timestamp,
        "payload": {
            "response_payload": {
                "decision": "allow",
                "waivers_applied": [{"waiver_id": WAIVER_ID, "approved_by": APPROVED_BY}],
            }
        },
    }]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "expanded", mock_db)

    assert json.loads(enriched[0]["waiver_metadata"]) == [{
        "waiver_id": WAIVER_ID,
        "requested_by": REQUESTED_BY,
        "approved_by": APPROVED_BY,
        "approved_at": "2026-01-01T00:00:00Z",
        "waiver_override_timestamp": "2026-01-02T03:04:05Z",
        "evidence_refs": [],
    }]


@pytest.mark.asyncio
async def test_enrich_events_expanded_mode_preserves_two_waivers_as_self_describing_objects():
    mock_db = AsyncMock()
    mock_db.find.return_value = [
        {"waiver_id": "a", "requested_by": None, "approved_by": "approver-a", "approved_at": None, "status": "approved", "evidence_refs": []},
        {"waiver_id": "b", "requested_by": None, "approved_by": "approver-b", "approved_at": None, "status": "approved", "evidence_refs": []},
    ]
    events = [_event_with_waivers([{"waiver_id": "a"}, {"waiver_id": "b"}])]

    enriched = await _enrich_events_with_waiver_data(events, TENANT_ID, "expanded", mock_db)

    assert json.loads(enriched[0]["waiver_ids"]) == ["a", "b"]
    metadata = json.loads(enriched[0]["waiver_metadata"])
    assert len(metadata) == 2
    assert metadata[0]["waiver_id"] == "a"
    assert metadata[1]["waiver_id"] == "b"


def test_flatten_waivers_applied_replaces_agent_parent_with_sub_waivers():
    entry = {"waiver_id": "top-level-id", "waivers": [{"waiver_id": "a"}, {"waiver_id": "b"}]}

    assert _flatten_waivers_applied([entry]) == [{"waiver_id": "a"}, {"waiver_id": "b"}]


# ===========================================================================
# _events_to_csv helper tests
# ===========================================================================


class TestEventsToCsv:
    """Tests for the _events_to_csv serialisation helper."""

    def _make_event(self, **overrides) -> dict:
        event = {col: f"val_{col}" for col in _AUDIT_EVENT_COLUMNS}
        event["event_id"] = uuid.UUID(PACK_ID)
        event["timestamp"] = _TIME_START
        event.update(overrides)
        return event

    def test_returns_bytes(self):
        """Output is always bytes."""
        result = _events_to_csv([self._make_event()])
        assert isinstance(result, bytes)

    def test_csv_includes_header_row(self):
        """Output contains a header line with column names."""
        result = _events_to_csv([self._make_event()]).decode("utf-8")
        first_line = result.splitlines()[0]
        assert "event_id" in first_line

    def test_uuid_serialised_as_string(self):
        """uuid.UUID values are written as plain UUID strings."""
        event_id = uuid.UUID(PACK_ID)
        result = _events_to_csv([self._make_event(event_id=event_id)]).decode("utf-8")
        assert PACK_ID in result

    def test_datetime_serialised_as_iso8601(self):
        """datetime values are written as ISO-8601 strings."""
        result = _events_to_csv([self._make_event()]).decode("utf-8")
        assert "2025-01-01" in result

    def test_payload_not_in_primary_column_order_when_include_raw_events_false(self):
        """When include_raw_events=False, payload is excluded from the primary column_order.
        json_to_csv appends it as an extra column, so it appears after 'signature'."""
        result = _events_to_csv([self._make_event()], include_raw_events=False).decode("utf-8")
        header_cols = result.splitlines()[0].split(",")
        # payload is appended by json_to_csv after the ordered columns
        assert "payload" in header_cols
        assert header_cols.index("payload") > header_cols.index("signature")

    def test_payload_included_when_include_raw_events_true(self):
        """payload column is present when include_raw_events=True (default)."""
        result = _events_to_csv([self._make_event()], include_raw_events=True).decode("utf-8")
        header = result.splitlines()[0]
        assert "payload" in header

    def test_waiver_metadata_excluded_in_minimal_mode(self):
        """Minimal waiver detail mode drops the waiver_metadata column entirely."""
        event = self._make_event()
        event.pop("waiver_metadata", None)
        result = _events_to_csv([event], waiver_detail_level="minimal").decode("utf-8")
        header_cols = result.splitlines()[0].split(",")
        assert "waiver_metadata" not in header_cols

    def test_waiver_metadata_included_in_expanded_mode(self):
        """Expanded waiver detail mode keeps the waiver_metadata column available."""
        result = _events_to_csv([self._make_event()], waiver_detail_level="expanded").decode("utf-8")
        header_cols = result.splitlines()[0].split(",")
        assert "waiver_metadata" in header_cols

    def test_multiple_events_produce_multiple_data_rows(self):
        """N events produce N data rows (plus one header row)."""
        events = [self._make_event() for _ in range(5)]
        lines = [l for l in _events_to_csv(events).decode("utf-8").splitlines() if l.strip()]
        # header + 5 data rows
        assert len(lines) == 6

    def test_empty_events_list_returns_bytes_with_null_row(self):
        """An empty event list is handled gracefully — a null data row is substituted
        so that json_to_csv can still write a header row."""
        result = _events_to_csv([])
        assert isinstance(result, bytes)
        lines = [ln for ln in result.decode("utf-8").splitlines() if ln.strip()]
        # header row + 1 null data row
        assert len(lines) >= 1


# ===========================================================================
# _fnmatch_to_sql_like helper tests
# ===========================================================================


class TestFnmatchToSqlLike:
    """Tests for the _fnmatch_to_sql_like glob-to-LIKE translator."""

    def test_asterisk_converted_to_percent(self):
        """'*' is translated to '%' for SQL LIKE."""
        assert _fnmatch_to_sql_like("auth.*") == "auth.%"

    def test_question_mark_converted_to_underscore(self):
        """'?' is translated to '_' for SQL LIKE."""
        assert _fnmatch_to_sql_like("auth.?") == "auth._"

    def test_percent_sign_is_escaped(self):
        """Literal '%' in the pattern is escaped to '\\%'."""
        assert _fnmatch_to_sql_like("100%") == "100\\%"

    def test_literal_underscore_is_escaped(self):
        """Literal '_' in the pattern is escaped to '\\_'."""
        assert _fnmatch_to_sql_like("auth_v2") == "auth\\_v2"

    def test_mixed_wildcards_and_literals(self):
        """A pattern with both '*' and literal characters converts correctly."""
        assert _fnmatch_to_sql_like("deploy*") == "deploy%"

    def test_plain_pattern_unchanged(self):
        """A pattern with no wildcards or special chars passes through unchanged."""
        assert _fnmatch_to_sql_like("policy.decision") == "policy.decision"

    def test_combined_escape_and_wildcard(self):
        """Literal '%' is escaped before '*' is replaced with '%'."""
        result = _fnmatch_to_sql_like("100%_*")
        assert result == "100\\%\\_%" 


# ===========================================================================
# _run_generation inner-exception tests
# ===========================================================================


class TestRunGenerationInnerException:
    """Additional _run_generation tests covering the inner DB-update failure path."""

    @pytest.mark.asyncio
    async def test_silently_handles_db_update_failure_after_generation_error(
        self, mock_storage
    ):
        """When both _generate_pack_content AND db.update() raise, no exception propagates."""
        mock_db = AsyncMock()
        mock_db.update = AsyncMock(side_effect=Exception("db unavailable"))

        with patch(
            "service.evidencePackGenerationService._generate_pack_content",
            new_callable=AsyncMock,
            side_effect=RuntimeError("disk full"),
        ):
            # Must not raise even when the failure-path update also fails.
            await _run_generation(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                generated_by=USER_SUB,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )


# ===========================================================================
# _generate_pack_content integration tests
# ===========================================================================

_CONTROL_ID = "10000000-0000-0000-0000-000000000001"


def _make_control_row(pattern: str = "policy.decision", ev_type: str = "audit_event") -> dict:
    """Build a minimal controls row with one required_evidence entry."""
    return {
        "control_id": uuid.UUID(_CONTROL_ID),
        "required_evidence": [
            {
                "type": ev_type,
                "pattern": pattern,
                "filename": "policy_decisions.csv",
                "filter": None,
            }
        ],
    }


def _make_policy_control_row(path: str = "policy/test/path", filename: str = "policy.json") -> dict:
    """Build a minimal controls row with one policy required_evidence entry."""
    return {
        "control_id": uuid.UUID(_CONTROL_ID),
        "required_evidence": [
            {
                "type": "policy",
                "path": path,
                "filename": filename,
            }
        ],
    }


def _make_audit_event_row() -> dict:
    """Build a minimal audit_events row with all expected columns."""
    row = {col: f"val_{col}" for col in _AUDIT_EVENT_COLUMNS}
    row["event_id"] = uuid.UUID(PACK_ID)
    row["timestamp"] = _TIME_START
    row["payload"] = {"action": "allow"}
    return row


def _make_pack_row_after_generation() -> dict:
    """Build the evidence_packs row returned after generation completes."""
    return {
        "pack_id": uuid.UUID(PACK_ID),
        "control_set": "SOC2",
        "tenant_id": TENANT_ID,
        "time_window_start": _TIME_START,
        "time_window_end": _TIME_END,
        "generated_by": None,
        "created_at": _TIME_START,
    }


def _make_db_for_full_generation(
    audit_events: list | None = None,
    pack_row: dict | None = None,
    control_pattern: str = "policy.decision",
    ev_type: str = "audit_event",
) -> AsyncMock:
    """Return a pre-configured AsyncMock db for a successful _generate_pack_content run.

    DB find call order inside _generate_pack_content:
      1. controls_to_control_set lookup
      2. controls lookup
      3. audit_events lookup (per evidence def)
      4. evidence_packs fetch (post-generation, for validation)
    """
    events = audit_events if audit_events is not None else [_make_audit_event_row()]
    pack = pack_row if pack_row is not None else _make_pack_row_after_generation()
    mock_db = AsyncMock()
    mock_db.find = AsyncMock(
        side_effect=[
            [{"control_id": uuid.UUID(_CONTROL_ID)}],  # 1. control_set membership
            [_make_control_row(pattern=control_pattern, ev_type=ev_type)],  # 2. controls
            events,                                     # 3. audit_events
            [pack],                                     # 4. pack row after generation
        ]
    )
    mock_db.insert = AsyncMock()
    mock_db.update = AsyncMock()
    return mock_db


class TestGeneratePackContent:
    """Tests for the _generate_pack_content background generation function."""

    @pytest.mark.asyncio
    async def test_raises_when_control_set_has_no_controls(self, mock_storage):
        """EvidencePackGenerationError raised when no controls exist for the control_set."""
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])  # empty controls_to_control_set

        with pytest.raises(EvidencePackGenerationError, match="No controls"):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

    @pytest.mark.asyncio
    async def test_happy_path_inserts_evidence_pack_items(self, mock_storage):
        """A control with one audit_event evidence def produces one pack_items insert."""
        mock_db = _make_db_for_full_generation()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        mock_db.insert.assert_awaited()
        insert_call = mock_db.insert.call_args
        assert insert_call.kwargs["table"] == "evidence_pack_items"
        assert insert_call.kwargs["row"]["evidence_type"] == "audit_events"

    @pytest.mark.asyncio
    async def test_happy_path_updates_pack_to_generated(self, mock_storage):
        """The evidence_packs row is updated to status='generated' after collection."""
        mock_db = _make_db_for_full_generation()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        update_calls = mock_db.update.call_args_list
        statuses = [c.kwargs["updates"].get("status") for c in update_calls]
        assert "generated" in statuses

    @pytest.mark.asyncio
    async def test_non_audit_event_evidence_type_is_skipped(self, mock_storage):
        """Evidence definitions with type != 'audit_event' are skipped silently."""
        mock_db = _make_db_for_full_generation(ev_type="document")
        # Patch controls_to_control_set + controls + pack_row (no audit_events call)
        mock_db.find = AsyncMock(
            side_effect=[
                [{"control_id": uuid.UUID(_CONTROL_ID)}],
                [_make_control_row(ev_type="document")],
                [_make_pack_row_after_generation()],
            ]
        )

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        # No evidence_pack_items inserts for a non-audit_event evidence def
        if mock_db.insert.called:
            insert_tables = [c.kwargs.get("table") for c in mock_db.insert.call_args_list]
            assert "evidence_pack_items" not in insert_tables

    @pytest.mark.asyncio
    async def test_validation_failure_marks_pack_failed(self, mock_storage):
        """When evidencePackValidationService raises, the pack is marked 'failed'."""
        mock_db = _make_db_for_full_generation()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            side_effect=Exception("validation pipeline crashed"),
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        update_calls = mock_db.update.call_args_list
        statuses = [c.kwargs["updates"].get("status") for c in update_calls]
        assert "failed" in statuses

    @pytest.mark.asyncio
    async def test_pack_not_found_after_generation_does_not_raise(self, mock_storage):
        """If the pack row disappears after generation completes, the function returns cleanly."""
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(
            side_effect=[
                [{"control_id": uuid.UUID(_CONTROL_ID)}],
                [_make_control_row()],
                [_make_audit_event_row()],
                [],  # pack row missing after generation
            ]
        )
        mock_db.insert = AsyncMock()
        mock_db.update = AsyncMock()

        # Should not raise even when the pack row has disappeared
        await _generate_pack_content(
            pack_id=PACK_ID,
            tenant_id=TENANT_ID,
            x_trace_id="",
            x_request_id="",
            control_set="SOC2",
            time_start=_TIME_START,
            time_end=_TIME_END,
            db=mock_db,
            storage=mock_storage,
            generation_start=0.0,
        )

    @pytest.mark.asyncio
    async def test_empty_audit_events_still_produces_pack_item(self, mock_storage):
        """A control with no matching audit_events still produces a pack_items insert."""
        mock_db = _make_db_for_full_generation(audit_events=[])

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        mock_db.insert.assert_awaited()

    @pytest.mark.asyncio
    async def test_wildcard_pattern_queries_with_like_filter(self, mock_storage):
        """A wildcard evidence pattern results in a LIKE-based DB filter for audit_events."""
        mock_db = _make_db_for_full_generation(control_pattern="auth.*")

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        # Verify that the audit_events find call used a LIKE filter
        audit_events_call = mock_db.find.call_args_list[2]
        filters = audit_events_call.kwargs.get("filters", [])
        event_type_filter = next(
            (f for f in filters if f.get("field") == "event_type"), None
        )
        assert event_type_filter is not None
        assert event_type_filter.get("operator") == "like"

    @pytest.mark.asyncio
    async def test_max_events_per_control_forwarded_to_db_find(self, mock_storage):
        """max_events_per_control is passed as the 'limit' argument to db.find."""
        mock_db = _make_db_for_full_generation()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                max_events_per_control=50,
            )

        audio_events_call = mock_db.find.call_args_list[2]
        assert audio_events_call.kwargs.get("limit") == 50

    @pytest.mark.asyncio
    async def test_missing_policy_manager_records_missing_policy_item(self, mock_storage):
        """Policy evidence is marked missing when no policy manager is configured."""
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(
            side_effect=[
                [{"control_id": uuid.UUID(_CONTROL_ID)}],
                [_make_policy_control_row(path="opa/missing")],
                [_make_pack_row_after_generation()],
            ]
        )
        mock_db.insert = AsyncMock()
        mock_db.update = AsyncMock()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=None,
            )

        inserted_rows = [
            c.kwargs["row"]
            for c in mock_db.insert.call_args_list
            if c.kwargs.get("table") == "evidence_pack_items"
        ]
        assert len(inserted_rows) == 1
        assert inserted_rows[0]["evidence_type"] == "policy"
        assert inserted_rows[0]["item_status"] == "missing"
        assert "policy manager is not configured" in inserted_rows[0]["validation_notes"]
        mock_storage.zipUploadStreaming.assert_not_called()

    @pytest.mark.asyncio
    async def test_policy_retrieval_service_error_records_missing_policy_item(self, mock_storage):
        """Policy retrieval failures are recorded as missing evidence instead of aborting generation."""
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(
            side_effect=[
                [{"control_id": uuid.UUID(_CONTROL_ID)}],
                [_make_policy_control_row(path="opa/not-found")],
                [_make_pack_row_after_generation()],
            ]
        )
        mock_db.insert = AsyncMock()
        mock_db.update = AsyncMock()
        mock_policy_manager = MagicMock()
        mock_policy_manager.get_policy.side_effect = PolicyManagerServiceError("not found")

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=mock_policy_manager,
            )

        inserted_rows = [
            c.kwargs["row"]
            for c in mock_db.insert.call_args_list
            if c.kwargs.get("table") == "evidence_pack_items"
        ]
        assert len(inserted_rows) == 1
        assert inserted_rows[0]["item_status"] == "missing"
        assert "not found" in inserted_rows[0]["validation_notes"]
        mock_storage.zipUploadStreaming.assert_not_called()

    @pytest.mark.asyncio
    async def test_policy_retrieval_runs_in_executor_before_upload(self, mock_storage):
        """Policy retrieval uses run_in_executor so the async worker does not block the event loop."""
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(
            side_effect=[
                [{"control_id": uuid.UUID(_CONTROL_ID)}],
                [_make_policy_control_row(path="opa/allow", filename="policy.json")],
                [_make_pack_row_after_generation()],
            ]
        )
        mock_db.insert = AsyncMock()
        mock_db.update = AsyncMock()
        mock_policy_manager = MagicMock()
        mock_policy_manager.get_policy.return_value = {"result": {"allow": True}}

        loop = MagicMock()
        loop.run_in_executor = AsyncMock(
            side_effect=[
                {"result": {"allow": True}},
                "s3://bucket/evidence-pack-policy.zip",
            ]
        )

        with patch(
            "service.evidencePackGenerationService.asyncio.get_running_loop",
            return_value=loop,
        ), patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=mock_policy_manager,
            )

        assert loop.run_in_executor.await_count == 2
        first_call = loop.run_in_executor.await_args_list[0]
        second_call = loop.run_in_executor.await_args_list[1]
        assert first_call.args == (None, mock_policy_manager.get_policy, TENANT_ID, "opa/allow")
        assert second_call.args == (
            None,
            mock_storage.zipUploadStreaming,
            PACK_ID,
            f"control-{_CONTROL_ID}/policy.json",
            b'{"result": {"allow": true}}',
        )

    # -----------------------------------------------------------------------
    # Policy bundle revision capture (diff changes)
    # -----------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_policy_bundle_revision_captured_and_uploaded_when_policy_manager_provided(
        self, mock_storage
    ):
        """When policy_manager is provided and revision succeeds, policy_version.json is uploaded."""
        import json as _json

        mock_db = _make_db_for_full_generation()
        mock_policy_manager = MagicMock()
        mock_policy_manager.get_policy_bundle_revision.return_value = "sha256-bundle-rev"

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=mock_policy_manager,
            )

        # policy_version.json must have been uploaded to the zip
        upload_calls = [
            call
            for call in mock_storage.zipUploadStreaming.call_args_list
            if call.args[1] == "policy_version.json"
        ]
        assert len(upload_calls) == 1
        uploaded_bytes = upload_calls[0].args[2]
        data = _json.loads(uploaded_bytes.decode("utf-8"))
        assert data["version"] == "sha256-bundle-rev"

    @pytest.mark.asyncio
    async def test_policy_bundle_version_included_in_artifact_refs_when_revision_captured(
        self, mock_storage
    ):
        """artifact_refs in the DB update includes policy_bundle_version when revision is captured."""
        mock_db = _make_db_for_full_generation()
        mock_policy_manager = MagicMock()
        mock_policy_manager.get_policy_bundle_revision.return_value = "sha256-rev-001"

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=mock_policy_manager,
            )

        # Find the DB update call that sets status='generated'
        generated_update = next(
            (
                c for c in mock_db.update.call_args_list
                if c.kwargs.get("updates", {}).get("status") == "generated"
            ),
            None,
        )
        assert generated_update is not None
        artifact_refs = generated_update.kwargs["updates"]["artifact_refs"]
        assert artifact_refs.get("policy_bundle_version") == "sha256-rev-001"

    @pytest.mark.asyncio
    async def test_policy_bundle_version_absent_from_artifact_refs_when_no_policy_manager(
        self, mock_storage
    ):
        """When policy_manager=None, artifact_refs does not contain policy_bundle_version."""
        mock_db = _make_db_for_full_generation()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=None,
            )

        generated_update = next(
            (
                c for c in mock_db.update.call_args_list
                if c.kwargs.get("updates", {}).get("status") == "generated"
            ),
            None,
        )
        assert generated_update is not None
        artifact_refs = generated_update.kwargs["updates"]["artifact_refs"]
        assert "policy_bundle_version" not in artifact_refs

    @pytest.mark.asyncio
    async def test_policy_bundle_revision_failure_swallowed_and_generation_continues(
        self, mock_storage
    ):
        """If get_policy_bundle_revision raises, the exception is swallowed and generation proceeds."""
        mock_db = _make_db_for_full_generation()
        mock_policy_manager = MagicMock()
        mock_policy_manager.get_policy_bundle_revision.side_effect = Exception("OPA unavailable")

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            # Must not raise
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=mock_policy_manager,
            )

        # Pack must still progress to 'generated'
        statuses = [
            c.kwargs["updates"].get("status") for c in mock_db.update.call_args_list
        ]
        assert "generated" in statuses

    @pytest.mark.asyncio
    async def test_policy_bundle_version_absent_when_revision_retrieval_fails(
        self, mock_storage
    ):
        """If get_policy_bundle_revision raises, policy_bundle_version is not in artifact_refs."""
        mock_db = _make_db_for_full_generation()
        mock_policy_manager = MagicMock()
        mock_policy_manager.get_policy_bundle_revision.side_effect = RuntimeError("timeout")

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=mock_policy_manager,
            )

        generated_update = next(
            (
                c for c in mock_db.update.call_args_list
                if c.kwargs.get("updates", {}).get("status") == "generated"
            ),
            None,
        )
        assert generated_update is not None
        artifact_refs = generated_update.kwargs["updates"]["artifact_refs"]
        assert "policy_bundle_version" not in artifact_refs

    @pytest.mark.asyncio
    async def test_policy_version_json_not_uploaded_when_no_policy_manager(self, mock_storage):
        """When policy_manager=None, no policy_version.json upload is made."""
        mock_db = _make_db_for_full_generation()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ):
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                policy_manager=None,
            )

        policy_version_uploads = [
            c for c in mock_storage.zipUploadStreaming.call_args_list
            if len(c.args) > 1 and c.args[1] == "policy_version.json"
        ]
        assert policy_version_uploads == []


# ===========================================================================
# Audit emit coverage for generation lifecycle events
# ===========================================================================


class TestGenerationAuditEmits:
    """Verify emit_generating / emit_generated are called correctly."""

    @pytest.mark.asyncio
    async def test_emit_generating_called_on_entry(self, mock_adapter, mock_storage):
        """evidencePackGenerationService emits 'generating' with correct args."""
        with patch(
            "service.evidencePackGenerationService.emit_generating"
        ) as mock_emit, \
             patch(
            "service.evidencePackGenerationService.asyncio.create_task"
        ):
            await evidencePackGenerationService(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                generated_by=USER_SUB,
                requested_at=datetime.now(timezone.utc),
                db=mock_adapter,
                storage=mock_storage,
                actor_context=MOCK_TOKEN_PAYLOAD,
                trace_id="trace-gen-001",
                request_id="req-gen-001",
                audit_parameters={"control_set": "SOC2"},
            )

        mock_emit.assert_called_once_with(
            pack_id=PACK_ID,
            parameters={"control_set": "SOC2"},
            token_payload=MOCK_TOKEN_PAYLOAD,
            tenant_id=TENANT_ID,
            trace_id="trace-gen-001",
            request_id="req-gen-001",
        )

    @pytest.mark.asyncio
    async def test_emit_generating_failure_does_not_break_response(self, mock_adapter, mock_storage):
        """If emit_generating raises, the service still returns successfully."""
        with patch(
            "service.evidencePackGenerationService.emit_generating",
            side_effect=RuntimeError("kafka down"),
        ), \
             patch(
            "service.evidencePackGenerationService.asyncio.create_task"
        ):
            result = await evidencePackGenerationService(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                generated_by=USER_SUB,
                requested_at=datetime.now(timezone.utc),
                db=mock_adapter,
                storage=mock_storage,
            )

        assert result["pack_id"] == PACK_ID
        assert result["status"] == "in_progress"

    @pytest.mark.asyncio
    async def test_emit_generated_called_on_success(self, mock_storage):
        """_generate_pack_content emits 'generated' after completing successfully."""
        mock_db = _make_db_for_full_generation()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ), \
             patch(
            "service.evidencePackGenerationService.emit_generated"
        ) as mock_emit:
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
                actor_context=MOCK_TOKEN_PAYLOAD,
                trace_id="trace-001",
                request_id="req-001",
            )

        mock_emit.assert_called_once_with(
            pack_id=PACK_ID,
            token_payload=MOCK_TOKEN_PAYLOAD,
            tenant_id=TENANT_ID,
            trace_id="trace-001",
            request_id="req-001",
        )

    @pytest.mark.asyncio
    async def test_emit_generated_failure_does_not_break_generation(self, mock_storage):
        """If emit_generated raises, generation still completes successfully."""
        mock_db = _make_db_for_full_generation()

        with patch(
            "service.evidencePackGenerationService.evidencePackValidationService",
            new_callable=AsyncMock,
            return_value={},
        ), \
             patch(
            "service.evidencePackGenerationService.emit_generated",
            side_effect=RuntimeError("kafka down"),
        ):
            # Should not raise
            await _generate_pack_content(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                control_set="SOC2",
                time_start=_TIME_START,
                time_end=_TIME_END,
                db=mock_db,
                storage=mock_storage,
                generation_start=0.0,
            )

        # Verify generation still completed (status updated to "generated")
        generated_update = next(
            (
                c for c in mock_db.update.call_args_list
                if c.kwargs.get("updates", {}).get("status") == "generated"
            ),
            None,
        )
        assert generated_update is not None
