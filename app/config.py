"""
Backward-compatible shim – configuration now lives in config.config.

Existing imports such as ``from app.config import get_config`` continue
to work, but new code should import from ``config.config`` directly.
"""
from config.config import get_config, get_jwt_mapper, CONFIG, JWT_MAPPER  # noqa: F401
