"""
OpenTelemetry initialisation – traces, metrics, and logs.

Exporter back-ends are selected via environment variables so the same
image can ship telemetry to Grafana, Datadog, Dynatrace, Kafka, or
simply print to the console with zero code changes.

Environment variables
---------------------
General
  OTEL_ENABLED              Enable OTEL instrumentation          (default: true)
  OTEL_SERVICE_NAME         Service name tag                     (default: control-plane-api)
  OTEL_ENVIRONMENT          deployment.environment resource attr (default: local)

Exporters (comma-separated: none | console | otlp | kafka)
  OTEL_TRACES_EXPORTER      Trace exporters                      (default: none)
  OTEL_METRICS_EXPORTER     Metric exporters                     (default: none)
  OTEL_LOGS_EXPORTER        Log exporters                        (default: none)

OTLP  (works with Grafana Alloy/Tempo, Datadog Agent, Dynatrace OneAgent, etc.)
  OTEL_EXPORTER_OTLP_ENDPOINT   Collector endpoint               (default: http://localhost:4317)
  OTEL_EXPORTER_OTLP_PROTOCOL   grpc | http/protobuf             (default: grpc)

Kafka  (requires: pip install confluent-kafka)
  KAFKA_BOOTSTRAP_SERVERS   Broker list                          (default: localhost:9092)
  KAFKA_SASL_USERNAME       SASL/PLAIN username (omit for no-auth) (default: unset)
  KAFKA_SASL_PASSWORD       SASL/PLAIN password                  (default: unset)
  KAFKA_TOPIC_TRACES        Topic for trace spans                (default: otel-traces)
  KAFKA_TOPIC_LOGS          Topic for log records                (default: otel-logs)
  KAFKA_TOPIC_METRICS       Topic for metrics                    (default: otel-metrics)

AWS X-Ray log correlation  (requires OTEL_LOGS_EXPORTER to include at least one exporter)
  OTEL_XRAY_LOG_CORRELATION Inject aws.xray.trace_id into every log record  (default: false)
                            Set to true when ADOT / CloudWatch Logs Insights is a log consumer.
                            Has no effect on other exporters (Kafka, OTLP, console) — they
                            all receive the same enriched record without any breaking changes.

Logging
  LOG_LEVEL                 Console log level (DEBUG, INFO …)    (default: INFO)

Note: Console output is *always* handled by Python's standard logging
(with trace-context fields injected).  The OTEL "console" exporters
produce raw JSON – useful for debugging the OTEL pipeline itself.
"""

import os
import logging

_otel_initialized = False


# ---------------------------------------------------------------------------
# Console logging helpers
# ---------------------------------------------------------------------------

class _TraceContextFormatter(logging.Formatter):
    """Formatter that safely includes OTEL trace/span IDs in every line."""

    def format(self, record):
        if not hasattr(record, "otelTraceID"):
            record.otelTraceID = "0" * 32
        if not hasattr(record, "otelSpanID"):
            record.otelSpanID = "0" * 16
        if not hasattr(record, "otelServiceName"):
            record.otelServiceName = ""
        if not hasattr(record, "x-trace-id"):
            setattr(record, "x-trace-id", "-")
        if not hasattr(record, "x-request-id"):
            setattr(record, "x-request-id", "-")
        return super().format(record)


def _setup_console_logging():
    """Configure Python's stdlib console handler with trace context."""
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)        # root captures all; handlers filter
    root.handlers.clear()

    console = logging.StreamHandler()
    console.setLevel(getattr(logging, log_level, logging.INFO))

    fmt = (
        "%(asctime)s [%(levelname)s] %(name)s "
        "[trace=%(otelTraceID)s span=%(otelSpanID)s] "
        "[trace-id=%(x-trace-id)s req-id=%(x-request-id)s] "
        "%(message)s"
    )
    console.setFormatter(_TraceContextFormatter(fmt))
    root.addHandler(console)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _parse_exporters(env_var: str, default: str = "none") -> list:
    raw = os.getenv(env_var, default)
    return [
        e.strip().lower()
        for e in raw.split(",")
        if e.strip() and e.strip().lower() != "none"
    ]


