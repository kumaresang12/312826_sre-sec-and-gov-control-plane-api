"""
Reusable Kafka Producer Adapter.

Provides a single async public method ``send_message`` for producing messages
to Apache Kafka topics.  Supports configurable JSON and Avro serialization
driven by environment variables (via config.config).

Usage:
    # Singleton (recommended – reuses the underlying TCP connection):
    adapter = await KafkaProducerAdapter.get_instance()
    result  = await adapter.send_message("my-topic", {"key": "value"}, key="msg-1")

    # Standalone (e.g. in tests or one-off scripts):
    adapter = await KafkaProducerAdapter.create()
    result  = await adapter.send_message("my-topic", {"key": "value"})
    adapter.close()
"""

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional, Tuple, Union

from confluent_kafka import Producer as ConfluentProducer

logger = logging.getLogger(__name__)


# ── Custom exception ─────────────────────────────────────────────────────────

class KafkaProducerError(Exception):
    """Raised when a Kafka produce or delivery operation fails."""


# ── Adapter ──────────────────────────────────────────────────────────────────

class KafkaProducerAdapter:
    """
    Async Kafka producer adapter with configurable serialization.

    Public interface:
        - ``create()``         — factory (returns a new, independent adapter)
        - ``get_instance()``   — singleton accessor (reuses one adapter)
        - ``send_message()``   — **the only message-processing method**
        - ``close()``          — flush pending messages and release resources
    """

    _instance: Optional["KafkaProducerAdapter"] = None

    def __init__(self) -> None:
        """Private – use ``create()`` or ``get_instance()`` instead."""
        self._producer: Optional[ConfluentProducer] = None
        self._serializer_type: str = "json"
        self._avro_serializers: Dict[str, Any] = {}
        self._schema_registry_client: Optional[Any] = None
        self._flush_timeout: float = 10.0
        self._initialized: bool = False

    # ── Factory / singleton ──────────────────────────────────────────────────

    @classmethod
    async def create(
        cls,
        config_override: Optional[Dict[str, Any]] = None,
    ) -> "KafkaProducerAdapter":
        """
        Create and initialise a **new** producer adapter.

        Args:
            config_override: Optional dict that replaces the ``kafka`` section
                             from ``app.config``.  Useful for tests or when the
                             adapter is reused in a different project.
        """
        instance = cls()
        instance._initialize(config_override)
        return instance

    @classmethod
    async def get_instance(cls) -> "KafkaProducerAdapter":
        """Return the singleton adapter, creating it on first call."""
        if cls._instance is None or not cls._instance._initialized:
            cls._instance = await cls.create()
        return cls._instance

    # ── Public message-processing method (the ONLY one) ──────────────────────

    async def send_message(
        self,
        topic: str,
        value: Union[Dict[str, Any], bytes, str],
        key: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Produce a single message to a Kafka topic.

        Args:
            topic:   Target Kafka topic name.
            value:   Message payload – ``dict`` (serialised automatically),
                     ``bytes`` (sent as-is), or ``str`` (UTF-8 encoded).
            key:     Optional message key (used for partition assignment).
            headers: Optional message headers as ``{name: value}`` pairs.

        Returns:
            Delivery metadata::

                {
                    "topic":     "my-topic",
                    "partition": 0,
                    "offset":    42,
                    "timestamp": (1, 1709510400000)
                }

        Raises:
            KafkaProducerError: On serialisation, produce, or delivery failure.
        """
        if not self._initialized:
            raise KafkaProducerError(
                "Producer not initialised. Use create() or get_instance()."
            )

        try:
            loop = asyncio.get_running_loop()
            result_future: asyncio.Future[Dict[str, Any]] = loop.create_future()

            def _on_delivery(err, msg):
                """confluent-kafka delivery callback → resolves the Future."""
                if loop.is_closed():
                    return
                if err is not None:
                    loop.call_soon_threadsafe(
                        result_future.set_exception,
                        KafkaProducerError(f"Delivery failed: {err}"),
                    )
                else:
                    loop.call_soon_threadsafe(
                        result_future.set_result,
                        {
                            "topic": msg.topic(),
                            "partition": msg.partition(),
                            "offset": msg.offset(),
                            "timestamp": msg.timestamp(),
                        },
                    )

            serialized_value = self._serialize_value(value, topic)
            serialized_key = (
                key.encode("utf-8") if isinstance(key, str) else key
            )
            kafka_headers: Optional[List[Tuple[str, bytes]]] = (
                [
                    (k, v.encode("utf-8") if isinstance(v, str) else v)
                    for k, v in headers.items()
                ]
                if headers
                else None
            )

            self._producer.produce(
                topic=topic,
                value=serialized_value,
                key=serialized_key,
                headers=kafka_headers,
                callback=_on_delivery,
            )

            # poll(0) services the delivery-callback queue without blocking.
            # The Future is resolved when confluent-kafka invokes _on_delivery.
            # We use wait_for so that a stalled broker doesn't deadlock callers.
            self._producer.poll(0)

            return await asyncio.wait_for(result_future, timeout=self._flush_timeout)

        except KafkaProducerError:
            raise
        except asyncio.TimeoutError:
            logger.error(
                "Delivery confirmation for message to '%s' timed out after %.1fs",
                topic,
                self._flush_timeout,
            )
            raise KafkaProducerError(
                f"Delivery timed out after {self._flush_timeout}s"
            )
        except Exception as e:
            logger.error("Failed to produce message to '%s': %s", topic, e)
            raise KafkaProducerError(
                f"Failed to produce message: {e}"
            ) from e

    # ── Lifecycle ────────────────────────────────────────────────────────────

    def close(self) -> None:
        """Flush outstanding messages and release the underlying producer."""
        if self._producer is not None:
            remaining = self._producer.flush(timeout=self._flush_timeout)
            if remaining > 0:
                logger.warning(
                    "%d message(s) were not delivered on close.", remaining
                )
            self._producer = None
            self._initialized = False
            logger.info("Kafka producer closed.")
        if self.__class__._instance is self:
            self.__class__._instance = None

    # ── Private helpers ──────────────────────────────────────────────────────

    def _initialize(
        self, config_override: Optional[Dict[str, Any]] = None
    ) -> None:
        kafka_cfg = self._load_config(config_override)
        producer_conf = self._build_producer_config(kafka_cfg)

        self._serializer_type = kafka_cfg.get("serialization", "json")
        self._flush_timeout = (
            kafka_cfg.get("producer", {}).get("flushTimeoutSeconds", 10.0)
        )

        if self._serializer_type == "avro":
            self._init_avro(kafka_cfg)

        self._producer = ConfluentProducer(producer_conf)
        self._initialized = True

        logger.info(
            "Kafka producer initialised — servers=%s, serialization=%s, "
            "idempotence=%s",
            kafka_cfg.get("bootstrapServers"),
            self._serializer_type,
            producer_conf.get("enable.idempotence", False),
        )

    @staticmethod
    def _load_config(
        config_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if config_override is not None:
            return config_override
        try:
            from config.config import get_config  # noqa: WPS433

            return get_config().get("kafka", {})
        except ImportError:
            logger.warning(
                "config.config not available; falling back to default Kafka "
                "configuration."
            )
            return {
                "bootstrapServers": "127.0.0.1:9092",
                "serialization": "json",
                "producer": {},
            }

    @staticmethod
    def _build_producer_config(
        kafka_cfg: Dict[str, Any],
    ) -> Dict[str, str]:
        p = kafka_cfg.get("producer", {})
        conf = {
            "bootstrap.servers": kafka_cfg.get(
                "bootstrapServers", "127.0.0.1:9092"
            ),
            "enable.idempotence": p.get("enableIdempotence", True),
            "acks": str(p.get("acks", "all")),
            "retries": p.get("retries", 3),
            "retry.backoff.ms": p.get("retryBackoffMs", 100),
            "linger.ms": p.get("lingerMs", 5),
            "batch.size": p.get("batchSize", 16384),
            "compression.type": p.get("compressionType", "snappy"),
            "allow.auto.create.topics": False,
        }

        # ── SASL / SSL authentication ────────────────────────────────────
        security = kafka_cfg.get("security", {})
        protocol = security.get("protocol", "PLAINTEXT")
        conf["security.protocol"] = protocol

        if protocol in ("SASL_PLAINTEXT", "SASL_SSL"):
            conf["sasl.mechanism"] = security.get("saslMechanism", "PLAIN")
            if security.get("saslUsername"):
                conf["sasl.username"] = security["saslUsername"]
            if security.get("saslPassword"):
                conf["sasl.password"] = security["saslPassword"]

        if protocol in ("SSL", "SASL_SSL"):
            if security.get("sslCaLocation"):
                conf["ssl.ca.location"] = security["sslCaLocation"]
            if security.get("sslCertificateLocation"):
                conf["ssl.certificate.location"] = security["sslCertificateLocation"]
            if security.get("sslKeyLocation"):
                conf["ssl.key.location"] = security["sslKeyLocation"]
            if security.get("sslKeyPassword"):
                conf["ssl.key.password"] = security["sslKeyPassword"]

        return conf

    # ── Serialisation ────────────────────────────────────────────────────────

    def _serialize_value(self, value: Any, topic: str) -> bytes:
        if isinstance(value, bytes):
            return value
        if isinstance(value, str):
            return value.encode("utf-8")

        if self._serializer_type == "avro":
            return self._serialize_avro(value, topic)

        # Default: JSON (with str fallback for non-serialisable types)
        return json.dumps(value, default=str).encode("utf-8")

    def _init_avro(self, kafka_cfg: Dict[str, Any]) -> None:
        try:
            from confluent_kafka.schema_registry import (  # noqa: WPS433
                SchemaRegistryClient,
            )

            sr_url = (
                kafka_cfg.get("schemaRegistry", {}).get(
                    "url", "http://localhost:8081"
                )
            )
            self._schema_registry_client = SchemaRegistryClient(
                {"url": sr_url}
            )
            self._avro_serializers = {}
            logger.info(
                "Avro serialiser initialised — Schema Registry at %s", sr_url
            )
        except ImportError as exc:
            raise KafkaProducerError(
                "Avro serialization requires 'confluent-kafka[avro]'. "
                "Install with:  pip install 'confluent-kafka[avro]'"
            ) from exc

    def _serialize_avro(
        self, value: Dict[str, Any], topic: str
    ) -> bytes:
        if self._schema_registry_client is None:
            raise KafkaProducerError(
                "Schema Registry client not initialised."
            )

        from confluent_kafka.schema_registry.avro import (  # noqa: WPS433
            AvroSerializer,
        )
        from confluent_kafka.serialization import (  # noqa: WPS433
            MessageField,
            SerializationContext,
        )

        if topic not in self._avro_serializers:
            subject = f"{topic}-value"
            schema = self._schema_registry_client.get_latest_version(subject)
            self._avro_serializers[topic] = AvroSerializer(
                self._schema_registry_client,
                schema_str=schema.schema.schema_str,
            )

        ctx = SerializationContext(topic, MessageField.VALUE)
        return self._avro_serializers[topic](value, ctx)
