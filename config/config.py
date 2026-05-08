"""
Application configuration using environment variables with defaults.
This eliminates the need for external config.json files.
"""
import os
import json
import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

# Configuration dictionary with defaults
CONFIG = {
    "logLevel": os.getenv("LOG_LEVEL", "INFO"),
    "keycloak": {
        "url": os.getenv("KEYCLOAK_URL", "https://reinventionai-sandbox.accenture.com/keycloak"),
        "realm": os.getenv("KEYCLOAK_REALM", "riai-poc")  # Fallback realm (optional)
    },
    "opa": {
        "url": os.getenv("OPA_URL", "http://opa.opa.svc.cluster.local:8181"),
        "authzPolicy": os.getenv("OPA_AUTHZ_POLICY", "/v1/data/authz/v1/decision/decision"),
        "policyVersion": os.getenv("OPA_POLICY_VERSION", "v1.0.0")
    },
    "cors": {
        "origins": json.loads(os.getenv("CORS_ORIGINS", '["http://localhost:3000", "http://127.0.0.1:3000"]'))
    },
    "apiFeatures": {
        "enableSecurityHeaders": os.getenv("ENABLE_SECURITY_HEADERS", "true").lower() == "true",
        "securityHeaders": {
            "defaultHeaders": {
                "Cache-Control": "no-cache, no-store",
                "Content-Security-Policy": "default-src 'self'",
                "Content-Type": "application/json",
                "Strict-Transport-Security": "max-age=31536000; includeSubdomains; preload",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "X-XSS-Protection": "1"
            }
        }
    },
    "kafka": {
        "bootstrapServers": os.getenv("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092"),
        "serialization": os.getenv("KAFKA_SERIALIZATION", "json"),  # "json" or "avro"
        "schemaRegistry": {
            "url": os.getenv("KAFKA_SCHEMA_REGISTRY_URL", "http://localhost:8081"),
        },
        "producer": {
            "enableIdempotence": os.getenv("KAFKA_PRODUCER_ENABLE_IDEMPOTENCE", "true").lower() == "true",
            "acks": os.getenv("KAFKA_PRODUCER_ACKS", "all"),
            "retries": int(os.getenv("KAFKA_PRODUCER_RETRIES", "3")),
            "retryBackoffMs": int(os.getenv("KAFKA_PRODUCER_RETRY_BACKOFF_MS", "100")),
            "lingerMs": int(os.getenv("KAFKA_PRODUCER_LINGER_MS", "5")),
            "batchSize": int(os.getenv("KAFKA_PRODUCER_BATCH_SIZE", "16384")),
            "compressionType": os.getenv("KAFKA_PRODUCER_COMPRESSION_TYPE", "snappy"),
            "flushTimeoutSeconds": float(os.getenv("KAFKA_PRODUCER_FLUSH_TIMEOUT_SECONDS", "10.0")),
        },
        "security": {
            "protocol": os.getenv("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"),  # PLAINTEXT | SASL_PLAINTEXT | SASL_SSL | SSL
            "saslMechanism": os.getenv("KAFKA_SASL_MECHANISM", "PLAIN"),    # PLAIN | SCRAM-SHA-256 | SCRAM-SHA-512 | OAUTHBEARER
            "saslUsername": os.getenv("KAFKA_SASL_USERNAME", ""),
            "saslPassword": os.getenv("KAFKA_SASL_PASSWORD", ""),
            "sslCaLocation": os.getenv("KAFKA_SSL_CA_LOCATION", ""),
            "sslCertificateLocation": os.getenv("KAFKA_SSL_CERTIFICATE_LOCATION", ""),
            "sslKeyLocation": os.getenv("KAFKA_SSL_KEY_LOCATION", ""),
            "sslKeyPassword": os.getenv("KAFKA_SSL_KEY_PASSWORD", ""),
        },
        "auditTopic": os.getenv("KAFKA_AUDIT_TOPIC", "secgov.audit.events"),
        "otelTopicTraces": os.getenv("KAFKA_TOPIC_TRACES", "otel-traces"),
        "otelTopicLogs": os.getenv("KAFKA_TOPIC_LOGS", "otel-logs"),
        "otelTopicMetrics": os.getenv("KAFKA_TOPIC_METRICS", "otel-metrics"),
    }
}

