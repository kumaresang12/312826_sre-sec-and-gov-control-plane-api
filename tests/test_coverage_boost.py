"""
Additional simple tests to increase coverage to 90%
"""
import pytest
from unittest.mock import patch


class TestAdditionalCoverage:
    """Simple tests to improve coverage."""
    
    def test_extract_realm_exception_handling(self):
        """Test extract_realm_from_issuer handles exceptions."""
        from service.authorizationService import extract_realm_from_issuer
        
        # Test with None causes exception
        result = extract_realm_from_issuer(None)
        assert result == "unknown"
    
    def test_load_jwt_mapper_exception_handling(self):
        """Test load_jwt_mapper handles exceptions."""
        with patch('service.authorizationService.get_jwt_mapper') as mock:
            mock.side_effect = Exception("Error loading mapper")
            
            from service.authorizationService import load_jwt_mapper
            result = load_jwt_mapper()
            
            assert result is None
    
    def test_extract_claim_value_exception_handling(self):
        """Test extract_claim_value handles exceptions."""
        from service.authorizationService import extract_claim_value
        
        # Test with None payload
        result = extract_claim_value(None, "some.path")
        assert result is None
