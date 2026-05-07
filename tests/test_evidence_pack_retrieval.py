
"""
Unit tests for POST /v1/evidence-packs:generate and GET /v1/evidence-packs/{pack_id}.

Coverage:
  - POST :generate — success (202), missing auth, invalid tenant, missing
    required headers, body validation errors, service errors.
  - GET  /{pack_id} — success (in-progress), success (completed), invalid UUID,
    pack not found, retrieval error, query-param variations.
"""
import uuid
import pytest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app, get_adapter, verify_token
from service.evidencePackGenerationService import EvidencePackGenerationError
from service.evidencePackRetrievalService import (
    EvidencePackNotFoundError,
    EvidencePackRetrievalError,
)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PACK_ID = "550e8400-e29b-41d4-a716-446655440000"
TENANT_ID = "tenant-abc"

MOCK_TOKEN_PAYLOAD = {
    "sub": "user-uuid-001",
    "preferred_username": "test.user",
    "iss": f"https://keycloak.example.com/realms/{TENANT_ID}",
}

TRACE_HEADERS = {
    "x-trace-id": "trace-test-001",
    "x-request-id": "req-test-001",
}

_VALID_GENERATE_BODY = {
    "control_set": "SOC2",
    "time_window": {
        "start": "2025-01-01T00:00:00Z",
        "end": "2025-03-31T23:59:59Z",
    },
}

_IN_PROGRESS_RESPONSE = {
    "pack_id": PACK_ID,
    "tenant_id": TENANT_ID,
    "control_set": "SOC2",
    "time_window": {
        "start": "2025-01-01T00:00:00+00:00",
        "end": "2025-03-31T23:59:59+00:00",
    },
    "status": "in_progress",
    "requested_by": "user-uuid-001",
    "requested_at": "2025-04-01T10:00:00+00:00",
    "estimated_completion_seconds": 120,
    "poll_url": f"/v1/evidence-packs/{PACK_ID}",
}