# Decision Audit Event Mapper configuration
DECISION_AUDIT_MAPPER = {
    "eventTypeBase": os.getenv("KAFKA_DECISION_AUDIT_EVENT_TYPE_BASE", "policy.decision.made"),
    "eventVersion": os.getenv("KAFKA_DECISION_AUDIT_EVENT_VERSION", "1.0"),
    "service": os.getenv("KAFKA_DECISION_AUDIT_SERVICE", "decision-service"),
    "eventTypeSuffixes": {
        "allow": ".allow",
        "allow_waived": ".allow.waived",
        "deny": ".denied",
    },
    "actorIdClaim": "preferred_username",
    "resourceTypeDetection": [
        {"requestField": "api", "type": "api", "resourceIdField": "uri", "actionField": "verb"},
        {"requestField": "graphql", "type": "graphql", "resourceIdField": "operation", "actionField": "type"},
        {"requestField": "agent", "type": "agent", "resourceIdField": "agent_id", "actionField": "agent_id"},
        {"requestField": "connector", "type": "connector", "resourceIdField": "connector_id", "actionField": "action"},
        {"requestField": "tool", "type": "tool", "resourceIdField": "tool_id", "actionField": "action"},
        {"requestField": "model", "type": "model", "resourceIdField": "model_id", "actionField": "usage_type"},
    ],
    "defaultValues": {
        "tenant_id": "unknown",
        "resource_type": "unknown",
        "resource_id": "unknown",
        "action": "unknown",
        "region": "unknown",
    },
}

# JWT Mapper configuration
JWT_MAPPER = {
    "claimMappings": {
        "tenant_id": "iss",
        "roles": "resource_access.{{azp}}.roles",  # Dynamic client-based role extraction
        "azp": "azp",
        "aud": "aud",
        "sub": "sub",
        "iat": "iat",
        "exp": "exp",
        "iss": "iss",
        "preferred_username": "preferred_username",
        "region": "region"
    },
    "requiredClaims": [
        "roles",
        "azp",
        "iss"
    ],
    "defaultValues": {
        "tenant_id": "unknown"
    },
    "opaRequestMapping": {
        "input": {
            "tenant_id": "{{tenant_id}}",
            "region": "{{region}}",
            "identity": {
                "user_id": "{{preferred_username}}",
                "roles": "{{roles}}"
            },
            "api": {
                "uri": "{{request.data.api.uri}}",
                "action": "{{request.data.api.verb}}"
            },
            "graphql": {
                "type": "{{request.data.graphql.type}}",
                "operation": "{{request.data.graphql.operation}}"
            },
            "agent": {
                "agent_id": "{{request.data.agent.agent_id}}",
                "source_agent_id": "{{request.data.agent.source_agent_id}}",
                "tools": "{{request.data.agent.tools}}",
                "connectors": "{{request.data.agent.connectors}}"
            },
            "connector": {
                "connector_id": "{{request.data.connector.connector_id}}",
                "action": "{{request.data.connector.action}}"
            },
            "tool": {
                "tool_id": "{{request.data.tool.tool_id}}",
                "action": "{{request.data.tool.action}}"
            },
            "model": {
                "model_id": "{{request.data.model.model_id}}",
                "usage_type": "{{request.data.model.usage_type}}"
            },
            "classification_context": "{{request.data.classification_context}}",
            "resource": "{{request.data.resource}}",
            "trace_context": {
                "trace_id": "{{headers.x-trace-id}}",
                "request_id": "{{headers.x-request-id}}"
            },
            "jwt": {
                "azp": "{{azp}}",
                "aud": "{{aud}}"
            }
        }
    }
}


def get_config():
    """
    Get application configuration.
    
    Returns:
        Dictionary containing all configuration settings
    """
    return CONFIG


def get_jwt_mapper():
    """
    Get JWT mapper configuration.
    
    Returns:
        Dictionary containing JWT mapper settings
    """
    return JWT_MAPPER


def get_decision_audit_mapper():
    """
    Get Decision Audit Event mapper configuration.
    
    Returns:
        Dictionary containing audit event mapper settings
    """
    return DECISION_AUDIT_MAPPER
