import requests
import logging

from config.config import get_config

logger = logging.getLogger(__name__)


def fetch_realm_public_key(realm: str) -> str:
    """
    Fetch Keycloak public key for a specific realm.
    
    Args:
        realm: The realm name
        
    Returns:
        PEM-formatted public key string
    """
    config = get_config()
    url = f"{config['keycloak']['url']}/realms/{realm}"
    response = requests.get(url)
    response.raise_for_status()
    public_key = response.json()["public_key"]
    return f"-----BEGIN PUBLIC KEY-----\n{public_key}\n-----END PUBLIC KEY-----"