_COMPLETED_RESPONSE = {
    "pack_id": PACK_ID,
    "tenant_id": TENANT_ID,
    "control_set": "SOC2",
    "time_window": {
        "start": "2025-01-01T00:00:00+00:00",
        "end": "2025-03-31T23:59:59+00:00",
    },
    "status": "validated",
    "requested_by": "user-uuid-001",
    "requested_at": "2025-04-01T10:00:00+00:00",
    "completed_at": "2025-04-01T10:02:30+00:00",
    "summary": {
        "total_controls": 10,
        "controls_complete": 10,
        "controls_warning": 0,
        "controls_incomplete": 0,
    },
    "validation_status": "complete",
    "artifact_ref": None,
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_adapter():
    """Async mock database adapter."""
    adapter = MagicMock()
    adapter.find = AsyncMock(return_value=[])
    adapter.insert = AsyncMock(return_value=None)
    adapter.update = AsyncMock(return_value=None)
    return adapter


@pytest.fixture()
def authed_client(mock_adapter):
    """TestClient with auth and DB adapter dependencies overridden."""
    from app.main import verify_pack_tenant_access

    app.dependency_overrides[verify_token] = lambda: MOCK_TOKEN_PAYLOAD
    app.dependency_overrides[verify_pack_tenant_access] = lambda: None

    async def _get_adapter():
        return mock_adapter

    app.dependency_overrides[get_adapter] = _get_adapter

    mock_db = AsyncMock()
    with patch("app.main.DatabaseService", return_value=mock_db), \
         patch("app.main.authorize_request", new_callable=AsyncMock):
        with TestClient(app) as client:
            client.headers.update(TRACE_HEADERS)
            yield client

    app.dependency_overrides.pop(verify_token, None)
    app.dependency_overrides.pop(verify_pack_tenant_access, None)
    app.dependency_overrides.pop(get_adapter, None)


@pytest.fixture()
def unauthed_client():
    """TestClient where verify_token is NOT overridden (enforces real auth)."""
    mock_db = AsyncMock()
    with patch("app.main.DatabaseService", return_value=mock_db):
        with TestClient(app, raise_server_exceptions=False) as client:
            client.headers.update(TRACE_HEADERS)
            yield client


# ===========================================================================
# POST /v1/evidence-packs:generate
# ===========================================================================


class TestGenerateEvidencePackEndpoint:
    """Tests for POST /v1/evidence-packs:generate."""

    # --- success ---

    def test_returns_202_with_valid_request(self, authed_client):
        """A valid authenticated request returns HTTP 202 with in_progress payload."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_IN_PROGRESS_RESPONSE,
        ):
            response = authed_client.post(
                "/v1/evidence-packs:generate",
                json=_VALID_GENERATE_BODY,
            )

        assert response.status_code == 202
        data = response.json()
        assert data["status"] == "in_progress"
        assert "pack_id" in data
        assert "poll_url" in data

    def test_response_contains_expected_fields(self, authed_client):
        """The 202 response body contains all required top-level fields."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_IN_PROGRESS_RESPONSE,
        ):
            response = authed_client.post(
                "/v1/evidence-packs:generate",
                json=_VALID_GENERATE_BODY,
            )

        data = response.json()
        required_keys = {
            "pack_id", "tenant_id", "control_set", "time_window",
            "status", "requested_by", "requested_at",
            "estimated_completion_seconds", "poll_url",
        }
        assert required_keys.issubset(data.keys())

    def test_trace_headers_forwarded_in_response(self, authed_client):
        """x-trace-id and x-request-id are echoed back in the response headers."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_IN_PROGRESS_RESPONSE,
        ):
            response = authed_client.post(
                "/v1/evidence-packs:generate",
                json=_VALID_GENERATE_BODY,
            )

        assert response.headers.get("x-trace-id") == TRACE_HEADERS["x-trace-id"]
        assert response.headers.get("x-request-id") == TRACE_HEADERS["x-request-id"]

    def test_default_control_set_baseline(self, authed_client):
        """When control_set is omitted the default 'baseline' is used."""
        body_without_control_set = {
            "time_window": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-03-31T23:59:59Z",
            },
        }
        service_response = {**_IN_PROGRESS_RESPONSE, "control_set": "baseline"}

        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=service_response,
        ) as mock_svc:
            response = authed_client.post(
                "/v1/evidence-packs:generate",
                json=body_without_control_set,
            )

        assert response.status_code == 202
        # The service should have been called with control_set == "baseline"
        call_kwargs = mock_svc.call_args.kwargs
        assert call_kwargs["control_set"] == "baseline"

    def test_options_max_events_per_control_passed_to_service(self, authed_client):
        """max_events_per_control from options block is forwarded to the service."""
        body_with_options = {
            **_VALID_GENERATE_BODY,
            "options": {"max_events_per_control": 500},
        }

        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            return_value=_IN_PROGRESS_RESPONSE,
        ) as mock_svc:
            response = authed_client.post(
                "/v1/evidence-packs:generate",
                json=body_with_options,
            )

        assert response.status_code == 202
        call_kwargs = mock_svc.call_args.kwargs
        assert call_kwargs["max_events_per_control"] == 500

    # --- validation errors ---

    def test_returns_400_when_body_missing(self, authed_client):
        """A request without a body returns 400."""
        response = authed_client.post("/v1/evidence-packs:generate")
        assert response.status_code == 400

    def test_returns_202_when_body_has_no_tenant_id(self, authed_client):
        """tenant_id is no longer accepted in the request body; omitting it is correct."""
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
            return_value=_IN_PROGRESS_RESPONSE,
        ):
            response = authed_client.post("/v1/evidence-packs:generate", json=body)
        assert response.status_code == 202

    def test_returns_400_when_time_window_missing(self, authed_client):
        """time_window is required in the request body."""
        body = {"control_set": "SOC2"}
        response = authed_client.post("/v1/evidence-packs:generate", json=body)
        assert response.status_code == 400

    def test_returns_400_when_time_window_end_before_start(self, authed_client):
        """end must not be before start."""
        body = {
            "control_set": "SOC2",
            "time_window": {
                "start": "2025-03-31T00:00:00Z",
                "end": "2025-01-01T00:00:00Z",
            },
        }
        response = authed_client.post("/v1/evidence-packs:generate", json=body)
        assert response.status_code == 400

    # --- auth/header enforcement ---

    def test_returns_403_when_unauthenticated(self, unauthed_client):
        """Requests without a valid Bearer token are rejected with 403."""
        response = unauthed_client.post(
            "/v1/evidence-packs:generate",
            json=_VALID_GENERATE_BODY,
        )
        assert response.status_code in (401, 403)

    def test_returns_4xx_when_x_trace_id_missing(self, mock_adapter):
        """x-trace-id is a required header; its absence causes a 4xx response."""
        # Override auth but do NOT pre-set trace headers on the client so we can
        # omit x-trace-id entirely from the request.
        app.dependency_overrides[verify_token] = lambda: MOCK_TOKEN_PAYLOAD

        async def _get_adapter():
            return mock_adapter

        app.dependency_overrides[get_adapter] = _get_adapter

        with patch("app.main.DatabaseService", return_value=AsyncMock()):
            with TestClient(app, raise_server_exceptions=False) as client:
                with patch(
                    "app.main.evidencePackGenerationService",
                    new_callable=AsyncMock,
                    return_value=_IN_PROGRESS_RESPONSE,
                ):
                    # Only send x-request-id; deliberately omit x-trace-id.
                    response = client.post(
                        "/v1/evidence-packs:generate",
                        json=_VALID_GENERATE_BODY,
                        headers={"x-request-id": "req-001"},
                    )

        app.dependency_overrides.pop(verify_token, None)
        app.dependency_overrides.pop(get_adapter, None)

        assert response.status_code in (400, 400)

    # --- service/server errors ---

    def test_returns_500_on_generation_error(self, authed_client):
        """EvidencePackGenerationError is surfaced as HTTP 500."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            side_effect=EvidencePackGenerationError("storage failure"),
        ):
            response = authed_client.post(
                "/v1/evidence-packs:generate",
                json=_VALID_GENERATE_BODY,
            )

        assert response.status_code == 500
        assert "error" in response.json()

    def test_returns_500_on_unexpected_exception(self, authed_client):
        """Unhandled exceptions during generation are surfaced as HTTP 500."""
        with patch(
            "app.main.evidencePackGenerationService",
            new_callable=AsyncMock,
            side_effect=RuntimeError("unexpected crash"),
        ):
            response = authed_client.post(
                "/v1/evidence-packs:generate",
                json=_VALID_GENERATE_BODY,
            )

        assert response.status_code == 500

    def test_returns_401_when_tenant_unresolvable_from_token(self, mock_adapter):
        """If realm cannot be extracted from the JWT issuer, 401 is returned."""
        bad_token = {
            "sub": "user-001",
            "iss": "https://keycloak.example.com/no-realm-here",
        }
        app.dependency_overrides[verify_token] = lambda: bad_token

        async def _get_adapter():
            return mock_adapter

        app.dependency_overrides[get_adapter] = _get_adapter

        with patch("service.authorizationService.extract_realm_from_issuer", return_value="unknown"):
            # Prevent the external authorization check from short-circuiting the
            # request. We want the endpoint to reach the tenant-extraction code
            # path and return 401, so stub out authorize_request to a no-op.
            with patch("app.main.authorize_request", new_callable=AsyncMock):
                with patch("app.main.DatabaseService", return_value=AsyncMock()):
                    with TestClient(app) as client:
                        client.headers.update(TRACE_HEADERS)
                        response = client.post(
                            "/v1/evidence-packs:generate",
                            json=_VALID_GENERATE_BODY,
                        )

        app.dependency_overrides.pop(verify_token, None)
        app.dependency_overrides.pop(get_adapter, None)

        assert response.status_code == 401


