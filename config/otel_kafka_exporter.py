"""
Custom OpenTelemetry Kafka exporters for traces, logs, and metrics.

Sends OTEL telemetry data to Kafka topics in JSON format using confluent-kafka.

SASL/PLAIN authentication is supported for ACL-secured Kafka clusters.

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
        logger.error("Failed to create Kafka producer: %s", exc)
        return None


def _delivery_callback(err, msg):
    """Log Kafka delivery errors."""
    if err:
        logger.error("Kafka delivery failed [%s]: %s", msg.topic(), err)


def _produce(producer, topic: str, payload: dict) -> bool:
    """Serialize payload to JSON and produce to Kafka topic (non-blocking)."""
    try:
        producer.produce(
            topic,
            value=json.dumps(payload, default=str).encode("utf-8"),
            callback=_delivery_callback,
        )
        producer.poll(0)  # trigger pending delivery callbacks
        return True
    except Exception as exc:
        logger.error("Kafka produce error [%s]: %s", topic, exc)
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
            for span in spans:
                payload = {
                    "trace_id": format(span.context.trace_id, "032x"),
                    "span_id": format(span.context.span_id, "016x"),
                    "parent_span_id": (
                        format(span.parent.span_id, "016x") if span.parent else None
                    ),
                    "name": span.name,
                    "kind": str(span.kind),
                    "start_time": span.start_time,
                    "end_time": span.end_time,
                    "status": {
                        "status_code": str(span.status.status_code),
                        "description": span.status.description,
                    },
                    "attributes": dict(span.attributes) if span.attributes else {},
                    "events": [
                        {
                            "name": e.name,
                            "timestamp": e.timestamp,
                            "attributes": dict(e.attributes) if e.attributes else {},
                        }
                        for e in (span.events or [])
                    ],
                }
                _produce(self._producer, self._topic, payload)
            self._producer.flush(timeout=10)
            return SpanExportResult.SUCCESS
        except Exception as exc:
            logger.error("Kafka span export failed: %s", exc)
            return SpanExportResult.FAILURE

    def shutdown(self):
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
            for log_data in batch:
                lr = log_data.log_record
                payload = {
                    "timestamp": lr.timestamp,
                    "severity_text": lr.severity_text,
                    "severity_number": lr.severity_number,
                    "body": str(lr.body) if lr.body else None,
                    "attributes": dict(lr.attributes) if lr.attributes else {},
                    "trace_id": format(lr.trace_id, "032x") if lr.trace_id else None,
                    "span_id": format(lr.span_id, "016x") if lr.span_id else None,
                    "resource": dict(lr.resource.attributes) if lr.resource else {},
                }
                _produce(self._producer, self._topic, payload)
            self._producer.flush(timeout=10)
            return LogExportResult.SUCCESS
        except Exception as exc:
            logger.error("Kafka log export failed: %s", exc)
            return LogExportResult.FAILURE

    def shutdown(self):
        if self._producer:
            self._producer.flush(timeout=30)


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
            for resource_metrics in metrics_data.resource_metrics:
                for scope_metrics in resource_metrics.scope_metrics:
                    for metric in scope_metrics.metrics:
                        for dp in metric.data.data_points:
                            payload = {
                                "name": metric.name,
                                "description": metric.description,
                                "unit": metric.unit,
                                "timestamp": dp.time_unix_nano,
                                "attributes": (
                                    dict(dp.attributes) if dp.attributes else {}
                                ),
                                "value": (
                                    dp.value if hasattr(dp, "value") else
                                    dp.sum if hasattr(dp, "sum") else
                                    dp.count if hasattr(dp, "count") else
                                    None
                                ),
                                "resource": (
                                    dict(resource_metrics.resource.attributes)
                                    if resource_metrics.resource
                                    else {}
                                ),
                            }
                            _produce(self._producer, self._topic, payload)
            self._producer.flush(timeout=10)
            return MetricExportResult.SUCCESS
        except Exception as exc:
            logger.error("Kafka metric export failed: %s", exc)
            return MetricExportResult.FAILURE

    def shutdown(self):
        if self._producer:
            self._producer.flush(timeout=30)

    def force_flush(self, timeout_millis: int = 10_000) -> bool:
        if self._producer:
            self._producer.flush(timeout=timeout_millis / 1000)
        return True
