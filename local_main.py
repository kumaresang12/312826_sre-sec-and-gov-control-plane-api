"""
Local development entry point
Run with: python local_main.py
Or with auto-reload: uvicorn local_main:app --reload --port 8003
"""
import os

# Set local development environment variables
os.environ.setdefault("LOG_LEVEL", "DEBUG")
os.environ.setdefault("KEYCLOAK_URL", "https://reinventionai-sandbox.accenture.com/keycloak")
os.environ.setdefault("KEYCLOAK_REALM", "riai-poc")
os.environ.setdefault("OPA_URL", "http://localhost:8181")  # Use port-forwarded OPA
os.environ.setdefault("OPA_AUTHZ_POLICY", "/v1/data/authz/v1/decision/decision")
os.environ.setdefault("OPA_POLICY_VERSION", "v1.0.0")
os.environ.setdefault("CORS_ORIGINS", '["http://localhost:3000", "http://127.0.0.1:3000"]')
os.environ.setdefault("ENABLE_SECURITY_HEADERS", "true")

from app.main import app

if __name__ == "__main__":
    import uvicorn
    print("=" * 60)
    print("Starting Decision API in LOCAL DEVELOPMENT mode")
    print("=" * 60)
    print(f"OPA URL: {os.environ.get('OPA_URL')}")
    print(f"Keycloak: {os.environ.get('KEYCLOAK_URL')}")
    print(f"Log Level: {os.environ.get('LOG_LEVEL')}")
    print("=" * 60)
    print("\nMake sure OPA port-forward is running:")
    print("  kubectl port-forward service/opa 8181:8181 -n opa")
    print("=" * 60)
    print("\nStarting server on http://0.0.0.0:8003")
    print("=" * 60)
    uvicorn.run(app, host="0.0.0.0", port=8003)
