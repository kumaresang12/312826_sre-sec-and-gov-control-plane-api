"""
Tests for data.kafkaProducerAdapter module.
"""
import asyncio
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

from data.kafkaProducerAdapter import KafkaProducerAdapter, KafkaProducerError


# ── Shared test config ───────────────────────────────────────────────────────

MOCK_KAFKA_CONFIG = {
    "bootstrapServers": "127.0.0.1:9092",
    "serialization": "json",
    "schemaRegistry": {"url": "http://localhost:8081"},
    "producer": {
        "enableIdempotence": True,
        "acks": "all",
        "retries": 3,
        "retryBackoffMs": 100,
        "lingerMs": 5,
        "batchSize": 16384,
        "compressionType": "snappy",
        "flushTimeoutSeconds": 1.0,
    },
}


# ── Helpers ──────────────────────────────────────────────────────────────────

def _make_mock_message(topic="test-topic", partition=0, offset=42, timestamp=(1, 1709510400000)):
    """Create a mock confluent_kafka.Message returned in the delivery callback."""
    msg = MagicMock()
    msg.topic.return_value = topic
    msg.partition.return_value = partition
    msg.offset.return_value = offset
    msg.timestamp.return_value = timestamp
    msg.key.return_value = b"test-key"
    return msg


@pytest.fixture(autouse=True)
def reset_singleton():
    """Ensure the singleton is cleared between tests."""
    KafkaProducerAdapter._instance = None
    yield
    if KafkaProducerAdapter._instance is not None:
        KafkaProducerAdapter._instance._initialized = False
        KafkaProducerAdapter._instance = None


# ── Test class ───────────────────────────────────────────────────────────────

