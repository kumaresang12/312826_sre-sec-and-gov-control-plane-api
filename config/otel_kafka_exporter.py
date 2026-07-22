"""
Custom OpenTelemetry Kafka exporters for traces, logs, and metrics.

Each batch is encoded as a single OTLP JSON message
(ExportTraceServiceRequest / ExportLogsServiceRequest / ExportMetricsServiceRequest)
using the standard protobuf JSON mapping.  This format is compatible with the
OpenTelemetry Collector kafkareceiver (encoding: otlp_json), AWS ADOT collector,
and any other OTLP-aware Kafka consumer.

SASL/PLAIN and SASL/SCRAM authentication are supported.

Environment variables
---------------------
  KAFKA_BOOTSTRAP_SERVERS   Comma-separated broker list  (default: localhost:9092)
  KAFKA_SASL_USERNAME       SASL username  (leave unset for unauthenticated clusters)
  KAFKA_SASL_PASSWORD       SASL password
  KAFKA_TOPIC_TRACES        Topic for trace spans        (default: otel-traces)
  KAFKA_TOPIC_LOGS          Topic for log records        (default: otel-logs)
  KAFKA_TOPIC_METRICS       Topic for metrics            (default: otel-metrics)

Install confluent-kafka to enable Kafka export:
  pip install confluent-kafka

Each exporter degrades gracefully when confluent-kafka is unavailable or the
broker is unreachable – failures are logged but never crash the application.
"""
import base64
import json
import logging
from typing import Sequence

from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk._logs.export import LogExporter, LogExportResult
from opentelemetry.sdk.metrics.export import (
    MetricExporter,
    MetricExportResult,
    MetricsData,
)
from opentelemetry.exporter.otlp.proto.common._internal.trace_encoder import (
    encode_spans as _encode_spans,
)
from opentelemetry.exporter.otlp.proto.common._internal._log_encoder import (
    encode_logs as _encode_logs,
)
from opentelemetry.exporter.otlp.proto.common._internal.metrics_encoder import (
    encode_metrics as _encode_metrics,
)
from google.protobuf.json_format import MessageToJson as _MessageToJson

logger = logging.getLogger(__name__)

try:
    from confluent_kafka import Producer  # type: ignore
except ImportError:  # pragma: no cover
    Producer = None  # type: ignore


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _build_producer(
    bootstrap_servers: str,
    sasl_username: str = None,
    sasl_password: str = None,
    security_protocol: str = "PLAINTEXT",
    sasl_mechanism: str = "PLAIN",
):
    """Build a confluent-kafka Producer. Returns None if unavailable."""
    if Producer is None:
        logger.error(
            "confluent-kafka is not installed. "
            "Install with: pip install confluent-kafka"
        )
        return None
    try:
        conf = {
            "bootstrap.servers": bootstrap_servers,
            "acks": "all",
            "retries": 3,
            "enable.idempotence": True,
            "security.protocol": security_protocol,
        }
        if security_protocol in ("SASL_PLAINTEXT", "SASL_SSL") and sasl_username and sasl_password:
            conf.update(
                {
                    "sasl.mechanism": sasl_mechanism,
                    "sasl.username": sasl_username,
                    "sasl.password": sasl_password,
                }
            )
        return Producer(conf)
    except Exception as exc:
        logger.debug("Failed to create Kafka producer: %s", exc)
        logger.error("Failed to create Kafka producer.")
        return None


def _b64_to_hex(b64_string: str) -> str:
    """Convert a base64-encoded ID string to lowercase hex.

    protobuf MessageToJson serialises bytes fields (traceId, spanId, …) as
    base64 by default.  OTLP JSON requires 32-char hex for traceId and
    16-char hex for spanId / parentSpanId.
    """
    if not b64_string:
        return b64_string
    try:
        return base64.b64decode(b64_string).hex()
    except Exception:
        return b64_string  # already hex or unrecognised – return as-is


_OTLP_ID_FIELDS = {"traceId", "spanId", "parentSpanId"}


def _fix_otlp_ids(obj):
    """Recursively convert base64-encoded OTLP ID fields to hex in-place.

    MessageToJson encodes proto bytes as base64.  The OTLP JSON spec and
    every OTLP consumer (ADOT, Datadog, Dynatrace, Jaeger, Tempo …) require
    these fields to be lowercase hex strings.
    """
    if isinstance(obj, dict):
        for key in _OTLP_ID_FIELDS:
            if key in obj and isinstance(obj[key], str):
                val = obj[key]
                # base64 strings contain '=', '+', or '/' characters
                if "=" in val or "+" in val or "/" in val:
                    obj[key] = _b64_to_hex(val)
        for value in obj.values():
            _fix_otlp_ids(value)
    elif isinstance(obj, list):
        for item in obj:
            _fix_otlp_ids(item)
    return obj


def _to_otlp_json_bytes(proto_message) -> bytes:
    """Serialize a protobuf message to OTLP-compliant JSON bytes.

    Steps:
      1. MessageToJson  – converts proto → JSON string (IDs are base64 here)
      2. json.loads     – parse to dict so IDs can be fixed
      3. _fix_otlp_ids  – convert base64 traceId/spanId/parentSpanId → hex
      4. json.dumps     – re-serialize to a clean JSON string
      5. encode UTF-8   – produce bytes for Kafka

    This ensures compatibility with all OTLP JSON consumers: AWS ADOT,
    Datadog Agent, Dynatrace OneAgent, Grafana Alloy/Tempo, Jaeger, etc.
    """
    raw_json = _MessageToJson(proto_message)
    payload = json.loads(raw_json)
    _fix_otlp_ids(payload)
    return json.dumps(payload).encode("utf-8")


