import requests
import logging
import json

logger = logging.getLogger(__name__)

def evaluate_policy(policy_path, input_data):
    """Evaluate OPA policy with given input data."""
    try:
        from config.config import get_config
        config = get_config()
        
        # Use full policy path if it starts with /v1/data, otherwise build it
        if policy_path.startswith('/v1/data/'):
            opa_url = f"{config['opa']['url']}{policy_path}"
        else:
            opa_url = f"{config['opa']['url']}/v1/data/{policy_path.replace('/', '.')}"
        
        opa_input = {"input": input_data}

        headers = {"Content-Type": "application/json"}
        opa_token = config.get('opa', {}).get('token', '')
        if opa_token:
            headers["Authorization"] = f"Bearer {opa_token}"

        logger.info(f"OPA Request URL: {opa_url}")
        logger.info(f"OPA Request Body: {json.dumps(opa_input, indent=2)}")

        response = requests.post(opa_url, json=opa_input, headers=headers)

        logger.info(f"OPA Response Status: {response.status_code}")
        logger.info(f"OPA Response Body: {response.text}")

        if response.status_code == 401:
            logger.error(f"OPA authentication failed: {response.status_code} - {response.text}")
            return None
        if response.status_code == 403:
            logger.error(f"OPA authorization denied: {response.status_code} - {response.text}")
            return None
        if response.status_code != 200:
            logger.error(f"OPA request failed: {response.status_code} - {response.text}")
            return None
        return response.json().get("result")
    except Exception as e:
        logger.error(f"Failed to evaluate OPA policy: {str(e)}")
        return None
