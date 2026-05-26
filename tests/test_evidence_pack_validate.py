
"""Tests for POST /v1/evidence-packs/{pack_id}:validate and its service layer."""

from datetime import datetime, timezone
import uuid as _uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from schemas.evidence_packs import ValidateEvidencePackRequest
from service.evidencePackValidateService import (
    EvidencePackValidateService,
    EvidencePackValidationConflictError,
    EvidencePackValidationExecutionError,
    EvidencePackValidationNotFoundError,
)


VALID_PACK_ID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
INVALID_PACK_ID = "not-a-uuid"
ENDPOINT = "/v1/evidence-packs/{pack_id}:validate"
DEFAULT_HEADERS = {
    "x-trace-id": "550e8400-e29b-41d4-a716-446655440000",
    "x-request-id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
}


def _url(pack_id: str = VALID_PACK_ID) -> str:
    """Format the validate endpoint URL with a pack identifier."""
    return ENDPOINT.format(pack_id=pack_id)


def _make_pack_row(
    *,
    status: str = "generated",
    validation_status: str | None = "complete",
) -> dict:
    """Build a minimal evidence-pack row valid for endpoint orchestration tests."""
    return {
        "pack_id": _uuid.UUID(VALID_PACK_ID),
        "tenant_id": "tenant-001",
        "time_window_start": datetime(2025, 1, 1, tzinfo=timezone.utc),
        "time_window_end": datetime(2025, 3, 31, tzinfo=timezone.utc),
        "control_set": "SOC2",
        "status": status,
        "validation_status": validation_status,
        "generated_by": _uuid.uuid4(),
        "created_at": datetime(2025, 4, 1, tzinfo=timezone.utc),
    }


@pytest.fixture
def client():
    """Create a TestClient with auth and DB startup dependencies mocked."""
    with patch("app.main.fetch_realm_public_key"), \
         patch("app.main.validate_issuer", return_value=True), \
         patch("app.main.authorize_request", new_callable=AsyncMock), \
         patch("app.main.DatabaseService") as mock_db_cls:
        mock_db = MagicMock()
        mock_db.connect = AsyncMock()
        mock_db.disconnect = AsyncMock()
        mock_db_cls.return_value = mock_db

        from app.main import app, verify_token, verify_pack_tenant_access

        app.dependency_overrides[verify_token] = lambda: {"sub": "test-user", "tenant_id": "tenant-001", "iss": "https://keycloak.example.com/realms/tenant-001"}
        app.dependency_overrides[verify_pack_tenant_access] = lambda: None
        with TestClient(app) as test_client:
            yield test_client
        app.dependency_overrides.pop(verify_token, None)
        app.dependency_overrides.pop(verify_pack_tenant_access, None)


class TestValidateEndpointValidation:
    """Route-level validation for pack ID and request body."""

    def test_invalid_uuid_returns_400(self, client):
        response = client.post(_url(INVALID_PACK_ID), headers=DEFAULT_HEADERS)
        assert response.status_code == 400
        assert response.json()["error"] == "BAD_REQUEST"

    def test_invalid_body_returns_400(self, client):
        response = client.post(
            _url(),
            json={"unexpected": True},
            headers=DEFAULT_HEADERS,
        )
        assert response.status_code == 400