def _get_kafka_config() -> dict:
    """Read Kafka config for OTEL exporters from app config (canonical source).

    Falls back to direct env-var reading if the app config is unavailable
    (e.g. during early boot or in isolated tests).
    """
    try:
        from config.config import get_config
        kafka_cfg = get_config().get("kafka", {})
        security = kafka_cfg.get("security", {})
        return {
            "bootstrap_servers": kafka_cfg.get("bootstrapServers", "localhost:9092"),
            "security_protocol": security.get("protocol", "PLAINTEXT"),
            "sasl_mechanism": security.get("saslMechanism", "PLAIN"),
            "sasl_username": security.get("saslUsername") or None,
            "sasl_password": security.get("saslPassword") or None,
            "topic_traces": kafka_cfg.get("otelTopicTraces") or os.getenv("KAFKA_TOPIC_TRACES", "otel-traces"),
            "topic_logs": kafka_cfg.get("otelTopicLogs") or os.getenv("KAFKA_TOPIC_LOGS", "otel-logs"),
            "topic_metrics": kafka_cfg.get("otelTopicMetrics") or os.getenv("KAFKA_TOPIC_METRICS", "otel-metrics"),
        }
    except Exception:
        # Fallback to direct env vars if config is unavailable
        return {
            "bootstrap_servers": os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
            "security_protocol": os.getenv("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"),
            "sasl_mechanism": os.getenv("KAFKA_SASL_MECHANISM", "PLAIN"),
            "sasl_username": os.getenv("KAFKA_SASL_USERNAME") or None,
            "sasl_password": os.getenv("KAFKA_SASL_PASSWORD") or None,
            "topic_traces": os.getenv("KAFKA_TOPIC_TRACES", "otel-traces"),
            "topic_logs": os.getenv("KAFKA_TOPIC_LOGS", "otel-logs"),
            "topic_metrics": os.getenv("KAFKA_TOPIC_METRICS", "otel-metrics"),
        }


def _otlp_span_exporter():
    protocol = os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc")
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")
    if protocol == "http/protobuf":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        return OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces")
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    grpc_endpoint = endpoint.removeprefix("http://").removeprefix("https://")
    return OTLPSpanExporter(endpoint=grpc_endpoint, insecure=True)


def _otlp_metric_exporter():
    protocol = os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc")
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")
    if protocol == "http/protobuf":
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        return OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics")
    from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
    grpc_endpoint = endpoint.removeprefix("http://").removeprefix("https://")
    return OTLPMetricExporter(endpoint=grpc_endpoint, insecure=True)


