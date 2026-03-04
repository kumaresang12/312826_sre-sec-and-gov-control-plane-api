"""
Tests for data.keycloakAdapter module.
"""
import pytest
from unittest.mock import patch, MagicMock


class TestKeycloakAdapter:
    """Test suite for Keycloak adapter module."""
    
    def test_fetch_realm_public_key_success(self):
        """Test fetching Keycloak public key for a specific realm."""
        with patch('requests.get') as mock_get:
            mock_response = MagicMock()
            mock_response.json.return_value = {"public_key": "TEST_KEY_DATA"}
            mock_response.raise_for_status = MagicMock()
            mock_get.return_value = mock_response
            
            from data.keycloakAdapter import fetch_realm_public_key
            result = fetch_realm_public_key('tenant_a')
            
            assert "BEGIN PUBLIC KEY" in result
            assert "TEST_KEY_DATA" in result
            assert "END PUBLIC KEY" in result
    
    def test_fetch_realm_public_key_calls_correct_url(self):
        """Test that fetch_realm_public_key constructs the correct Keycloak URL."""
        with patch('requests.get') as mock_get, \
             patch('data.keycloakAdapter.get_config') as mock_config:
            
            mock_config.return_value = {
                'keycloak': {'url': 'https://keycloak.example.com'}
            }
            
            mock_response = MagicMock()
            mock_response.json.return_value = {"public_key": "KEY"}
            mock_response.raise_for_status = MagicMock()
            mock_get.return_value = mock_response
            
            from data.keycloakAdapter import fetch_realm_public_key
            fetch_realm_public_key('my-realm')
            
            mock_get.assert_called_once_with('https://keycloak.example.com/realms/my-realm')
    
    def test_fetch_realm_public_key_http_error(self):
        """Test fetch_realm_public_key raises on HTTP error."""
        with patch('requests.get') as mock_get:
            mock_response = MagicMock()
            mock_response.raise_for_status.side_effect = Exception("404 Not Found")
            mock_get.return_value = mock_response
            
            from data.keycloakAdapter import fetch_realm_public_key
            
            with pytest.raises(Exception, match="404 Not Found"):
                fetch_realm_public_key('nonexistent-realm')
    
    def test_fetch_realm_public_key_connection_error(self):
        """Test fetch_realm_public_key raises on connection error."""
        with patch('requests.get') as mock_get:
            mock_get.side_effect = Exception("Connection refused")
            
            from data.keycloakAdapter import fetch_realm_public_key
            
            with pytest.raises(Exception, match="Connection refused"):
                fetch_realm_public_key('tenant_a')