class TestKafkaProducerAdapter:
    """Test suite for KafkaProducerAdapter."""

    # ── Initialisation / factory ─────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_create_returns_initialised_adapter(self):
        """create() should return a fully initialised adapter."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)

            assert adapter._initialized is True
            assert adapter._serializer_type == "json"
            assert adapter._flush_timeout == 1.0
            adapter.close()

    @pytest.mark.asyncio
    async def test_create_with_default_config_override(self):
        """create() with minimal config should use defaults."""
        minimal_config = {"bootstrapServers": "127.0.0.1:9092"}
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter = await KafkaProducerAdapter.create(config_override=minimal_config)

            assert adapter._initialized is True
            assert adapter._serializer_type == "json"
            assert adapter._flush_timeout == 10.0  # default
            adapter.close()

    @pytest.mark.asyncio
    async def test_get_instance_returns_singleton(self):
        """get_instance() should always return the same adapter."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter1 = await KafkaProducerAdapter.get_instance()
            adapter2 = await KafkaProducerAdapter.get_instance()

            assert adapter1 is adapter2
            adapter1.close()

    @pytest.mark.asyncio
    async def test_get_instance_recreates_after_close(self):
        """get_instance() should create a new adapter after the previous one is closed."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter1 = await KafkaProducerAdapter.get_instance()
            adapter1.close()

            adapter2 = await KafkaProducerAdapter.get_instance()
            assert adapter2 is not adapter1
            assert adapter2._initialized is True
            adapter2.close()

    # ── send_message — success cases ─────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_send_message_dict_value(self):
        """send_message() should serialise a dict to JSON and deliver."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_msg = _make_mock_message()

            def fake_produce(topic, value, key, headers, callback):
                callback(None, mock_msg)

            mock_producer.produce.side_effect = fake_produce
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            result = await adapter.send_message(
                topic="test-topic",
                value={"action": "test"},
                key="test-key",
            )

            assert result["topic"] == "test-topic"
            assert result["partition"] == 0
            assert result["offset"] == 42

            # Verify produce was called with JSON-encoded bytes
            call_kwargs = mock_producer.produce.call_args
            produced_value = call_kwargs.kwargs.get("value") or call_kwargs[1].get("value")
            assert json.loads(produced_value) == {"action": "test"}
            adapter.close()

    @pytest.mark.asyncio
    async def test_send_message_string_value(self):
        """send_message() should encode a string payload to UTF-8."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_msg = _make_mock_message()

            def fake_produce(topic, value, key, headers, callback):
                callback(None, mock_msg)

            mock_producer.produce.side_effect = fake_produce
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            result = await adapter.send_message(topic="test-topic", value="plain text")

            call_kwargs = mock_producer.produce.call_args
            produced_value = call_kwargs.kwargs.get("value") or call_kwargs[1].get("value")
            assert produced_value == b"plain text"
            adapter.close()

    @pytest.mark.asyncio
    async def test_send_message_bytes_value(self):
        """send_message() should pass bytes through without modification."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_msg = _make_mock_message()

            def fake_produce(topic, value, key, headers, callback):
                callback(None, mock_msg)

            mock_producer.produce.side_effect = fake_produce
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            raw = b"\x00\x01\x02"
            result = await adapter.send_message(topic="test-topic", value=raw)

            call_kwargs = mock_producer.produce.call_args
            produced_value = call_kwargs.kwargs.get("value") or call_kwargs[1].get("value")
            assert produced_value == raw
            adapter.close()

    @pytest.mark.asyncio
    async def test_send_message_with_key(self):
        """send_message() should encode a string key to UTF-8 bytes."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_msg = _make_mock_message()

            def fake_produce(topic, value, key, headers, callback):
                callback(None, mock_msg)

            mock_producer.produce.side_effect = fake_produce
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            await adapter.send_message(topic="test-topic", value={"a": 1}, key="my-key")

            call_kwargs = mock_producer.produce.call_args
            produced_key = call_kwargs.kwargs.get("key") or call_kwargs[1].get("key")
            assert produced_key == b"my-key"
            adapter.close()

    @pytest.mark.asyncio
    async def test_send_message_with_headers(self):
        """send_message() should encode header values to bytes tuples."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_msg = _make_mock_message()

            def fake_produce(topic, value, key, headers, callback):
                callback(None, mock_msg)

            mock_producer.produce.side_effect = fake_produce
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            await adapter.send_message(
                topic="test-topic",
                value={"a": 1},
                headers={"trace-id": "abc-123", "source": "test"},
            )

            call_kwargs = mock_producer.produce.call_args
            produced_headers = call_kwargs.kwargs.get("headers") or call_kwargs[1].get("headers")
            assert ("trace-id", b"abc-123") in produced_headers
            assert ("source", b"test") in produced_headers
            adapter.close()

    @pytest.mark.asyncio
    async def test_send_message_without_key_or_headers(self):
        """send_message() should work fine with no key and no headers."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_msg = _make_mock_message()

            def fake_produce(topic, value, key, headers, callback):
                callback(None, mock_msg)

            mock_producer.produce.side_effect = fake_produce
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            result = await adapter.send_message(topic="test-topic", value={"a": 1})

            call_kwargs = mock_producer.produce.call_args
            produced_key = call_kwargs.kwargs.get("key") or call_kwargs[1].get("key")
            produced_headers = call_kwargs.kwargs.get("headers") or call_kwargs[1].get("headers")
            assert produced_key is None
            assert produced_headers is None
            assert result["topic"] == "test-topic"
            adapter.close()

    # ── send_message — error cases ───────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_send_message_raises_when_not_initialised(self):
        """send_message() should raise KafkaProducerError if adapter is not initialised."""
        adapter = KafkaProducerAdapter()

        with pytest.raises(KafkaProducerError, match="not initialised"):
            await adapter.send_message(topic="t", value={"a": 1})

    @pytest.mark.asyncio
    async def test_send_message_raises_on_delivery_failure(self):
        """send_message() should raise KafkaProducerError if delivery callback reports an error."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value

            def fake_produce(topic, value, key, headers, callback):
                error = MagicMock()
                error.__str__ = lambda self: "Broker not available"
                callback(error, None)

            mock_producer.produce.side_effect = fake_produce
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)

            with pytest.raises(KafkaProducerError, match="Delivery failed"):
                await adapter.send_message(topic="test-topic", value={"a": 1})
            adapter.close()

    @pytest.mark.asyncio
    async def test_send_message_raises_on_produce_exception(self):
        """send_message() should wrap unexpected exceptions in KafkaProducerError."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_producer.produce.side_effect = BufferError("Queue full")

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)

            with pytest.raises(KafkaProducerError, match="Failed to produce message"):
                await adapter.send_message(topic="test-topic", value={"a": 1})
            adapter._producer.flush.return_value = 0
            adapter.close()

    # ── close() ──────────────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_close_flushes_producer(self):
        """close() should flush the producer and reset state."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            adapter.close()

            mock_producer.flush.assert_called_once()
            assert adapter._initialized is False
            assert adapter._producer is None

    @pytest.mark.asyncio
    async def test_close_warns_on_pending_messages(self):
        """close() should log a warning if messages remain undelivered."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_producer.flush.return_value = 2  # 2 pending messages

            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)

            with patch("data.kafkaProducerAdapter.logger") as mock_logger:
                adapter.close()
                mock_logger.warning.assert_called_once()
                assert "2" in str(mock_logger.warning.call_args)

    @pytest.mark.asyncio
    async def test_close_clears_singleton(self):
        """close() on the singleton should reset the class-level reference."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            mock_producer = MockProducer.return_value
            mock_producer.flush.return_value = 0

            adapter = await KafkaProducerAdapter.get_instance()
            assert KafkaProducerAdapter._instance is adapter

            adapter.close()
            assert KafkaProducerAdapter._instance is None

    @pytest.mark.asyncio
    async def test_close_is_safe_when_not_initialised(self):
        """close() on an uninitialised adapter should not raise."""
        adapter = KafkaProducerAdapter()
        adapter.close()  # Should not raise

    # ── Configuration ────────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_build_producer_config_defaults(self):
        """_build_producer_config should apply sensible defaults."""
        cfg = KafkaProducerAdapter._build_producer_config({"bootstrapServers": "broker:9092"})

        assert cfg["bootstrap.servers"] == "broker:9092"
        assert cfg["enable.idempotence"] is True
        assert cfg["acks"] == "all"
        assert cfg["retries"] == 3
        assert cfg["compression.type"] == "snappy"

    @pytest.mark.asyncio
    async def test_build_producer_config_custom_values(self):
        """_build_producer_config should honour overrides."""
        cfg = KafkaProducerAdapter._build_producer_config({
            "bootstrapServers": "custom:9092",
            "producer": {
                "enableIdempotence": False,
                "acks": "1",
                "retries": 5,
                "retryBackoffMs": 200,
                "lingerMs": 10,
                "batchSize": 32768,
                "compressionType": "gzip",
            },
        })

        assert cfg["bootstrap.servers"] == "custom:9092"
        assert cfg["enable.idempotence"] is False
        assert cfg["acks"] == "1"
        assert cfg["retries"] == 5
        assert cfg["retry.backoff.ms"] == 200
        assert cfg["linger.ms"] == 10
        assert cfg["batch.size"] == 32768
        assert cfg["compression.type"] == "gzip"

    @pytest.mark.asyncio
    async def test_load_config_uses_override(self):
        """_load_config should return override dict when provided."""
        override = {"bootstrapServers": "override:9092"}
        result = KafkaProducerAdapter._load_config(config_override=override)
        assert result == override

    @pytest.mark.asyncio
    async def test_load_config_falls_back_when_no_app_config(self):
        """_load_config should return defaults if app.config is unavailable."""
        with patch.dict("sys.modules", {"app": None, "app.config": None}):
            result = KafkaProducerAdapter._load_config(config_override=None)
            assert "bootstrapServers" in result
            assert result["serialization"] == "json"

    # ── Serialisation ────────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_serialize_value_dict_to_json(self):
        """_serialize_value should JSON-encode dicts."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            result = adapter._serialize_value({"key": "val"}, "t")
            assert json.loads(result) == {"key": "val"}
            adapter.close()

    @pytest.mark.asyncio
    async def test_serialize_value_string(self):
        """_serialize_value should UTF-8 encode strings."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            result = adapter._serialize_value("hello", "t")
            assert result == b"hello"
            adapter.close()

    @pytest.mark.asyncio
    async def test_serialize_value_bytes_passthrough(self):
        """_serialize_value should return bytes as-is."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            raw = b"\x00\x01"
            result = adapter._serialize_value(raw, "t")
            assert result is raw
            adapter.close()

    @pytest.mark.asyncio
    async def test_serialize_value_handles_non_serialisable_types(self):
        """_serialize_value should use str fallback for non-JSON-serialisable values."""
        from datetime import datetime, timezone

        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            dt = datetime(2026, 3, 4, tzinfo=timezone.utc)
            result = adapter._serialize_value({"ts": dt}, "t")
            parsed = json.loads(result)
            assert "2026-03-04" in parsed["ts"]
            adapter.close()

    # ── Avro initialisation ──────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_create_with_avro_serialization(self):
        """create() with avro serialization should initialise the Schema Registry client."""
        avro_config = {**MOCK_KAFKA_CONFIG, "serialization": "avro"}
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer, \
             patch("confluent_kafka.schema_registry.SchemaRegistryClient") as MockSR:
            MockProducer.return_value.flush.return_value = 0
            adapter = await KafkaProducerAdapter.create(config_override=avro_config)
            assert adapter._serializer_type == "avro"
            MockSR.assert_called_once_with({"url": "http://localhost:8081"})
            adapter.close()

    @pytest.mark.asyncio
    async def test_avro_init_raises_without_package(self):
        """_init_avro should raise KafkaProducerError if confluent-kafka[avro] is missing."""
        import builtins
        original_import = builtins.__import__

        def fail_import(name, *args, **kwargs):
            if "schema_registry" in name:
                raise ImportError("No module named 'confluent_kafka.schema_registry'")
            return original_import(name, *args, **kwargs)

        avro_config = {**MOCK_KAFKA_CONFIG, "serialization": "avro"}
        with patch("data.kafkaProducerAdapter.ConfluentProducer"), \
             patch("builtins.__import__", side_effect=fail_import):
            with pytest.raises(KafkaProducerError, match="confluent-kafka\\[avro\\]"):
                await KafkaProducerAdapter.create(config_override=avro_config)

    @pytest.mark.asyncio
    async def test_serialize_avro_raises_without_sr_client(self):
        """_serialize_avro should raise if Schema Registry client is None."""
        with patch("data.kafkaProducerAdapter.ConfluentProducer") as MockProducer:
            MockProducer.return_value.flush.return_value = 0
            adapter = await KafkaProducerAdapter.create(config_override=MOCK_KAFKA_CONFIG)
            adapter._serializer_type = "avro"
            adapter._schema_registry_client = None

            with pytest.raises(KafkaProducerError, match="Schema Registry client not initialised"):
                adapter._serialize_avro({"a": 1}, "test-topic")
            adapter.close()

    # ── SASL / SSL configuration ─────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_build_producer_config_sasl_plaintext(self):
        """_build_producer_config should set SASL properties for SASL_PLAINTEXT."""
        cfg = KafkaProducerAdapter._build_producer_config({
            "bootstrapServers": "broker:9092",
            "security": {
                "protocol": "SASL_PLAINTEXT",
                "saslMechanism": "PLAIN",
                "saslUsername": "admin",
                "saslPassword": "admin-secret",
            },
        })

        assert cfg["security.protocol"] == "SASL_PLAINTEXT"
        assert cfg["sasl.mechanism"] == "PLAIN"
        assert cfg["sasl.username"] == "admin"
        assert cfg["sasl.password"] == "admin-secret"
        assert "ssl.ca.location" not in cfg

    @pytest.mark.asyncio
    async def test_build_producer_config_sasl_ssl(self):
        """_build_producer_config should set both SASL and SSL properties for SASL_SSL."""
        cfg = KafkaProducerAdapter._build_producer_config({
            "bootstrapServers": "broker:9093",
            "security": {
                "protocol": "SASL_SSL",
                "saslMechanism": "SCRAM-SHA-256",
                "saslUsername": "user",
                "saslPassword": "pass",
                "sslCaLocation": "/certs/ca.pem",
                "sslCertificateLocation": "/certs/client.pem",
                "sslKeyLocation": "/certs/client.key",
                "sslKeyPassword": "keypass",
            },
        })

        assert cfg["security.protocol"] == "SASL_SSL"
        assert cfg["sasl.mechanism"] == "SCRAM-SHA-256"
        assert cfg["sasl.username"] == "user"
        assert cfg["ssl.ca.location"] == "/certs/ca.pem"
        assert cfg["ssl.certificate.location"] == "/certs/client.pem"
        assert cfg["ssl.key.location"] == "/certs/client.key"
        assert cfg["ssl.key.password"] == "keypass"

    @pytest.mark.asyncio
    async def test_build_producer_config_ssl_only(self):
        """_build_producer_config should set SSL properties without SASL for SSL protocol."""
        cfg = KafkaProducerAdapter._build_producer_config({
            "bootstrapServers": "broker:9093",
            "security": {
                "protocol": "SSL",
                "sslCaLocation": "/certs/ca.pem",
            },
        })

        assert cfg["security.protocol"] == "SSL"
        assert cfg["ssl.ca.location"] == "/certs/ca.pem"
        assert "sasl.mechanism" not in cfg
        assert "sasl.username" not in cfg

    @pytest.mark.asyncio
    async def test_build_producer_config_plaintext_no_security_fields(self):
        """_build_producer_config with PLAINTEXT should not include SASL or SSL properties."""
        cfg = KafkaProducerAdapter._build_producer_config({
            "bootstrapServers": "broker:9092",
            "security": {
                "protocol": "PLAINTEXT",
            },
        })

        assert cfg["security.protocol"] == "PLAINTEXT"
        assert "sasl.mechanism" not in cfg
        assert "sasl.username" not in cfg
        assert "ssl.ca.location" not in cfg

    @pytest.mark.asyncio
    async def test_build_producer_config_sasl_without_credentials(self):
        """_build_producer_config should omit sasl.username/password when empty."""
        cfg = KafkaProducerAdapter._build_producer_config({
            "bootstrapServers": "broker:9092",
            "security": {
                "protocol": "SASL_PLAINTEXT",
                "saslMechanism": "OAUTHBEARER",
                "saslUsername": "",
                "saslPassword": "",
            },
        })

        assert cfg["security.protocol"] == "SASL_PLAINTEXT"
        assert cfg["sasl.mechanism"] == "OAUTHBEARER"
        assert "sasl.username" not in cfg
        assert "sasl.password" not in cfg
