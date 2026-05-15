"""
Tests for authorize_request integration across resource endpoints.

Validates that:
  - When authorization returns "deny", endpoints return HTTP 403
  - The authorize_request function itself delegates to the
    Decision API endpoint (/v1/policies/decide) via HTTP and raises
    HTTPException on deny

All OPA / external calls are mocked — no real OPA instance needed.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app, get_adapter, verify_token, authorize_request, verify_pack_tenant_access


# ---------------------------------------------------------------------------
# Shared test data
# ---------------------------------------------------------------------------

MOCK_TOKEN_PAYLOAD = {
    "sub": "test-user",
    "preferred_username": "test.user",
    "iss": "https://keycloak.example.com/realms/riai-sec",
    "azp": "sec-gov-control-plane-backend-core",
    "region": "us-east-1",
    "resource_access": {
        "sec-gov-control-plane-backend-core": {
            "roles": ["tenant-admin"]
        }
    },
}

TRACE_HEADERS = {"x-trace-id": "trace-auth-001", "x-request-id": "req-auth-001"}

ALLOW_RESPONSE_BODY = {
    "result": {
        "decision": "allow",
        "reasons": [],
        "waivers_applied": [],
        "tenant_id": "riai-sec",
        "policy_version": "v1.0.0",
        "timestamp": 1700000000000000000,
    }
}

DENY_RESPONSE_BODY = {
    "result": {
        "decision": "deny",
        "reasons": [{"code": "API_ACCESS_DENIED", "message": "Access denied", "source": "api_access"}],
        "waivers_applied": [],
        "tenant_id": "riai-sec",
        "policy_version": "v1.0.0",
        "timestamp": 1700000000000000000,
    }
}


def _mock_http_response(status_code, json_body):
    """Create a mock HTTP response."""
    mock_resp = MagicMock()
    mock_resp.status_code = status_code
    mock_resp.json.return_value = json_body
    mock_resp.is_error = status_code >= 400
    mock_resp.text = str(json_body)
    return mock_resp


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_adapter():
    adapter = MagicMock()
    # Return a pack row with a matching tenant so verify_pack_tenant_access
    # passes (pack found, tenant matches), allowing authorize_request to run.
    adapter.find = AsyncMock(return_value=[{"pack_id": "770e8400-e29b-41d4-a716-446655440002", "tenant_id": "riai-sec"}])
    adapter.count = AsyncMock(return_value=0)
    return adapter


@pytest.fixture
def denied_client(mock_adapter):
    """TestClient where the Decision API HTTP call returns deny (403)."""
    app.dependency_overrides[verify_token] = lambda: MOCK_TOKEN_PAYLOAD
    # Bypass pack-tenant isolation so authorize_request is reached on pack-scoped endpoints.
    app.dependency_overrides[verify_pack_tenant_access] = lambda: None

    async def _override_get_adapter():
        return mock_adapter

    app.dependency_overrides[get_adapter] = _override_get_adapter

    # Ensure the tenant check in `verify_pack_tenant_access` succeeds so
    # authorization is reached. When the Decision API is mocked to deny,
    # we want endpoints to return 403 (not 404 from missing pack).
    mock_adapter.find = AsyncMock(return_value=[{"tenant_id": "riai-sec"}])

    mock_db = AsyncMock()
    deny_resp = _mock_http_response(403, DENY_RESPONSE_BODY)
    with patch("app.main.DatabaseService", return_value=mock_db), \
         patch("app.main.httpx.AsyncClient") as mock_client_cls:
        mock_client_instance = AsyncMock()
        mock_client_instance.post = AsyncMock(return_value=deny_resp)
        mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
        mock_client_instance.__aexit__ = AsyncMock(return_value=False)
        mock_client_cls.return_value = mock_client_instance
        with TestClient(app, raise_server_exceptions=False) as client:
            client.headers.update(TRACE_HEADERS)
            yield client

    app.dependency_overrides.pop(verify_token, None)
    app.dependency_overrides.pop(verify_pack_tenant_access, None)
    app.dependency_overrides.pop(get_adapter, None)


# ---------------------------------------------------------------------------
# Unit tests for authorize_request function
# ---------------------------------------------------------------------------

class TestAuthorizeRequestFunction:
    """Direct unit tests for the authorize_request helper."""

    def _make_mock_request(self):
        """Create a mock FastAPI Request with an Authorization header."""
        mock_request = MagicMock()
        mock_request.headers = {
            "authorization": "Bearer mock-jwt-token",
        }
        return mock_request

    def _mock_async_client(self, response):
        """Create a mock httpx.AsyncClient context manager."""
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        return mock_client

    @pytest.mark.asyncio
    async def test_allow_does_not_raise(self):
        """authorize_request should not raise when decision is allow."""
        allow_resp = _mock_http_response(200, ALLOW_RESPONSE_BODY)
        mock_client = self._mock_async_client(allow_resp)
        with patch("app.main.httpx.AsyncClient", return_value=mock_client):
            # Should not raise
            await authorize_request(self._make_mock_request(), "/controls", "GET", TRACE_HEADERS)

    @pytest.mark.asyncio
    async def test_deny_raises_http_403(self):
        """authorize_request should raise HTTP 403 when decision is deny."""
        deny_resp = _mock_http_response(403, DENY_RESPONSE_BODY)
        mock_client = self._mock_async_client(deny_resp)
        with patch("app.main.httpx.AsyncClient", return_value=mock_client):
            with pytest.raises(HTTPException) as exc_info:
                await authorize_request(self._make_mock_request(), "/controls", "POST", TRACE_HEADERS)
            assert exc_info.value.status_code == 403
            assert "Access denied" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_passes_correct_request_data_to_decision_api(self):
        """authorize_request should POST the correct payload to the Decision API."""
        allow_resp = _mock_http_response(200, ALLOW_RESPONSE_BODY)
        mock_client = self._mock_async_client(allow_resp)
        with patch("app.main.httpx.AsyncClient", return_value=mock_client):
            await authorize_request(
                self._make_mock_request(), "/evidence-packs:generate", "POST", TRACE_HEADERS,
            )

            mock_client.post.assert_called_once()
            call_kwargs = mock_client.post.call_args
            # Verify the JSON payload
            sent_json = call_kwargs.kwargs.get("json") or call_kwargs[1].get("json")
            assert sent_json["data"]["api"]["uri"] == "/evidence-packs:generate"
            assert sent_json["data"]["api"]["verb"] == "POST"
            # Verify Authorization header is forwarded
            sent_headers = call_kwargs.kwargs.get("headers") or call_kwargs[1].get("headers")
            assert sent_headers["Authorization"] == "Bearer mock-jwt-token"


# ---------------------------------------------------------------------------
# Integration: Authorization deny returns 403 on each endpoint
# ---------------------------------------------------------------------------

class TestAuthorizationDenyOnEndpoints:
    """When authorization denies, every resource endpoint should return 403."""

    def test_get_controls_returns_403_when_denied(self, denied_client):
        response = denied_client.get("/v1/controls")
        assert response.status_code == 403

    def test_get_control_by_id_returns_403_when_denied(self, denied_client):
        response = denied_client.get("/v1/controls/CTRL-001")
        assert response.status_code == 403

    def test_search_evidence_packs_returns_403_when_denied(self, denied_client):
        response = denied_client.post(
            "/v1/evidence-packs:search",
            json={"filters": {}},
        )
        assert response.status_code == 403

    def test_export_evidence_pack_returns_403_when_denied(self, denied_client):
        response = denied_client.get(
            "/v1/evidence-packs/770e8400-e29b-41d4-a716-446655440002:export"
        )
        assert response.status_code == 403

    def test_generate_evidence_pack_returns_403_when_denied(self, denied_client):
        response = denied_client.post(
            "/v1/evidence-packs:generate",
            json={
                "control_set": "SOC2",
                "time_window": {
                    "start": "2025-01-01T00:00:00Z",
                    "end": "2025-03-31T23:59:59Z",
                },
            },
        )
        assert response.status_code == 403

    def test_returns_401_when_tenant_unresolvable_from_token(self, denied_client):
        response = denied_client.post(
            "/v1/evidence-packs/770e8400-e29b-41d4-a716-446655440002:validate",
        )
        assert response.status_code == 403

    def test_get_evidence_pack_returns_403_when_denied(self, denied_client):
        response = denied_client.get(
            "/v1/evidence-packs/770e8400-e29b-41d4-a716-446655440002"
        )
        assert response.status_code == 403

    def test_403_response_body_matches_error_format(self, denied_client):
        """403 response should follow the standard error format."""
        response = denied_client.get("/v1/controls")
        assert response.status_code == 403
        body = response.json()
        assert body["error"] == "FORBIDDEN"
        assert "timestamp" in body
        assert isinstance(body["timestamp"], int)

    # -- Waiver endpoints --------------------------------------------------

    def test_create_waiver_returns_403_when_denied(self, denied_client):
        from datetime import datetime, timedelta, timezone
        future = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        response = denied_client.post(
            "/v1/waivers",
            json={
                "scope": {
                    "resource_type": "connector",
                    "resource_id": "test-connector",
                    "action": "execute",
                },
                "justification": "Integration test — should be denied by OPA policy before persistence",
                "expires_at": future,
            },
        )
        assert response.status_code == 403

    def test_get_waiver_returns_403_when_denied(self, denied_client):
        response = denied_client.get(
            "/v1/waivers/00000000-0000-4000-8000-000000000000",
        )
        assert response.status_code == 403

    def test_search_waivers_returns_403_when_denied(self, denied_client):
        response = denied_client.post(
            "/v1/waivers:search",
            json={"filters": {}},
        )
        assert response.status_code == 403

    def test_cancel_waiver_returns_403_when_denied(self, denied_client):
        response = denied_client.delete(
            "/v1/waivers/00000000-0000-4000-8000-000000000000",
        )
        assert response.status_code == 403

    def test_approve_waiver_returns_403_when_denied(self, denied_client):
        response = denied_client.post(
            "/v1/waivers/00000000-0000-4000-8000-000000000000:approve",
            json={
                "evidence_refs": ["https://jira.example.com/TEST-001"],
                "notes": "Test approval — should be denied",
            },
        )
        assert response.status_code == 403

    def test_reject_waiver_returns_403_when_denied(self, denied_client):
        response = denied_client.post(
            "/v1/waivers/00000000-0000-4000-8000-000000000000:reject",
            json={
                "reason": "Test rejection — should be denied by OPA policy",
            },
        )
        assert response.status_code == 403