# ===========================================================================
# GET /v1/evidence-packs/{pack_id}
# ===========================================================================


class TestGetEvidencePackEndpoint:
    """Tests for GET /v1/evidence-packs/{pack_id}."""

    # --- success (in-progress) ---

    def test_returns_200_for_in_progress_pack(self, authed_client):
        """A pack that is still generating returns 200 with status='in_progress'."""
        in_progress = {
            "pack_id": PACK_ID,
            "tenant_id": TENANT_ID,
            "status": "in_progress",
            "progress": {"controls_processed": 3, "total_controls": 10, "percentage": 30},
        }
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            return_value=in_progress,
        ):
            response = authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        assert response.status_code == 200
        assert response.json()["status"] == "in_progress"

    # --- success (completed) ---

    def test_returns_200_for_completed_pack(self, authed_client):
        """A completed pack returns 200 with the full response payload."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            return_value=_COMPLETED_RESPONSE,
        ):
            response = authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        assert response.status_code == 200
        data = response.json()
        assert data["pack_id"] == PACK_ID
        assert data["status"] == "validated"

    def test_response_contains_summary_for_completed_pack(self, authed_client):
        """Completed pack response includes a summary block."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            return_value=_COMPLETED_RESPONSE,
        ):
            response = authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        data = response.json()
        assert "summary" in data
        assert "total_controls" in data["summary"]

    def test_trace_headers_forwarded_in_response(self, authed_client):
        """x-trace-id is echoed back in the response headers."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            return_value=_COMPLETED_RESPONSE,
        ):
            response = authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        assert response.headers.get("x-trace-id") == TRACE_HEADERS["x-trace-id"]

    # --- query-parameter variations ---

    def test_include_items_false_passed_to_service(self, authed_client):
        """include_items=false is forwarded to evidencePackRetrievalService."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            return_value=_COMPLETED_RESPONSE,
        ) as mock_svc:
            authed_client.get(
                f"/v1/evidence-packs/{PACK_ID}",
                params={"include_items": "false"},
            )

        call_kwargs = mock_svc.call_args.kwargs
        assert call_kwargs["include_items"] is False

    def test_include_validation_details_true_passed_to_service(self, authed_client):
        """include_validation_details=true is forwarded to evidencePackRetrievalService."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            return_value=_COMPLETED_RESPONSE,
        ) as mock_svc:
            authed_client.get(
                f"/v1/evidence-packs/{PACK_ID}",
                params={"include_validation_details": "true"},
            )

        call_kwargs = mock_svc.call_args.kwargs
        assert call_kwargs["include_validation_details"] is True

    def test_default_params_include_items_true_validation_details_false(self, authed_client):
        """Default query params: include_items=True, include_validation_details=False."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            return_value=_COMPLETED_RESPONSE,
        ) as mock_svc:
            authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        call_kwargs = mock_svc.call_args.kwargs
        assert call_kwargs["include_items"] is True
        assert call_kwargs["include_validation_details"] is False

    # --- input validation ---

    def test_returns_400_for_invalid_pack_id(self, authed_client):
        """A non-UUID pack_id returns 400."""
        response = authed_client.get("/v1/evidence-packs/not-a-uuid")
        assert response.status_code == 400
        assert "error" in response.json()

    def test_returns_400_error_format_for_invalid_pack_id(self, authed_client):
        """The 400 error body follows the standard {error, message, timestamp} shape."""
        response = authed_client.get("/v1/evidence-packs/bad-id!!")
        data = response.json()
        assert data.get("error") == "BAD_REQUEST"
        assert "message" in data
        assert "timestamp" in data

    # --- not found ---

    def test_returns_404_when_pack_does_not_exist(self, authed_client):
        """EvidencePackNotFoundError is mapped to HTTP 404."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            side_effect=EvidencePackNotFoundError(PACK_ID),
        ):
            response = authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        assert response.status_code == 404
        data = response.json()
        assert data.get("error") == "NOT_FOUND"

    def test_returns_404_error_message_contains_pack_id(self, authed_client):
        """The 404 error message references the requested pack_id."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            side_effect=EvidencePackNotFoundError(PACK_ID),
        ):
            response = authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        assert PACK_ID in response.json().get("message", "")

    # --- service/server errors ---

    def test_returns_500_on_retrieval_error(self, authed_client):
        """EvidencePackRetrievalError is surfaced as HTTP 500."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            side_effect=EvidencePackRetrievalError("db timeout"),
        ):
            response = authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        assert response.status_code == 500

    def test_returns_500_on_unexpected_exception(self, authed_client):
        """Unhandled exceptions during retrieval are surfaced as HTTP 500."""
        with patch(
            "app.main.evidencePackRetrievalService",
            new_callable=AsyncMock,
            side_effect=RuntimeError("unexpected crash"),
        ):
            response = authed_client.get(f"/v1/evidence-packs/{PACK_ID}")

        assert response.status_code == 500

    # --- auth enforcement ---

    def test_returns_4xx_when_unauthenticated(self, unauthed_client):
        """Requests without a valid Bearer token are rejected."""
        response = unauthed_client.get(f"/v1/evidence-packs/{PACK_ID}")
        assert response.status_code in (401, 403)


# ===========================================================================
# Service-layer unit tests (evidencePackGenerationService)
# ===========================================================================


class TestEvidencePackGenerationServiceUnit:
    """Low-level tests for evidencePackGenerationService function."""

    @pytest.mark.asyncio
    async def test_returns_in_progress_response_immediately(self):
        """Service returns in_progress dict without waiting for generation."""
        from service.evidencePackGenerationService import evidencePackGenerationService

        mock_db = AsyncMock()
        mock_storage = MagicMock()
        mock_storage.zipUploadStreaming = MagicMock()
        mock_storage.listFilesInZip = MagicMock()

        with patch("service.evidencePackGenerationService._create_evidence_pack_row", new_callable=AsyncMock):
            with patch("asyncio.create_task"):
                result = await evidencePackGenerationService(
                    pack_id=PACK_ID,
                    tenant_id=TENANT_ID,
                    x_trace_id="",
                    x_request_id="",
                    control_set="SOC2",
                    time_start=datetime(2025, 1, 1, tzinfo=timezone.utc),
                    time_end=datetime(2025, 3, 31, tzinfo=timezone.utc),
                    generated_by="user-001",
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        assert result["status"] == "in_progress"
        assert result["pack_id"] == PACK_ID
        assert result["poll_url"] == f"/v1/evidence-packs/{PACK_ID}"

    @pytest.mark.asyncio
    async def test_raises_type_error_if_storage_missing_methods(self):
        """TypeError is raised when storage adapter lacks required methods."""
        from service.evidencePackGenerationService import evidencePackGenerationService

        mock_db = AsyncMock()
        bad_storage = MagicMock(spec=[])  # no attributes at all

        with pytest.raises(TypeError, match="zipUploadStreaming"):
            await evidencePackGenerationService(
                pack_id=PACK_ID,
                tenant_id=TENANT_ID,
                x_trace_id="",
                x_request_id="",
                control_set="SOC2",
                time_start=datetime(2025, 1, 1, tzinfo=timezone.utc),
                time_end=datetime(2025, 3, 31, tzinfo=timezone.utc),
                generated_by="user-001",
                requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                db=mock_db,
                storage=bad_storage,
            )

    @pytest.mark.asyncio
    async def test_db_insert_called_once_for_new_pack(self):
        """_create_evidence_pack_row is invoked exactly once."""
        from service.evidencePackGenerationService import evidencePackGenerationService

        mock_db = AsyncMock()
        mock_storage = MagicMock()
        mock_storage.zipUploadStreaming = MagicMock()
        mock_storage.listFilesInZip = MagicMock()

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
                    time_start=datetime(2025, 1, 1, tzinfo=timezone.utc),
                    time_end=datetime(2025, 3, 31, tzinfo=timezone.utc),
                    generated_by="user-001",
                    requested_at=datetime(2025, 4, 1, tzinfo=timezone.utc),
                    db=mock_db,
                    storage=mock_storage,
                )

        mock_create.assert_awaited_once()


# ===========================================================================
# Service-layer unit tests (evidencePackRetrievalService)
# ===========================================================================


class TestEvidencePackRetrievalServiceUnit:
    """Low-level tests for evidencePackRetrievalService function."""

    @pytest.mark.asyncio
    async def test_raises_not_found_when_db_returns_empty(self):
        """EvidencePackNotFoundError raised when DB find returns no rows."""
        from service.evidencePackRetrievalService import evidencePackRetrievalService

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])

        with pytest.raises(EvidencePackNotFoundError):
            await evidencePackRetrievalService(
                pack_id=PACK_ID,
                include_items=True,
                include_validation_details=False,
                db=mock_db,
                trace_id="trace-x",
                request_id="req-x",
            )

    @pytest.mark.asyncio
    async def test_raises_retrieval_error_on_db_exception(self):
        """EvidencePackRetrievalError raised when DB raises DatabaseServiceError."""
        from service.evidencePackRetrievalService import evidencePackRetrievalService
        from service.databaseService import DatabaseServiceError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(side_effect=DatabaseServiceError("connection lost"))

        with pytest.raises(EvidencePackRetrievalError):
            await evidencePackRetrievalService(
                pack_id=PACK_ID,
                include_items=True,
                include_validation_details=False,
                db=mock_db,
                trace_id="trace-x",
                request_id="req-x",
            )

    @pytest.mark.asyncio
    async def test_returns_in_progress_for_generating_status(self):
        """A pack with status 'generating' yields an in-progress response."""
        from service.evidencePackRetrievalService import evidencePackRetrievalService
        import uuid as _uuid

        pack_row = {
            "pack_id": _uuid.UUID(PACK_ID),
            "tenant_id": TENANT_ID,
            "control_set": "SOC2",
            "status": "generating",
            "time_window_start": datetime(2025, 1, 1, tzinfo=timezone.utc),
            "time_window_end": datetime(2025, 3, 31, tzinfo=timezone.utc),
            "generated_by": _uuid.UUID("00000000-0000-0000-0000-000000000001"),
            "created_at": datetime(2025, 4, 1, tzinfo=timezone.utc),
            "total_controls": 10,
        }

        mock_db = AsyncMock()
        # First call: fetch the pack row; second call: fetch items for progress.
        mock_db.find = AsyncMock(side_effect=[[pack_row], []])

        result = await evidencePackRetrievalService(
            pack_id=PACK_ID,
            include_items=True,
            include_validation_details=False,
            db=mock_db,
            trace_id="trace-x",
            request_id="req-x",
        )

        assert result["status"] == "in_progress"
        assert "progress" in result

    @pytest.mark.asyncio
    async def test_returns_completed_response_for_validated_status(self):
        """A pack with status 'validated' triggers _build_completed_response."""
        from service.evidencePackRetrievalService import evidencePackRetrievalService
        import uuid as _uuid

        pack_row = {
            "pack_id": _uuid.UUID(PACK_ID),
            "tenant_id": TENANT_ID,
            "control_set": "SOC2",
            "status": "validated",
            "time_window_start": datetime(2025, 1, 1, tzinfo=timezone.utc),
            "time_window_end": datetime(2025, 3, 31, tzinfo=timezone.utc),
            "generated_by": _uuid.UUID("00000000-0000-0000-0000-000000000001"),
            "created_at": datetime(2025, 4, 1, tzinfo=timezone.utc),
            "validated_at": datetime(2025, 4, 1, 10, 2, tzinfo=timezone.utc),
            "total_controls": 10,
            "controls_with_evidence": 10,
            "controls_missing_evidence": 0,
            "validation_status": "complete",
            "validation_details": {},
            "artifact_refs": {},
        }

        mock_db = AsyncMock()
        # pack lookup + items fetch (include_items=False → items not fetched)
        mock_db.find = AsyncMock(return_value=[pack_row])

        with patch("service.evidencePackRetrievalService.S3StorageAdapter") as MockS3:
            mock_s3 = MockS3.return_value
            mock_s3.get_presigned_url.return_value = None

            with patch("service.evidencePackRetrievalService.get_config", return_value={"aws": {"s3": {}}}):
                result = await evidencePackRetrievalService(
                    pack_id=PACK_ID,
                    include_items=False,
                    include_validation_details=False,
                    db=mock_db,
                    trace_id="trace-x",
                    request_id="req-x",
                )

        assert result["status"] == "validated"
        assert "summary" in result

    @pytest.mark.asyncio
    async def test_raises_retrieval_error_for_invalid_uuid(self):
        """Passing a non-UUID pack_id raises EvidencePackRetrievalError."""
        from service.evidencePackRetrievalService import evidencePackRetrievalService

        mock_db = AsyncMock()

        with pytest.raises(EvidencePackRetrievalError):
            await evidencePackRetrievalService(
                pack_id="not-a-uuid",
                include_items=True,
                include_validation_details=False,
                db=mock_db,
                trace_id="trace-x",
                request_id="req-x",
            )


# ===========================================================================
# _to_iso helper unit tests
# ===========================================================================


class TestToIso:
    """Direct unit tests for the _to_iso helper in evidencePackRetrievalService."""

    def test_none_returns_none(self):
        """None input returns None without raising."""
        from service.evidencePackRetrievalService import _to_iso

        assert _to_iso(None) is None

    def test_aware_datetime_returns_iso_string(self):
        """A timezone-aware datetime is converted to an ISO-8601 string."""
        from service.evidencePackRetrievalService import _to_iso

        dt = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        result = _to_iso(dt)
        assert "2025-01-01" in result

    def test_naive_datetime_gets_utc_tzinfo(self):
        """A naive datetime (no tzinfo) is treated as UTC and returned as ISO-8601."""
        from service.evidencePackRetrievalService import _to_iso

        naive = datetime(2025, 6, 15, 8, 30, 0)  # no tzinfo
        result = _to_iso(naive)
        assert result is not None
        assert "+00:00" in result or "Z" in result

    def test_string_value_returned_as_is(self):
        """A plain string passes through unchanged."""
        from service.evidencePackRetrievalService import _to_iso

        result = _to_iso("2025-01-01T00:00:00")
        assert result == "2025-01-01T00:00:00"

    def test_integer_value_converted_to_string(self):
        """A non-datetime, non-None value is coerced to str."""
        from service.evidencePackRetrievalService import _to_iso

        result = _to_iso(12345)
        assert result == "12345"


# ===========================================================================
# _build_evidence_item helper unit tests
# ===========================================================================


class TestBuildEvidenceItem:
    """Direct unit tests for _build_evidence_item."""

    def test_audit_events_item_includes_summary(self):
        """An audit_events item populates audit_events_summary correctly."""
        from service.evidencePackRetrievalService import _build_evidence_item
        import uuid as _uuid

        item = {
            "item_id": _uuid.UUID("00000000-0000-0000-0000-000000000001"),
            "control_id": _uuid.UUID("00000000-0000-0000-0000-000000000002"),
            "evidence_type": "audit_events",
            "audit_event_query": {"pattern": "auth.*", "filter": {"action": "deny"}},
            "audit_event_count": 42,
            "item_status": "collected",
        }
        result = _build_evidence_item(item, "Access Control")

        assert result["control_title"] == "Access Control"
        assert result["audit_events_summary"]["total_count"] == 42
        assert result["audit_events_summary"]["pattern"] == "auth.*"
        assert result["status"] == "collected"

    def test_non_audit_events_item_has_empty_summary(self):
        """A non-audit_events evidence type yields an empty audit_events_summary."""
        from service.evidencePackRetrievalService import _build_evidence_item

        item = {
            "item_id": "id-001",
            "control_id": "ctrl-001",
            "evidence_type": "document",
            "item_status": "pending",
        }
        result = _build_evidence_item(item, None)

        assert result["audit_events_summary"] == {}
        assert result["control_title"] is None

    def test_item_id_and_control_id_coerced_to_string(self):
        """item_id and control_id are always returned as strings."""
        from service.evidencePackRetrievalService import _build_evidence_item
        import uuid as _uuid

        uid = _uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        item = {
            "item_id": uid,
            "control_id": uid,
            "evidence_type": "audit_events",
            "audit_event_count": 0,
            "item_status": "collected",
        }
        result = _build_evidence_item(item, "Title")

        assert isinstance(result["item_id"], str)
        assert isinstance(result["control_id"], str)

    def test_missing_audit_event_query_defaults_gracefully(self):
        """When audit_event_query is absent, summary fields fall back to defaults."""
        from service.evidencePackRetrievalService import _build_evidence_item

        item = {
            "item_id": "id-002",
            "control_id": "ctrl-002",
            "evidence_type": "audit_events",
            "audit_event_query": None,
            "audit_event_count": 5,
            "item_status": "collected",
        }
        result = _build_evidence_item(item, "Title")

        assert result["audit_events_summary"]["total_count"] == 5
        assert result["audit_events_summary"]["pattern"] is None


# ===========================================================================
# _fetch_evidence_items helper unit tests
# ===========================================================================


class TestFetchEvidenceItems:
    """Direct unit tests for _fetch_evidence_items."""

    @pytest.mark.asyncio
    async def test_returns_empty_list_when_no_items(self):
        """An empty evidence_pack_items result returns an empty list."""
        from service.evidencePackRetrievalService import _fetch_evidence_items

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])

        result = await _fetch_evidence_items(PACK_ID, mock_db)
        assert result == []

    @pytest.mark.asyncio
    async def test_returns_empty_list_on_db_error(self):
        """A DatabaseServiceError on items lookup returns an empty list (no raise)."""
        from service.evidencePackRetrievalService import _fetch_evidence_items
        from service.databaseService import DatabaseServiceError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(side_effect=DatabaseServiceError("connection lost"))

        result = await _fetch_evidence_items(PACK_ID, mock_db)
        assert result == []

    @pytest.mark.asyncio
    async def test_returns_items_enriched_with_control_titles(self):
        """Items are enriched with the control title fetched from the controls table."""
        from service.evidencePackRetrievalService import _fetch_evidence_items
        import uuid as _uuid

        ctrl_id = _uuid.uuid4()
        item = {
            "item_id": _uuid.uuid4(),
            "control_id": ctrl_id,
            "evidence_type": "audit_events",
            "audit_event_query": {"pattern": "auth.*", "filter": {}},
            "audit_event_count": 3,
            "item_status": "collected",
        }
        control = {"control_id": ctrl_id, "title": "CC6.1 Logical Access"}

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(side_effect=[[item], [control]])

        result = await _fetch_evidence_items(PACK_ID, mock_db)

        assert len(result) == 1
        assert result[0]["control_title"] == "CC6.1 Logical Access"

    @pytest.mark.asyncio
    async def test_handles_control_title_fetch_failure_gracefully(self):
        """A DatabaseServiceError on the controls lookup is swallowed; items are returned."""
        from service.evidencePackRetrievalService import _fetch_evidence_items
        from service.databaseService import DatabaseServiceError
        import uuid as _uuid

        item = {
            "item_id": _uuid.uuid4(),
            "control_id": _uuid.uuid4(),
            "evidence_type": "audit_events",
            "audit_event_query": {},
            "audit_event_count": 0,
            "item_status": "collected",
        }
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(
            side_effect=[[item], DatabaseServiceError("controls table unavailable")]
        )

        result = await _fetch_evidence_items(PACK_ID, mock_db)

        assert len(result) == 1
        assert result[0]["control_title"] is None


# ===========================================================================
# _build_in_progress_response direct tests
# ===========================================================================


class TestBuildInProgressResponse:
    """Direct unit tests for _build_in_progress_response."""

    @pytest.mark.asyncio
    async def test_controls_processed_falls_back_to_zero_on_db_error(self):
        """A DatabaseServiceError on items lookup falls back to controls_processed=0."""
        from service.evidencePackRetrievalService import _build_in_progress_response
        from service.databaseService import DatabaseServiceError
        import uuid as _uuid

        pack = {
            "pack_id": _uuid.UUID(PACK_ID),
            "tenant_id": TENANT_ID,
            "control_set": "SOC2",
            "total_controls": 0,
            "time_window_start": datetime(2025, 1, 1, tzinfo=timezone.utc),
            "time_window_end": datetime(2025, 3, 31, tzinfo=timezone.utc),
            "generated_by": None,
            "created_at": datetime(2025, 4, 1, tzinfo=timezone.utc),
        }
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(side_effect=DatabaseServiceError("db error"))

        result = await _build_in_progress_response(pack, PACK_ID, mock_db)

        assert result["progress"]["controls_processed"] == 0
        assert result["status"] == "in_progress"

    @pytest.mark.asyncio
    async def test_percentage_calculated_when_total_controls_positive(self):
        """percentage is rounded correctly when total_controls > 0."""
        from service.evidencePackRetrievalService import _build_in_progress_response
        import uuid as _uuid

        pack = {
            "pack_id": _uuid.UUID(PACK_ID),
            "tenant_id": TENANT_ID,
            "control_set": "SOC2",
            "total_controls": 10,
            "time_window_start": datetime(2025, 1, 1, tzinfo=timezone.utc),
            "time_window_end": datetime(2025, 3, 31, tzinfo=timezone.utc),
            "generated_by": _uuid.UUID("00000000-0000-0000-0000-000000000001"),
            "created_at": datetime(2025, 4, 1, tzinfo=timezone.utc),
        }
        # Return 5 items to simulate 50% progress
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[{}, {}, {}, {}, {}])

        result = await _build_in_progress_response(pack, PACK_ID, mock_db)

        assert result["progress"]["percentage"] == 50
        assert result["progress"]["total_controls"] == 10


# ===========================================================================
# _build_completed_response direct tests
# ===========================================================================


class TestBuildCompletedResponse:
    """Direct unit tests for _build_completed_response (covers include_* branches)."""

    def _make_completed_pack(self) -> dict:
        import uuid as _uuid

        return {
            "pack_id": _uuid.UUID(PACK_ID),
            "tenant_id": TENANT_ID,
            "control_set": "SOC2",
            "status": "validated",
            "time_window_start": datetime(2025, 1, 1, tzinfo=timezone.utc),
            "time_window_end": datetime(2025, 3, 31, tzinfo=timezone.utc),
            "generated_by": _uuid.UUID("00000000-0000-0000-0000-000000000001"),
            "created_at": datetime(2025, 4, 1, tzinfo=timezone.utc),
            "validated_at": datetime(2025, 4, 1, 10, tzinfo=timezone.utc),
            "total_controls": 5,
            "controls_with_evidence": 5,
            "controls_missing_evidence": 0,
            "validation_status": "complete",
            "validation_details": {"findings": [{"severity": "WARNING", "code": "W001"}]},
            "artifact_refs": {"artifact_uri": "s3://bucket/pack.zip"},
        }

    @pytest.mark.asyncio
    async def test_includes_validation_details_when_flag_true(self):
        """validation_details is included in the response when include_validation_details=True."""
        from service.evidencePackRetrievalService import _build_completed_response

        mock_db = AsyncMock()
        result = await _build_completed_response(
            pack=self._make_completed_pack(),
            pack_id=PACK_ID,
            include_items=False,
            include_validation_details=True,
            db=mock_db,
        )

        assert "validation_details" in result
        assert result["validation_details"] == {"findings": [{"severity": "WARNING", "code": "W001"}]}

    @pytest.mark.asyncio
    async def test_excludes_validation_details_when_flag_false(self):
        """validation_details is absent when include_validation_details=False."""
        from service.evidencePackRetrievalService import _build_completed_response

        mock_db = AsyncMock()
        result = await _build_completed_response(
            pack=self._make_completed_pack(),
            pack_id=PACK_ID,
            include_items=False,
            include_validation_details=False,
            db=mock_db,
        )

        assert "validation_details" not in result

    @pytest.mark.asyncio
    async def test_includes_evidence_items_when_flag_true(self):
        """evidence_items is included in the response when include_items=True."""
        from service.evidencePackRetrievalService import _build_completed_response
        import uuid as _uuid

        item = {
            "item_id": _uuid.uuid4(),
            "control_id": _uuid.uuid4(),
            "evidence_type": "audit_events",
            "audit_event_query": {},
            "audit_event_count": 2,
            "item_status": "collected",
        }
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(side_effect=[[item], []])  # items, then controls

        result = await _build_completed_response(
            pack=self._make_completed_pack(),
            pack_id=PACK_ID,
            include_items=True,
            include_validation_details=False,
            db=mock_db,
        )

        assert "evidence_items" in result
        assert isinstance(result["evidence_items"], list)

    @pytest.mark.asyncio
    async def test_controls_warning_count_derived_from_findings(self):
        """controls_warning in summary is counted from WARNING-severity findings."""
        from service.evidencePackRetrievalService import _build_completed_response

        mock_db = AsyncMock()
        result = await _build_completed_response(
            pack=self._make_completed_pack(),
            pack_id=PACK_ID,
            include_items=False,
            include_validation_details=False,
            db=mock_db,
        )

        assert result["summary"]["controls_warning"] == 1
