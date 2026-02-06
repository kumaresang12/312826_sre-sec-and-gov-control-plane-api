"""
Tests for data.opaAdapter module.
"""
import os
import pytest
from unittest.mock import patch, MagicMock, mock_open


class TestOpaAdapter:
    """Test suite for OPA adapter module."""
    
    def test_create_policy_success(self):
        """Test creating OPA policy successfully."""
        with patch('requests.put') as mock_put, \
             patch('builtins.open', mock_open()) as mock_file, \
             patch('os.makedirs'):
            
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_put.return_value = mock_response
            
            from data.opaAdapter import create_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = create_policy(config, "asset-123", ["admin"], ["user1"])
            
            assert result is True
            mock_put.assert_called_once()
    
    def test_create_policy_failure(self):
        """Test creating OPA policy with failure."""
        with patch('requests.put') as mock_put, \
             patch('builtins.open', mock_open()) as mock_file, \
             patch('os.makedirs'):
            
            mock_response = MagicMock()
            mock_response.status_code = 500
            mock_put.return_value = mock_response
            
            from data.opaAdapter import create_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = create_policy(config, "asset-123", ["admin"], ["user1"])
            
            assert result is False
    
    def test_create_policy_exception(self):
        """Test creating OPA policy with exception."""
        with patch('requests.put') as mock_put:
            mock_put.side_effect = Exception("Connection error")
            
            from data.opaAdapter import create_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = create_policy(config, "asset-123", ["admin"], ["user1"])
            
            assert result is None
    
    def test_copy_policy_success(self):
        """Test copying OPA policy successfully."""
        with patch('os.path.exists') as mock_exists, \
             patch('shutil.copy') as mock_copy, \
             patch('builtins.open', mock_open(read_data="package assets.asset_src\n\ndefault allow = false")) as mock_file, \
             patch('requests.put') as mock_put:
            
            mock_exists.return_value = True
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_put.return_value = mock_response
            
            from data.opaAdapter import copy_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = copy_policy(config, "src-policy", "target-123")
            
            assert result is True
    
    def test_copy_policy_source_not_found(self):
        """Test copying OPA policy when source doesn't exist."""
        with patch('os.path.exists') as mock_exists:
            mock_exists.return_value = False
            
            from data.opaAdapter import copy_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = copy_policy(config, "src-policy", "target-123")
            
            assert result is False
    
    def test_copy_policy_exception(self):
        """Test copying OPA policy with exception."""
        with patch('os.path.exists') as mock_exists:
            mock_exists.side_effect = Exception("File system error")
            
            from data.opaAdapter import copy_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = copy_policy(config, "src-policy", "target-123")
            
            assert result is None
    
    def test_delete_policy_success(self):
        """Test deleting OPA policy successfully."""
        with patch('os.path.exists') as mock_exists, \
             patch('os.remove') as mock_remove, \
             patch('requests.delete') as mock_delete:
            
            mock_exists.return_value = True
            
            from data.opaAdapter import delete_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = delete_policy(config, "asset-123")
            
            assert result is True
            mock_remove.assert_called_once()
            mock_delete.assert_called_once()
    
    def test_delete_policy_file_not_found(self):
        """Test deleting OPA policy when file doesn't exist."""
        with patch('os.path.exists') as mock_exists, \
             patch('requests.delete') as mock_delete:
            
            mock_exists.return_value = False
            
            from data.opaAdapter import delete_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = delete_policy(config, "asset-123")
            
            assert result is True
            mock_delete.assert_called_once()
    
    def test_delete_policy_exception(self):
        """Test deleting OPA policy with exception."""
        with patch('os.path.exists') as mock_exists:
            mock_exists.side_effect = Exception("File system error")
            
            from data.opaAdapter import delete_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = delete_policy(config, "asset-123")
            
            assert result is None
    
    def test_check_policy_allowed(self):
        """Test checking OPA policy - access allowed."""
        with patch('requests.post') as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"result": True}
            mock_post.return_value = mock_response
            
            from data.opaAdapter import check_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            jwt_payload = {"preferred_username": "user1", "realm_access": {"roles": ["admin"]}}
            result = check_policy(config, "asset-123", jwt_payload)
            
            assert result is True
    
    def test_check_policy_denied(self):
        """Test checking OPA policy - access denied."""
        with patch('requests.post') as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"result": False}
            mock_post.return_value = mock_response
            
            from data.opaAdapter import check_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            jwt_payload = {"preferred_username": "user1", "realm_access": {"roles": ["user"]}}
            result = check_policy(config, "asset-123", jwt_payload)
            
            assert result is False
    
    def test_check_policy_error(self):
        """Test checking OPA policy with error response."""
        with patch('requests.post') as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 500
            mock_post.return_value = mock_response
            
            from data.opaAdapter import check_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            jwt_payload = {"preferred_username": "user1"}
            result = check_policy(config, "asset-123", jwt_payload)
            
            assert result is False
    
    def test_check_policy_exception(self):
        """Test checking OPA policy with exception."""
        with patch('requests.post') as mock_post:
            mock_post.side_effect = Exception("Connection error")
            
            from data.opaAdapter import check_policy
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            jwt_payload = {"preferred_username": "user1"}
            result = check_policy(config, "asset-123", jwt_payload)
            
            assert result is False
    
    def test_list_policies_success(self):
        """Test listing OPA policies successfully."""
        with patch('os.path.exists') as mock_exists, \
             patch('os.listdir') as mock_listdir:
            
            mock_exists.return_value = True
            mock_listdir.return_value = ["asset_123.rego", "asset_456.rego"]
            
            from data.opaAdapter import list_policies
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = list_policies(config)
            
            assert len(result) == 2
            assert "123" in result
            assert "456" in result
    
    def test_list_policies_no_directory(self):
        """Test listing OPA policies when directory doesn't exist."""
        with patch('os.path.exists') as mock_exists:
            mock_exists.return_value = False
            
            from data.opaAdapter import list_policies
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = list_policies(config)
            
            assert result == []
    
    def test_list_policies_exception(self):
        """Test listing OPA policies with exception."""
        with patch('os.path.exists') as mock_exists:
            mock_exists.side_effect = Exception("File system error")
            
            from data.opaAdapter import list_policies
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = list_policies(config)
            
            assert result == []
    
    def test_get_policy_details_success(self):
        """Test getting policy details successfully."""
        policy_content = '''package assets.asset_123

default allow = false

has_required_role if {
    some role in input.jwt.realm_access.roles
    role in ["admin", "editor"]
}

is_allowed_user if {
    input.jwt.preferred_username in ["user1", "user2"]
}
'''
        with patch('os.path.exists') as mock_exists, \
             patch('builtins.open', mock_open(read_data=policy_content)):
            
            mock_exists.return_value = True
            
            from data.opaAdapter import get_policy_details
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = get_policy_details(config, "123")
            
            assert result is not None
            assert "allowed_roles" in result
            assert "allowed_users" in result
            assert "admin" in result["allowed_roles"]
            assert "user1" in result["allowed_users"]
    
    def test_get_policy_details_not_found(self):
        """Test getting policy details when policy doesn't exist."""
        with patch('os.path.exists') as mock_exists:
            mock_exists.return_value = False
            
            from data.opaAdapter import get_policy_details
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = get_policy_details(config, "123")
            
            assert result is None
    
    def test_get_policy_details_exception(self):
        """Test getting policy details with exception."""
        with patch('os.path.exists') as mock_exists:
            mock_exists.side_effect = Exception("File system error")
            
            from data.opaAdapter import get_policy_details
            
            config = {
                'opa': {'url': 'http://opa:8181'}
            }
            result = get_policy_details(config, "123")
            
            assert result is None
    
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
