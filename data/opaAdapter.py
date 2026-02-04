import requests
import os
import shutil
import re
import logging
import json

logger = logging.getLogger(__name__)

def create_policy(config, asset_id, allowed_roles, allowed_users):
    try:
        roles_str = ', '.join([f'"{r}"' for r in allowed_roles]) if allowed_roles else ''
        users_str = ', '.join([f'"{u}"' for u in allowed_users]) if allowed_users else ''
        
        policy_content = f'''package assets.asset_{asset_id.replace("-", "_")}

default allow = false

allow if {{
    has_required_role
}}

allow if {{
    is_allowed_user
}}

has_required_role if {{
    some role in input.jwt.realm_access.roles
    role in [{roles_str}]
}}

is_allowed_user if {{
    input.jwt.preferred_username in [{users_str}]
}}
'''
        
        policy_path = f"policies/asset_{asset_id.replace('-', '_')}.rego"
        os.makedirs("policies", exist_ok=True)
        with open(policy_path, "w") as f:
            f.write(policy_content)
        
        opa_url = f"{config['opa']['url']}/v1/policies/assets/{asset_id.replace('-', '_')}"
        headers = {"Content-Type": "text/plain"}
        response = requests.put(opa_url, data=policy_content, headers=headers)
        logger.debug(f"OPA policy created: {asset_id}")
        return response.status_code == 200
    except Exception as e:
        logger.error(f"Failed to create OPA policy: {str(e)}")
        return None

def copy_policy(config, source_policy_id, target_asset_id):
    try:
        src = f"policies/asset_{source_policy_id.replace('-', '_')}.rego"
        dst = f"policies/asset_{target_asset_id.replace('-', '_')}.rego"
        if os.path.exists(src):
            shutil.copy(src, dst)
            with open(dst, 'r') as f:
                policy_content = f.read()
            policy_content = policy_content.replace(f"asset_{source_policy_id.replace('-', '_')}", f"asset_{target_asset_id.replace('-', '_')}")
            with open(dst, 'w') as f:
                f.write(policy_content)
            opa_url = f"{config['opa']['url']}/v1/policies/assets/{target_asset_id.replace('-', '_')}"
            requests.put(opa_url, data=policy_content, headers={"Content-Type": "text/plain"})
            logger.debug(f"Copied policy from {source_policy_id} to {target_asset_id}")
            return True
        return False
    except Exception as e:
        logger.error(f"Failed to copy policy: {str(e)}")
        return None

def delete_policy(config, asset_id):
    try:
        policy_path = f"policies/asset_{asset_id.replace('-', '_')}.rego"
        if os.path.exists(policy_path):
            os.remove(policy_path)
        opa_url = f"{config['opa']['url']}/v1/policies/assets/{asset_id.replace('-', '_')}"
        requests.delete(opa_url)
        logger.debug(f"Deleted OPA policy: {asset_id}")
        return True
    except Exception as e:
        logger.error(f"Failed to delete OPA policy: {str(e)}")
        return None

def check_policy(config, asset_id, jwt_payload):
    try:
        opa_url = f"{config['opa']['url']}/v1/data/assets/asset_{asset_id.replace('-', '_')}/allow"
        opa_input = {"input": {"jwt": jwt_payload}}
        response = requests.post(opa_url, json=opa_input)
        if response.status_code != 200:
            return False
        return response.json().get("result", False)
    except Exception as e:
        logger.error(f"Failed to check OPA policy: {str(e)}")
        return False

def list_policies(config):
    try:
        policies_dir = "policies"
        if not os.path.exists(policies_dir):
            return []
        return [f.replace(".rego", "").replace("asset_", "").replace("_", "-") for f in os.listdir(policies_dir) if f.endswith(".rego")]
    except Exception as e:
        logger.error(f"Failed to list policies: {str(e)}")
        return []

def get_policy_details(config, policy_id):
    try:
        policy_path = f"policies/asset_{policy_id.replace('-', '_')}.rego"
        if not os.path.exists(policy_path):
            return None
        with open(policy_path, 'r') as f:
            content = f.read()
        roles_match = re.search(r'role in \[([^\]]*)\]', content)
        users_match = re.search(r'preferred_username in \[([^\]]*)\]', content)
        roles = [r.strip().strip('"') for r in roles_match.group(1).split(',')] if roles_match and roles_match.group(1).strip() else []
        users = [u.strip().strip('"') for u in users_match.group(1).split(',')] if users_match and users_match.group(1).strip() else []
        return {"allowed_roles": roles, "allowed_users": users}
    except Exception as e:
        logger.error(f"Failed to get policy details: {str(e)}")
        return None

def evaluate_policy(policy_path, input_data):
    """Evaluate OPA policy with given input data."""
    try:
        from app.config import get_config
        config = get_config()
        
        # Use full policy path if it starts with /v1/data, otherwise build it
        if policy_path.startswith('/v1/data/'):
            opa_url = f"{config['opa']['url']}{policy_path}"
        else:
            opa_url = f"{config['opa']['url']}/v1/data/{policy_path.replace('/', '.')}"
        
        opa_input = {"input": input_data}
        
        logger.info(f"OPA Request URL: {opa_url}")
        logger.info(f"OPA Request Body: {json.dumps(opa_input, indent=2)}")
        
        response = requests.post(opa_url, json=opa_input)
        
        logger.info(f"OPA Response Status: {response.status_code}")
        logger.info(f"OPA Response Body: {response.text}")
        
        if response.status_code != 200:
            logger.error(f"OPA request failed: {response.status_code} - {response.text}")
            return None
        return response.json().get("result")
    except Exception as e:
        logger.error(f"Failed to evaluate OPA policy: {str(e)}")
        return None