class TestValidateEndpointErrors:
    """Structured 404 and 409 responses for known validation failures."""

    def test_pack_not_found_returns_404(self, client):
        with patch(
            "app.main.EvidencePackValidateService.validate",
            new=AsyncMock(side_effect=EvidencePackValidationNotFoundError(VALID_PACK_ID)),
        ):
            response = client.post(_url(), headers=DEFAULT_HEADERS)

        assert response.status_code == 404
        body = response.json()
        assert body["error"] == "PACK_NOT_FOUND"
        assert "not found" in body["message"].lower()

    def test_invalid_validation_state_returns_409(self, client):
        with patch(
            "app.main.EvidencePackValidateService.validate",
            new=AsyncMock(
                side_effect=EvidencePackValidationConflictError(VALID_PACK_ID, "generating")
            ),
        ):
            response = client.post(_url(), headers=DEFAULT_HEADERS)

        assert response.status_code == 409
        body = response.json()
        assert body["error"] == "INVALID_VALIDATION_STATE"

    def test_execution_error_returns_500(self, client):
        with patch(
            "app.main.EvidencePackValidateService.validate",
            new=AsyncMock(side_effect=EvidencePackValidationExecutionError("boom")),
        ):
            response = client.post(_url(), headers=DEFAULT_HEADERS)

        assert response.status_code == 500
        assert response.json()["error"] == "INTERNAL_SERVER_ERROR"


class TestValidateEndpointSuccess:
    """Happy-path route assertions."""

    def test_success_returns_response_payload_and_headers(self, client):
        payload = {
            "pack_id": VALID_PACK_ID,
            "previous_validation_status": "complete_with_warnings",
            "new_validation_status": "incomplete",
            "validation_details": {
                "rules_evaluated": 5,
                "rules_passed": 3,
                "rules_warning": 0,
                "rules_failed": 2,
                "findings": [
                    {
                        "rule_id": "VAL003",
                        "severity": "ERROR",
                        "message": "Missing audit events",
                        "control_id": "AC-01",
                    }
                ],
            },
            "validated_at": "2026-04-06T12:00:00+00:00",
        }

        with patch(
            "app.main.EvidencePackValidateService.validate",
            new=AsyncMock(return_value=payload),
        ):
            response = client.post(_url(), headers=DEFAULT_HEADERS)

        assert response.status_code == 200
        body = response.json()
        assert body["pack_id"] == payload["pack_id"]
        assert body["previous_validation_status"] == payload["previous_validation_status"]
        assert body["new_validation_status"] == payload["new_validation_status"]
        assert body["validation_details"] == payload["validation_details"]
        assert datetime.fromisoformat(body["validated_at"].replace("Z", "+00:00")) == datetime.fromisoformat(
            payload["validated_at"]
        )
        assert response.headers["x-trace-id"] == DEFAULT_HEADERS["x-trace-id"]
        assert response.headers["x-request-id"] == DEFAULT_HEADERS["x-request-id"]


