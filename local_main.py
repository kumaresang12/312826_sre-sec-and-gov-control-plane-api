"""
Local development entry point
Run with: python local_main.py
Or with auto-reload: uvicorn local_main:app --reload --port 8003
"""
import os
import socket
import asyncio

# psycopg3 async mode is incompatible with the Windows ProactorEventLoop.
# This must be set before uvicorn creates the event loop; setting it later
# (e.g. inside connect()) has no effect on the already-running loop.
if hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


# Force Python to prefer IPv4 for 'localhost' resolution.
# On Windows, 'localhost' may resolve to both ::1 (IPv6) and 127.0.0.1 (IPv4).
# Docker containers only listen on IPv4, causing a ~5s TCP timeout on the IPv6
# attempt before falling back. Monkey-patching getaddrinfo to prefer AF_INET
# eliminates this delay for all outbound HTTP calls (Keycloak, OPA).
_original_getaddrinfo = socket.getaddrinfo

def _ipv4_first_getaddrinfo(*args, **kwargs):
    """Wrapper that sorts getaddrinfo results to prefer IPv4 (AF_INET)."""
    results = _original_getaddrinfo(*args, **kwargs)
    results.sort(key=lambda x: x[0] != socket.AF_INET)
    return results

socket.getaddrinfo = _ipv4_first_getaddrinfo

# Set local development environment variables
os.environ.setdefault("LOG_LEVEL", "INFO")
os.environ.setdefault("KEYCLOAK_URL", "http://localhost:8080")
os.environ.setdefault("OPA_URL", "http://localhost:8181")  # Use port-forwarded OPA
os.environ.setdefault("OPA_AUTHZ_POLICY", "/v1/data/authz/v1/decision/decision")
os.environ.setdefault("OPA_POLICY_VERSION", "v1.0.0")
os.environ.setdefault("CORS_ORIGINS", '["http://localhost:3000", "http://127.0.0.1:3000"]')
os.environ.setdefault("ENABLE_SECURITY_HEADERS", "true")
# Local docker-compose postgres-audit service (port 5433, user=audit)
os.environ.setdefault("POSTGRES_HOST", "localhost")
os.environ.setdefault("POSTGRES_PORT", "5433")
os.environ.setdefault("POSTGRES_DB", "audit_events")
os.environ.setdefault("POSTGRES_USER", "audit")
os.environ.setdefault("POSTGRES_PASSWORD", "password")
os.environ.setdefault("POSTGRES_SCHEMA", "secgov_audit")

