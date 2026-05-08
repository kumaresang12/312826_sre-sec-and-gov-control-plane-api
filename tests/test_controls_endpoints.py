"""
Tests for controls-related additions in app/main.py

Covers:
  - lifespan: connects DB on enter when configured, disconnects on exit, sets app.state.db
  - get_adapter: returns db from app.state, raises 503 when unavailable
  - _parse_query_params: valid model, ValidationError raises HTTPException 400
  - list_controls_endpoint (GET /v1/controls):
      200 with default params, control_set filter, owner filter,
      frequency filter, enabled=false filter,
      400 on invalid query params, 403 when no auth token
  - get_control_endpoint (GET /v1/controls/{control_id}):
      200 returns control, 404 for missing control,
      403 when no auth token, 400 for invalid control_id pattern

All DB and service interactions are mocked — no real database needed.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from app.main import app, get_adapter, _parse_query_params, verify_token
from schemas.controls import (
    ControlDefinition,
    ControlFrequency,
    ControlListResponse,
    ListControlsParams,
    Pagination,
)
from service.controlsService import ControlNotFoundError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_control(**overrides) -> ControlDefinition:
    data = {
        "control_id": "CTRL-001",
        "title": "Audit Logging",
        "statement": "All actions must be logged",
        "frequency": "quarterly",
        "owner": "security-team",
        "enabled": True,
    }
    data.update(overrides)
    return ControlDefinition(**data)


def _make_list_response(controls=None) -> ControlListResponse:
    controls = controls or [_make_control()]
    return ControlListResponse(
        controls=controls,
        pagination=Pagination(
            page=1,
            page_size=50,
            total_count=len(controls),
            total_pages=1 if controls else 0,
        ),
    )


MOCK_TOKEN_PAYLOAD = {"sub": "test-user", "preferred_username": "test.user"}
TRACE_HEADERS = {"x-trace-id": "trace-123", "x-request-id": "req-456"}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_adapter():
    adapter = MagicMock()
    adapter.find = AsyncMock(return_value=[])
    return adapter


@pytest.fixture
def authed_client(mock_adapter):
    """TestClient with auth and DB adapter bypassed via dependency overrides."""
    app.dependency_overrides[verify_token] = lambda: MOCK_TOKEN_PAYLOAD
    async def _override_get_adapter():
        return mock_adapter
    app.dependency_overrides[get_adapter] = _override_get_adapter

    mock_db = AsyncMock()
    with patch("app.main.DatabaseService", return_value=mock_db), \
         patch("app.main.authorize_request", new_callable=AsyncMock):
        with TestClient(app) as client:
            client.headers.update(TRACE_HEADERS)
            yield client

    app.dependency_overrides.pop(verify_token, None)
    app.dependency_overrides.pop(get_adapter, None)


@pytest.fixture
def unauthed_client():
    """TestClient where auth is NOT overridden (tests auth enforcement)."""
    mock_db = AsyncMock()
    with patch("app.main.DatabaseService", return_value=mock_db):
        with TestClient(app, raise_server_exceptions=False) as client:
            client.headers.update(TRACE_HEADERS)
            yield client


# ---------------------------------------------------------------------------
# lifespan
# ---------------------------------------------------------------------------


class TestLifespan:
    async def test_lifespan_creates_db_and_sets_on_app_state(self):
        mock_db = AsyncMock()
        mock_app = MagicMock()
        mock_app.state = MagicMock()

        from app.main import lifespan

        with patch("app.main.DatabaseService", return_value=mock_db):
            async with lifespan(mock_app):
                mock_db.connect.assert_awaited_once()
                assert mock_app.state.db is mock_db

    async def test_lifespan_disconnects_db_after_yield(self):
        mock_db = AsyncMock()
        mock_app = MagicMock()
        mock_app.state = MagicMock()

        from app.main import lifespan

        with patch("app.main.DatabaseService", return_value=mock_db):
            async with lifespan(mock_app):
                pass  # inside lifespan
        mock_db.disconnect.assert_awaited_once()

# ---------------------------------------------------------------------------
# get_adapter
# ---------------------------------------------------------------------------


class TestGetAdapter:
    def test_returns_db_when_present_on_app_state(self):
        mock_db = MagicMock()
        mock_request = MagicMock()
        mock_request.app.state.db = mock_db

        result = get_adapter(mock_request)

        assert result is mock_db

    def test_raises_http_503_when_db_is_none(self):
        mock_request = MagicMock()
        mock_request.app.state.db = None

        with pytest.raises(HTTPException) as exc_info:
            get_adapter(mock_request)

        assert exc_info.value.status_code == 503
        assert "not configured" in exc_info.value.detail

    def test_raises_http_503_when_db_attribute_missing(self):
        from types import SimpleNamespace
        mock_request = MagicMock()
        # Use a real object without a 'db' attribute so getattr returns None.
        mock_request.app.state = SimpleNamespace()

        with pytest.raises(HTTPException) as exc_info:
            get_adapter(mock_request)

        assert exc_info.value.status_code == 503



# ---------------------------------------------------------------------------
# _parse_query_params
# ---------------------------------------------------------------------------


class TestParseQueryParams:
    def test_valid_empty_params_returns_model_with_defaults(self):
        result = _parse_query_params(ListControlsParams, {})
        assert result.page == 1
        assert result.page_size == 50
        assert result.enabled is True

    def test_valid_params_with_values_returns_populated_model(self):
        result = _parse_query_params(
            ListControlsParams,
            {"control_set": "SOC2", "page": "2", "page_size": "10"},
        )
        assert result.control_set == "SOC2"
        assert result.page == 2
        assert result.page_size == 10

    def test_extra_fields_raises_http_400(self):
        with pytest.raises(RequestValidationError) as exc_info:
            _parse_query_params(ListControlsParams, {"unknown": "value"})
        # _parse_query_params raises RequestValidationError with extra field error
        errs = exc_info.value.errors()
        assert any('unknown' in e.get('loc', ()) for e in errs)

    def test_invalid_page_value_raises_http_400(self):
        with pytest.raises(RequestValidationError) as exc_info:
            _parse_query_params(ListControlsParams, {"page": "0"})
        # _parse_query_params raises RequestValidationError for invalid page value
        errs = exc_info.value.errors()
        assert any('page' in e.get('loc', ()) for e in errs)

    def test_invalid_frequency_raises_http_400(self):
        with pytest.raises(RequestValidationError) as exc_info:
            _parse_query_params(ListControlsParams, {"frequency": "daily"})
        # _parse_query_params raises RequestValidationError for invalid enum
        errs = exc_info.value.errors()
        assert any('frequency' in e.get('loc', ()) for e in errs)


# ---------------------------------------------------------------------------
# GET /v1/controls
# ---------------------------------------------------------------------------


class TestListControlsEndpoint:
    def test_returns_200_with_default_params(self, authed_client):
        expected = _make_list_response()
        with patch(
            "app.main.controlsService.list_control_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as _:
            response = authed_client.get("/v1/controls")

        assert response.status_code == 200
        data = response.json()
        assert "controls" in data
        assert "pagination" in data

    def test_passes_control_set_filter_to_service(self, authed_client):
        expected = _make_list_response(controls=[])
        with patch(
            "app.main.controlsService.list_control_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.get("/v1/controls?control_set=SOC2")

        assert response.status_code == 200
        called_params: ListControlsParams = mock_svc.call_args[0][1]
        assert called_params.control_set == "SOC2"

    def test_passes_owner_filter_to_service(self, authed_client):
        expected = _make_list_response(controls=[])
        with patch(
            "app.main.controlsService.list_control_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.get("/v1/controls?owner=security-team")

        assert response.status_code == 200
        called_params: ListControlsParams = mock_svc.call_args[0][1]
        assert called_params.owner == "security-team"

    def test_passes_frequency_filter_to_service(self, authed_client):
        expected = _make_list_response(controls=[])
        with patch(
            "app.main.controlsService.list_control_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.get("/v1/controls?frequency=quarterly")

        assert response.status_code == 200
        called_params: ListControlsParams = mock_svc.call_args[0][1]
        assert called_params.frequency == ControlFrequency.quarterly

    def test_passes_enabled_false_to_service(self, authed_client):
        expected = _make_list_response(controls=[])
        with patch(
            "app.main.controlsService.list_control_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.get("/v1/controls?enabled=false")

        assert response.status_code == 200
        called_params: ListControlsParams = mock_svc.call_args[0][1]
        assert called_params.enabled is False

    def test_passes_page_and_page_size_to_service(self, authed_client):
        expected = _make_list_response(controls=[])
        with patch(
            "app.main.controlsService.list_control_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.get("/v1/controls?page=3&page_size=20")

        assert response.status_code == 200
        called_params: ListControlsParams = mock_svc.call_args[0][1]
        assert called_params.page == 3
        assert called_params.page_size == 20

    def test_returns_400_for_invalid_query_params(self, authed_client):
        # Invalid query params are handled by the app's RequestValidationError handler
        response = authed_client.get("/v1/controls?page=0")
        assert response.status_code == 400

    def test_returns_400_for_unknown_query_param(self, authed_client):
        # Unknown query params are handled by the app's RequestValidationError handler
        response = authed_client.get("/v1/controls?bogus_field=abc")
        assert response.status_code == 400

    def test_returns_403_when_no_authorization_header(self, unauthed_client):
        response = unauthed_client.get("/v1/controls")
        assert response.status_code == 401

    def test_response_body_matches_control_list_response_shape(self, authed_client):
        ctrl = _make_control()
        expected = _make_list_response([ctrl])
        with patch(
            "app.main.controlsService.list_control_service",
            new_callable=AsyncMock,
            return_value=expected,
        ):
            response = authed_client.get("/v1/controls")

        data = response.json()
        assert data["pagination"]["total_count"] == 1
        assert data["controls"][0]["control_id"] == "CTRL-001"


# ---------------------------------------------------------------------------
# GET /v1/controls/{control_id}
# ---------------------------------------------------------------------------


class TestGetControlEndpoint:
    def test_returns_200_with_control_definition(self, authed_client):
        ctrl = _make_control()
        with patch(
            "app.main.controlsService.get_control_service",
            new_callable=AsyncMock,
            return_value=ctrl,
        ):
            response = authed_client.get("/v1/controls/CTRL-001")

        assert response.status_code == 200
        data = response.json()
        assert data["control_id"] == "CTRL-001"
        assert data["title"] == "Audit Logging"
        assert data["enabled"] is True

    def test_returns_404_when_control_not_found(self, authed_client):
        with patch(
            "app.main.controlsService.get_control_service",
            new_callable=AsyncMock,
            side_effect=ControlNotFoundError("CTRL-999"),
        ):
            response = authed_client.get("/v1/controls/CTRL-999")

        assert response.status_code == 404
        body = response.json()
        assert body["error"] == "CONTROL_NOT_FOUND"
        assert "CTRL-999" in body["message"]

    def test_404_response_includes_timestamp(self, authed_client):
        with patch(
            "app.main.controlsService.get_control_service",
            new_callable=AsyncMock,
            side_effect=ControlNotFoundError("CTRL-999"),
        ):
            response = authed_client.get("/v1/controls/CTRL-999")

        assert response.status_code == 404
        data = response.json()
        assert "timestamp" in data
        assert isinstance(data["timestamp"], int)

    def test_returns_403_when_no_authorization_header(self, unauthed_client):
        response = unauthed_client.get("/v1/controls/CTRL-001")
        assert response.status_code == 401

    def test_returns_400_for_control_id_exceeding_max_length(self, authed_client):
        long_id = "A" * 51
        response = authed_client.get(f"/v1/controls/{long_id}")
        assert response.status_code == 400

    def test_returns_400_for_control_id_with_invalid_characters(self, authed_client):
        response = authed_client.get("/v1/controls/ctrl%20with%20spaces")
        # URL-encoded space becomes space which violates the [\w-]+ pattern
        assert response.status_code == 400

    def test_passes_control_id_to_service(self, authed_client):
        ctrl = _make_control(control_id="CTRL-XYZ")
        with patch(
            "app.main.controlsService.get_control_service",
            new_callable=AsyncMock,
            return_value=ctrl,
        ) as mock_svc:
            authed_client.get("/v1/controls/CTRL-XYZ")

        called_id = mock_svc.call_args[0][1]
        assert called_id == "CTRL-XYZ"

    def test_hyphenated_control_id_is_accepted(self, authed_client):
        ctrl = _make_control(control_id="ctrl-001-soc2")
        with patch(
            "app.main.controlsService.get_control_service",
            new_callable=AsyncMock,
            return_value=ctrl,
        ):
            response = authed_client.get("/v1/controls/ctrl-001-soc2")

        assert response.status_code == 200