class TestEvidencePackValidateService:
    """Unit tests for the endpoint-facing validation orchestration service."""

    @pytest.mark.asyncio
    async def test_validate_loads_pack_and_returns_endpoint_shape(self):
        db = MagicMock()
        db.find = AsyncMock(return_value=[_make_pack_row(validation_status="complete_with_warnings")])
        db.update = AsyncMock(return_value=1)
        storage = MagicMock()

        with patch(
            "service.evidencePackValidateService.validation_engine.evidencePackValidationService",
            new=AsyncMock(
                return_value={
                    "validation_status": "incomplete",
                    "validation_details": {
                        "rules_evaluated": 5,
                        "rules_passed": 3,
                        "rules_warning": 0,
                        "rules_failed": 2,
                        "findings": [],
                    },
                    "completed_at": "2026-04-06T12:00:00+00:00",
                }
            ),
        ) as mock_validate:
            result = await EvidencePackValidateService(db, storage=storage).validate(
                VALID_PACK_ID,
                ValidateEvidencePackRequest(),
            )

        assert result == {
            "pack_id": VALID_PACK_ID,
            "previous_validation_status": "complete_with_warnings",
            "new_validation_status": "incomplete",
            "validation_details": {
                "rules_evaluated": 5,
                "rules_passed": 3,
                "rules_warning": 0,
                "rules_failed": 2,
                "findings": [],
            },
            "validated_at": "2026-04-06T12:00:00+00:00",
        }
        db.update.assert_awaited_once_with(
            table="evidence_packs",
            primary_key={"pack_id": _make_pack_row()["pack_id"]},
            updates={"status": "validating"},
        )
        mock_validate.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_validate_passes_strict_mode_to_validation_engine(self):
        db = MagicMock()
        db.find = AsyncMock(return_value=[_make_pack_row()])
        db.update = AsyncMock(return_value=1)
        storage = MagicMock()

        with patch(
            "service.evidencePackValidateService.validation_engine.evidencePackValidationService",
            new=AsyncMock(
                return_value={
                    "validation_status": "failed",
                    "validation_details": {
                        "rules_evaluated": 5,
                        "rules_passed": 4,
                        "rules_warning": 0,
                        "rules_failed": 1,
                        "findings": [],
                    },
                    "completed_at": "2026-04-06T12:00:00+00:00",
                }
            ),
        ) as mock_validate:
            await EvidencePackValidateService(db, storage=storage).validate(
                VALID_PACK_ID,
                ValidateEvidencePackRequest.model_validate(
                    {"options": {"strict_mode": True}}
                ),
            )

        assert mock_validate.await_args.kwargs["strict_mode"] is True

    @pytest.mark.asyncio
    async def test_validate_raises_not_found_for_missing_pack(self):
        db = MagicMock()
        db.find = AsyncMock(return_value=[])

        with pytest.raises(EvidencePackValidationNotFoundError):
            await EvidencePackValidateService(db, storage=MagicMock()).validate(VALID_PACK_ID)

    @pytest.mark.asyncio
    async def test_validate_raises_conflict_for_pack_not_ready_for_validation(self):
        db = MagicMock()
        db.find = AsyncMock(return_value=[_make_pack_row(status="generating")])

        with pytest.raises(EvidencePackValidationConflictError) as exc:
            await EvidencePackValidateService(db, storage=MagicMock()).validate(VALID_PACK_ID)

        assert exc.value.status == "generating"

    @pytest.mark.asyncio
    async def test_validate_raises_execution_error_for_invalid_pack_row(self):
        db = MagicMock()
        broken_row = _make_pack_row()
        broken_row.pop("control_set")
        db.find = AsyncMock(return_value=[broken_row])

        with pytest.raises(EvidencePackValidationExecutionError):
            await EvidencePackValidateService(db, storage=MagicMock()).validate(VALID_PACK_ID)

    @pytest.mark.asyncio
    async def test_validate_restores_previous_status_when_engine_fails(self):
        db = MagicMock()
        db.find = AsyncMock(return_value=[_make_pack_row(status="validated")])
        db.update = AsyncMock(return_value=1)

        with patch(
            "service.evidencePackValidateService.validation_engine.evidencePackValidationService",
            new=AsyncMock(side_effect=RuntimeError("validation boom")),
        ):
            with pytest.raises(RuntimeError, match="validation boom"):
                await EvidencePackValidateService(db, storage=MagicMock()).validate(VALID_PACK_ID)

        assert db.update.await_count == 2
        first_call = db.update.await_args_list[0].kwargs
        second_call = db.update.await_args_list[1].kwargs
        assert first_call["updates"] == {"status": "validating"}
        assert second_call["updates"] == {"status": "validated"}


# ===========================================================================
# Audit emit coverage for validation lifecycle events
# ===========================================================================

_VALIDATE_TOKEN = {
    "sub": "test-user",
    "tenant_id": "tenant-001",
    "iss": "https://keycloak.example.com/realms/tenant-001",
}

_VALIDATION_SUCCESS_RESULT = {
    "validation_status": "validated",
    "validation_details": {
        "rules_evaluated": 5,
        "rules_passed": 5,
        "rules_warning": 0,
        "rules_failed": 0,
        "findings": [],
    },
    "completed_at": "2026-04-06T12:00:00+00:00",
}