def _delivery_callback(err, msg):
    """Log Kafka delivery errors."""
    if err:
        logger.error("Kafka delivery failed [%s]: %s", msg.topic(), err)


def _produce(producer, topic: str, payload: bytes) -> bool:
    """Produce pre-serialized OTLP JSON bytes to a Kafka topic (non-blocking)."""
    try:
        producer.produce(
            topic,
            value=payload,
            callback=_delivery_callback,
        )
        producer.poll(0)  # trigger pending delivery callbacks
        return True
    except Exception as exc:
        logger.debug("Kafka produce error [%s]: %s", topic, exc)
        logger.error("Kafka produce operation failed.")
        return False


# ---------------------------------------------------------------------------
# Trace exporter
# ---------------------------------------------------------------------------

class KafkaSpanExporter(SpanExporter):
    """Exports OTEL trace spans to a Kafka topic as JSON (confluent-kafka)."""

    def __init__(
        self,
        bootstrap_servers: str,
        topic: str = "otel-traces",
        sasl_username: str = None,
        sasl_password: str = None,
        security_protocol: str = "PLAINTEXT",
        sasl_mechanism: str = "PLAIN",
    ):
        super().__init__()
        self._topic = topic
        self._producer = _build_producer(
            bootstrap_servers, sasl_username, sasl_password,
            security_protocol=security_protocol, sasl_mechanism=sasl_mechanism,
        )

    def export(self, spans: Sequence) -> SpanExportResult:
        if not self._producer:
            return SpanExportResult.FAILURE
        try:
            payload = _to_otlp_json_bytes(_encode_spans(spans))
            _produce(self._producer, self._topic, payload)
            self._producer.flush(timeout=10)
            return SpanExportResult.SUCCESS
        except Exception as exc:
            logger.debug("Kafka span export failed: %s", exc)
            logger.error("Kafka span export failed.")
            return SpanExportResult.FAILURE

    def shutdown(self, **kwargs):
        if self._producer:
            self._producer.flush(timeout=30)


# ---------------------------------------------------------------------------
# Log exporter
# ---------------------------------------------------------------------------

class KafkaLogExporter(LogExporter):
    """Exports OTEL log records to a Kafka topic as JSON (confluent-kafka)."""

    def __init__(
        self,
        bootstrap_servers: str,
        topic: str = "otel-logs",
        sasl_username: str = None,
        sasl_password: str = None,
        security_protocol: str = "PLAINTEXT",
        sasl_mechanism: str = "PLAIN",
    ):
        super().__init__()
        self._topic = topic
        self._producer = _build_producer(
            bootstrap_servers, sasl_username, sasl_password,
            security_protocol=security_protocol, sasl_mechanism=sasl_mechanism,
        )

    def export(self, batch) -> LogExportResult:
        if not self._producer:
            return LogExportResult.FAILURE
        try:
            payload = _to_otlp_json_bytes(_encode_logs(batch))
            _produce(self._producer, self._topic, payload)
            self._producer.flush(timeout=10)
            return LogExportResult.SUCCESS
        except Exception as exc:
            logger.debug("Kafka log export failed: %s", exc)
            logger.error("Kafka log export failed.")
            return LogExportResult.FAILURE

    def shutdown(self, **kwargs):
        if self._producer:
            self._producer.flush(timeout=30)

    def force_flush(self, timeout_millis: int = 10_000) -> bool:
        if self._producer:
            self._producer.flush(timeout=timeout_millis / 1000)
        return True



# ---------------------------------------------------------------------------
# Metric exporter
# ---------------------------------------------------------------------------

class KafkaMetricExporter(MetricExporter):
    """Exports OTEL metrics to a Kafka topic as JSON (confluent-kafka)."""

    def __init__(
        self,
        bootstrap_servers: str,
        topic: str = "otel-metrics",
        sasl_username: str = None,
        sasl_password: str = None,
        security_protocol: str = "PLAINTEXT",
        sasl_mechanism: str = "PLAIN",
    ):
        super().__init__()
        self._topic = topic
        self._producer = _build_producer(
            bootstrap_servers, sasl_username, sasl_password,
            security_protocol=security_protocol, sasl_mechanism=sasl_mechanism,
        )

    def export(
        self, metrics_data: MetricsData, timeout_millis: float = 10_000, **kwargs
    ) -> MetricExportResult:
        if not self._producer:
            return MetricExportResult.FAILURE
        try:
            payload = _to_otlp_json_bytes(_encode_metrics(metrics_data))
            _produce(self._producer, self._topic, payload)
            self._producer.flush(timeout=10)
            return MetricExportResult.SUCCESS
        except Exception as exc:
            logger.debug("Kafka metric export failed: %s", exc)
            logger.error("Kafka metric export failed.")
            return MetricExportResult.FAILURE

    def shutdown(self, **kwargs):
        if self._producer:
            self._producer.flush(timeout=30)

    def force_flush(self, timeout_millis: int = 10_000) -> bool:
        if self._producer:
            self._producer.flush(timeout=timeout_millis / 1000)
        return True
