"""
Tests for data.opaAdapter module.
"""
import pytest
from unittest.mock import patch, MagicMock


class TestOpaAdapter:
    """Test suite for OPA adapter module."""
    
    def test_evaluate_policy_success(self):
        """Test evaluating OPA policy successfully."""
        with patch('requests.post') as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.text = '{"result": {"decision": "allow"}}'
            mock_response.json.return_value = {
                "result": {
                    "decision": "allow",
                    "reasons": []
                }
            }
            mock_post.return_value = mock_response
            
            from data.opaAdapter import evaluate_policy
            
            input_data = {
                "tenant_id": "test",
                "identity": {"user_id": "user1", "roles": ["admin"]}
            }
            result = evaluate_policy("/v1/data/authz/decision", input_data)
            
            assert result is not None
            assert result["decision"] == "allow"
    
    def test_evaluate_policy_with_path_conversion(self):
        """Test evaluating OPA policy with path conversion."""
        with patch('requests.post') as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.text = '{"result": {"decision": "allow"}}'
            mock_response.json.return_value = {
                "result": {"decision": "allow"}
            }
            mock_post.return_value = mock_response
            
            from data.opaAdapter import evaluate_policy
            
            input_data = {"tenant_id": "test"}
            result = evaluate_policy("authz/decision", input_data)
            
            assert result is not None
    
    def test_evaluate_policy_failure(self):
        """Test evaluating OPA policy with error response."""
        with patch('requests.post') as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 500
            mock_response.text = "Internal Server Error"
            mock_post.return_value = mock_response
            
            from data.opaAdapter import evaluate_policy
            
            input_data = {"tenant_id": "test"}
            result = evaluate_policy("/v1/data/authz/decision", input_data)
            
            assert result is None
    
    def test_evaluate_policy_exception(self):
        """Test evaluating OPA policy with exception."""
        with patch('requests.post') as mock_post:
            mock_post.side_effect = Exception("Connection error")
            
            from data.opaAdapter import evaluate_policy
            
            input_data = {"tenant_id": "test"}
            result = evaluate_policy("/v1/data/authz/decision", input_data)
            
            assert result is None
