"""
Backward-compatible shim - configuration now lives in config.config.

Existing imports such as ``from app.config import get_config`` continue
to work, but new code should import from ``config.config`` directly.
"""

from config.config import (
    get_config,
    get_jwt_mapper,
    get_decision_audit_mapper,
    CONFIG,
    JWT_MAPPER,
    DECISION_AUDIT_MAPPER,
)  # noqa: F401

__all__ = [
    "get_config",
    "get_jwt_mapper",
    "get_decision_audit_mapper",
    "CONFIG",
    "JWT_MAPPER",
    "DECISION_AUDIT_MAPPER",
]