def _otlp_log_exporter():
    protocol = os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc")
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")
    if protocol == "http/protobuf":
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        return OTLPLogExporter(endpoint=f"{endpoint}/v1/logs")
    from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
    grpc_endpoint = endpoint.removeprefix("http://").removeprefix("https://")
    return OTLPLogExporter(endpoint=grpc_endpoint, insecure=True)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def init_otel():
    """Initialise OpenTelemetry (traces, metrics, logs).  Safe to call repeatedly."""
    global _otel_initialized
    if _otel_initialized:
        return

    # ---- Inject trace-context into every Python log record ----
    try:
        from opentelemetry.instrumentation.logging import LoggingInstrumentor
        LoggingInstrumentor().instrument(set_logging_format=False)
    except ImportError:
        pass

    _setup_console_logging()

    if os.getenv("OTEL_ENABLED", "true").lower() != "true":
        logging.getLogger(__name__).info("OTEL is disabled (OTEL_ENABLED != true)")
        _otel_initialized = True
        return

    # -- lazy imports so the core app still boots without OTEL SDK -----------
    from opentelemetry import trace, metrics as otel_metrics
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import (
        ConsoleMetricExporter,
        PeriodicExportingMetricReader,
    )
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import (
        BatchLogRecordProcessor,
        ConsoleLogExporter,
    )
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.sdk.resources import Resource

    resource = Resource.create(
        {
            "service.name": os.getenv("OTEL_SERVICE_NAME", "control-plane-api"),
            "service.version": "1.0.0",
            "deployment.environment": os.getenv("OTEL_ENVIRONMENT", "local"),
        }
    )

    # ---- Traces -----------------------------------------------------------
    tracer_provider = TracerProvider(resource=resource)
    for name in _parse_exporters("OTEL_TRACES_EXPORTER"):
        if name == "console":
            tracer_provider.add_span_processor(
                BatchSpanProcessor(ConsoleSpanExporter())
            )
        elif name == "otlp":
            tracer_provider.add_span_processor(
                BatchSpanProcessor(_otlp_span_exporter())
            )
        elif name == "kafka":
            import importlib.util
            if importlib.util.find_spec("confluent_kafka") is None:
                logging.getLogger(__name__).warning(
                    "Skipping Kafka trace exporter: confluent-kafka not installed. "
                    "Run: pip install confluent-kafka"
                )
            else:
                from config.otel_kafka_exporter import KafkaSpanExporter
                cfg = _get_kafka_config()
                tracer_provider.add_span_processor(
                    BatchSpanProcessor(
                        KafkaSpanExporter(
                            cfg["bootstrap_servers"],
                            cfg["topic_traces"],
                            sasl_username=cfg["sasl_username"],
                            sasl_password=cfg["sasl_password"],
                            security_protocol=cfg["security_protocol"],
                            sasl_mechanism=cfg["sasl_mechanism"],
                        )
                    )
                )
    trace.set_tracer_provider(tracer_provider)

    # ---- Metrics ----------------------------------------------------------
    readers = []
    for name in _parse_exporters("OTEL_METRICS_EXPORTER"):
        if name == "console":
            readers.append(PeriodicExportingMetricReader(ConsoleMetricExporter()))
        elif name == "otlp":
            readers.append(PeriodicExportingMetricReader(_otlp_metric_exporter()))
        elif name == "kafka":
            import importlib.util
            if importlib.util.find_spec("confluent_kafka") is None:
                logging.getLogger(__name__).warning(
                    "Skipping Kafka metric exporter: confluent-kafka not installed. "
                    "Run: pip install confluent-kafka"
                )
            else:
                from config.otel_kafka_exporter import KafkaMetricExporter
                cfg = _get_kafka_config()
                readers.append(
                    PeriodicExportingMetricReader(
                        KafkaMetricExporter(
                            cfg["bootstrap_servers"],
                            cfg["topic_metrics"],
                            sasl_username=cfg["sasl_username"],
                            sasl_password=cfg["sasl_password"],
                            security_protocol=cfg["security_protocol"],
                            sasl_mechanism=cfg["sasl_mechanism"],
                        )
                    )
                )
    if readers:
        otel_metrics.set_meter_provider(
            MeterProvider(resource=resource, metric_readers=readers)
        )

    # ---- Logs -------------------------------------------------------------
    log_provider = LoggerProvider(resource=resource)

    # ---- X-Ray log correlation (opt-in: OTEL_XRAY_LOG_CORRELATION=true) ---
    # Adds aws.xray.trace_id to every log record so ADOT / CloudWatch Logs
    # Insights can join logs to X-Ray traces.
    #
    # Off by default – set OTEL_XRAY_LOG_CORRELATION=true to enable.
    # When disabled this block is never executed so there is zero overhead.
    #
    # When enabled the attribute is injected before any exporter processor
    # queues the record, so every configured exporter (Kafka, OTLP, console)
    # receives the enriched record automatically.  The standard trace_id field
    # is never modified, so existing consumers are unaffected.
    if os.getenv("OTEL_XRAY_LOG_CORRELATION", "false").lower() == "true":
        from opentelemetry.sdk._logs import LogRecordProcessor as _LogRecordProcessor

        class _XRayTraceIdProcessor(_LogRecordProcessor):
            """Injects aws.xray.trace_id into every log record.

            Converts the 32-hex OTEL trace ID to the X-Ray segment format:
                1-{first 8 hex chars (epoch)}-{remaining 24 hex chars (unique)}
            Records with no active trace (all-zero trace_id) are left unchanged.
            """

            def on_emit(self, log_data) -> None:
                trace_id = log_data.log_record.trace_id
                if trace_id and trace_id != 0:
                    hex_id = format(trace_id, "032x")
                    log_data.log_record.attributes["aws.xray.trace_id"] = (
                        f"1-{hex_id[:8]}-{hex_id[8:]}"
                    )

            def shutdown(self) -> None:
                pass

            def force_flush(self, timeout_millis: int = 30000) -> bool:
                return True

        log_provider.add_log_record_processor(_XRayTraceIdProcessor())
        logging.getLogger(__name__).info(
            "X-Ray log correlation enabled (aws.xray.trace_id will be injected into log records)"
        )

    log_exporters = _parse_exporters("OTEL_LOGS_EXPORTER")
    for name in log_exporters:
        if name == "console":
            log_provider.add_log_record_processor(
                BatchLogRecordProcessor(ConsoleLogExporter())
            )
        elif name == "otlp":
            log_provider.add_log_record_processor(
                BatchLogRecordProcessor(_otlp_log_exporter())
            )
        elif name == "kafka":
            import importlib.util
            if importlib.util.find_spec("confluent_kafka") is None:
                logging.getLogger(__name__).warning(
                    "Skipping Kafka log exporter: confluent-kafka not installed. "
                    "Run: pip install confluent-kafka"
                )
            else:
                from config.otel_kafka_exporter import KafkaLogExporter
                cfg = _get_kafka_config()
                log_provider.add_log_record_processor(
                    BatchLogRecordProcessor(
                        KafkaLogExporter(
                            cfg["bootstrap_servers"],
                            cfg["topic_logs"],
                            sasl_username=cfg["sasl_username"],
                            sasl_password=cfg["sasl_password"],
                            security_protocol=cfg["security_protocol"],
                            sasl_mechanism=cfg["sasl_mechanism"],
                        )
                    )
                )

    # Register globally so the SDK installs an atexit handler that flushes
    # buffered log records on process exit (same mechanism TracerProvider uses).
    set_logger_provider(log_provider)

    # Bridge stdlib logging → OTEL log exporters
    if log_exporters:
        otel_handler = LoggingHandler(
            level=logging.NOTSET, logger_provider=log_provider
        )
        logging.getLogger().addHandler(otel_handler)

    # ---- Auto-instrument outbound HTTP (requests library) -----------------
    try:
        from opentelemetry.instrumentation.requests import RequestsInstrumentor
        RequestsInstrumentor().instrument()
    except ImportError:
        pass

    _otel_initialized = True
    logging.getLogger(__name__).info("OpenTelemetry initialized (traces, metrics, logs)")


def get_tracer(name: str = __name__):
    """Return an OTEL tracer (proxy – safe to call before init_otel)."""
    from opentelemetry import trace
    return trace.get_tracer(name)


def get_meter(name: str = __name__):
    """Return an OTEL meter (proxy – safe to call before init_otel)."""
    from opentelemetry import metrics
    return metrics.get_meter(name)