# ── Kafka consumer configuration ────────────────────────────────────────────
os.environ.setdefault("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
os.environ.setdefault("KAFKA_CONSUMER_TOPIC", "secgov.audit.events")
os.environ.setdefault("KAFKA_CONSUMER_GROUP_ID", "audit-events-consumer-group")
os.environ.setdefault("KAFKA_CONSUMER_AUTO_OFFSET_RESET", "earliest")
os.environ.setdefault("KAFKA_CONSUMER_ENABLE_AUTO_COMMIT", "false")

# ── Kafka SASL authentication ───────────────────────────────────────────────
os.environ.setdefault("KAFKA_SECURITY_PROTOCOL", "SASL_PLAINTEXT")
os.environ.setdefault("KAFKA_SASL_MECHANISM", "PLAIN")
os.environ.setdefault("KAFKA_SASL_USERNAME", "admin")
os.environ.setdefault("KAFKA_SASL_PASSWORD", "admin-secret")


# Kafka configuration
os.environ.setdefault("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
os.environ.setdefault("KAFKA_SERIALIZATION", "json")
os.environ.setdefault("KAFKA_PRODUCER_ENABLE_IDEMPOTENCE", "true")
os.environ.setdefault("KAFKA_PRODUCER_ACKS", "all")
os.environ.setdefault("KAFKA_PRODUCER_COMPRESSION_TYPE", "snappy")

# Kafka audit topic
os.environ.setdefault("KAFKA_AUDIT_TOPIC", "secgov.audit.events")
os.environ.setdefault("KAFKA_DECISION_AUDIT_SERVICE", "decision-service")
os.environ.setdefault("KAFKA_DECISION_AUDIT_EVENT_VERSION", "1.0")

# Kafka OTEL topics
os.environ.setdefault("KAFKA_TOPIC_TRACES", "otel-traces")
os.environ.setdefault("KAFKA_TOPIC_LOGS", "otel-logs")
os.environ.setdefault("KAFKA_TOPIC_METRICS", "otel-metrics")

# Kafka SASL authentication (SASL_PLAINTEXT for local Docker with PLAIN)
os.environ.setdefault("KAFKA_SECURITY_PROTOCOL", "SASL_PLAINTEXT")
os.environ.setdefault("KAFKA_SASL_MECHANISM", "PLAIN")
os.environ.setdefault("KAFKA_SASL_USERNAME", "admin")
os.environ.setdefault("KAFKA_SASL_PASSWORD", "admin-secret")

# ---- OpenTelemetry defaults for local development ----
# Kafka exporters are enabled by default so telemetry flows to Kafka topics
# (otel-traces, otel-logs, otel-metrics) as soon as the local Docker stack is up.
#
# To also send via OTLP (Grafana Alloy / Jaeger / Prometheus):
#   OTEL_TRACES_EXPORTER=kafka,otlp  OTEL_METRICS_EXPORTER=kafka,otlp  ...
#   OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
#
# To disable Kafka export temporarily:
#   OTEL_TRACES_EXPORTER=none  OTEL_METRICS_EXPORTER=none  OTEL_LOGS_EXPORTER=none
# ─────────────────────────────────────────────────────────────────────────────
os.environ.setdefault("OTEL_ENABLED", "true")
os.environ.setdefault("OTEL_SERVICE_NAME", "control-plane-api-local")
os.environ.setdefault("OTEL_TRACES_EXPORTER", "kafka")
os.environ.setdefault("OTEL_METRICS_EXPORTER", "kafka")
os.environ.setdefault("OTEL_LOGS_EXPORTER", "kafka")

#AWS X-Ray log correlation (optional, only needed if using ADOT / CloudWatch Logs Insights for log consumption)
os.environ.setdefault("OTEL_XRAY_LOG_CORRELATION", "true")

# Kafka configuration
os.environ.setdefault("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
os.environ.setdefault("KAFKA_SERIALIZATION", "json")
os.environ.setdefault("KAFKA_PRODUCER_ENABLE_IDEMPOTENCE", "true")
os.environ.setdefault("KAFKA_PRODUCER_ACKS", "all")
os.environ.setdefault("KAFKA_PRODUCER_COMPRESSION_TYPE", "snappy")

# Kafka audit topic
os.environ.setdefault("KAFKA_AUDIT_TOPIC", "secgov.audit.events")
os.environ.setdefault("KAFKA_DECISION_AUDIT_SERVICE", "decision-service")
os.environ.setdefault("KAFKA_DECISION_AUDIT_EVENT_VERSION", "1.0")

# Kafka OTEL topics
os.environ.setdefault("KAFKA_TOPIC_TRACES", "otel-traces")
os.environ.setdefault("KAFKA_TOPIC_LOGS", "otel-logs")
os.environ.setdefault("KAFKA_TOPIC_METRICS", "otel-metrics")

# Kafka SASL authentication (SASL_PLAINTEXT for local Docker with PLAIN)
os.environ.setdefault("KAFKA_SECURITY_PROTOCOL", "SASL_PLAINTEXT")
os.environ.setdefault("KAFKA_SASL_MECHANISM", "PLAIN")
os.environ.setdefault("KAFKA_SASL_USERNAME", "admin")
os.environ.setdefault("KAFKA_SASL_PASSWORD", "admin-secret")

# ---- OpenTelemetry defaults for local development ----
# Kafka exporters are enabled by default so telemetry flows to Kafka topics
# (otel-traces, otel-logs, otel-metrics) as soon as the local Docker stack is up.
#
# To also send via OTLP (Grafana Alloy / Jaeger / Prometheus):
#   OTEL_TRACES_EXPORTER=kafka,otlp  OTEL_METRICS_EXPORTER=kafka,otlp  ...
#   OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
#
# To disable Kafka export temporarily:
#   OTEL_TRACES_EXPORTER=none  OTEL_METRICS_EXPORTER=none  OTEL_LOGS_EXPORTER=none
# ─────────────────────────────────────────────────────────────────────────────
os.environ.setdefault("OTEL_ENABLED", "true")
os.environ.setdefault("OTEL_SERVICE_NAME", "control-plane-api-local")
os.environ.setdefault("OTEL_TRACES_EXPORTER", "kafka")
os.environ.setdefault("OTEL_METRICS_EXPORTER", "kafka")
os.environ.setdefault("OTEL_LOGS_EXPORTER", "kafka")

#AWS X-Ray log correlation (optional, only needed if using ADOT / CloudWatch Logs Insights for log consumption)
os.environ.setdefault("OTEL_XRAY_LOG_CORRELATION", "true")

from app.main import app

if __name__ == "__main__":
    import uvicorn
    print("=" * 60)
    print("Starting Decision API in LOCAL DEVELOPMENT mode")
    print("=" * 60)
    print(f"OPA URL: {os.environ.get('OPA_URL')}")
    print(f"Keycloak: {os.environ.get('KEYCLOAK_URL')}")
    print(f"Kafka: {os.environ.get('KAFKA_BOOTSTRAP_SERVERS')}")
    print(f"Log Level: {os.environ.get('LOG_LEVEL')}")
    print(f"Kafka: {os.environ.get('KAFKA_BOOTSTRAP_SERVERS')}")
    print(f"Topic: {os.environ.get('KAFKA_CONSUMER_TOPIC')}")
    print(f"Group: {os.environ.get('KAFKA_CONSUMER_GROUP_ID')}")
    print("=" * 60)
    print("\nMake sure OPA port-forward is running:")
    print("  kubectl port-forward service/opa 8181:8181 -n opa")
    print("=" * 60)
    print("\nStarting server on http://0.0.0.0:8003")
    print("=" * 60)
    uvicorn.run(app, host="0.0.0.0", port=8003)