class TestValidateAuditEmits:
    """Verify emit_validating / emit_validation_outcome are invoked correctly."""

    @pytest.mark.asyncio
    async def test_emit_validating_called_before_engine(self):
        db = MagicMock()
        db.find = AsyncMock(return_value=[_make_pack_row()])
        db.update = AsyncMock(return_value=1)

        with patch(
            "service.evidencePackValidateService.validation_engine.evidencePackValidationService",
            new=AsyncMock(return_value=_VALIDATION_SUCCESS_RESULT),
        ), \
             patch(
            "service.evidencePackValidateService.emit_validating"
        ) as mock_emit:
            await EvidencePackValidateService(db, storage=MagicMock()).validate(
                VALID_PACK_ID,
                token_payload=_VALIDATE_TOKEN,
                trace_id="trace-v-001",
                request_id="req-v-001",
            )

        mock_emit.assert_called_once_with(
            pack_id=VALID_PACK_ID,
            token_payload=_VALIDATE_TOKEN,
            tenant_id="tenant-001",
            trace_id="trace-v-001",
            request_id="req-v-001",
        )

    @pytest.mark.asyncio
    async def test_emit_validation_outcome_called_after_engine(self):
        db = MagicMock()
        db.find = AsyncMock(return_value=[_make_pack_row()])
        db.update = AsyncMock(return_value=1)

        with patch(
            "service.evidencePackValidateService.validation_engine.evidencePackValidationService",
            new=AsyncMock(return_value=_VALIDATION_SUCCESS_RESULT),
        ), \
             patch(
            "service.evidencePackValidateService.emit_validation_outcome"
        ) as mock_emit:
            await EvidencePackValidateService(db, storage=MagicMock()).validate(
                VALID_PACK_ID,
                token_payload=_VALIDATE_TOKEN,
                trace_id="trace-v-001",
                request_id="req-v-001",
            )

        mock_emit.assert_called_once_with(
            pack_id=VALID_PACK_ID,
            validation_status="validated",
            token_payload=_VALIDATE_TOKEN,
            tenant_id="tenant-001",
            trace_id="trace-v-001",
            request_id="req-v-001",
        )

    @pytest.mark.asyncio
    async def test_emit_validating_failure_does_not_break_validate(self):
        """If emit_validating raises, validation still proceeds."""
        db = MagicMock()
        db.find = AsyncMock(return_value=[_make_pack_row()])
        db.update = AsyncMock(return_value=1)

        with patch(
            "service.evidencePackValidateService.validation_engine.evidencePackValidationService",
            new=AsyncMock(return_value=_VALIDATION_SUCCESS_RESULT),
        ), \
             patch(
            "service.evidencePackValidateService.emit_validating",
            side_effect=RuntimeError("kafka down"),
        ):
            result = await EvidencePackValidateService(db, storage=MagicMock()).validate(
                VALID_PACK_ID,
                token_payload=_VALIDATE_TOKEN,
                trace_id="trace-v-001",
                request_id="req-v-001",
            )

        assert result["new_validation_status"] == "validated"

    @pytest.mark.asyncio
    async def test_emit_validation_outcome_failure_does_not_break_response(self):
        """If emit_validation_outcome raises, the response is still returned."""
        db = MagicMock()
        db.find = AsyncMock(return_value=[_make_pack_row()])
        db.update = AsyncMock(return_value=1)

        with patch(
            "service.evidencePackValidateService.validation_engine.evidencePackValidationService",
            new=AsyncMock(return_value=_VALIDATION_SUCCESS_RESULT),
        ), \
             patch(
            "service.evidencePackValidateService.emit_validation_outcome",
            side_effect=RuntimeError("kafka down"),
        ):
            result = await EvidencePackValidateService(db, storage=MagicMock()).validate(
                VALID_PACK_ID,
                token_payload=_VALIDATE_TOKEN,
                trace_id="trace-v-001",
                request_id="req-v-001",
            )

        assert result["pack_id"] == VALID_PACK_ID
        assert result["new_validation_status"] == "validated"
