"""
Tests for config.otel_config and config.otel_kafka_exporter modules.
"""
import os
import pytest
from unittest.mock import patch, MagicMock, call


# ---------------------------------------------------------------------------
# _get_kafka_config
# ---------------------------------------------------------------------------

class TestGetKafkaConfig:
    """Tests for _get_kafka_config – verifies it reads from app config."""

    def test_reads_from_app_config(self):
        """_get_kafka_config returns values sourced from config.config."""
        mock_cfg = {
            "kafka": {
                "bootstrapServers": "broker:9092",
                "security": {
                    "protocol": "SASL_PLAINTEXT",
                    "saslMechanism": "PLAIN",
                    "saslUsername": "user1",
                    "saslPassword": "secret",
                },
            }
        }
        with patch("config.otel_config.os.getenv", wraps=os.getenv), \
             patch("config.config.get_config", return_value=mock_cfg):
            from config.otel_config import _get_kafka_config
            cfg = _get_kafka_config()

        assert cfg["bootstrap_servers"] == "broker:9092"
        assert cfg["security_protocol"] == "SASL_PLAINTEXT"
        assert cfg["sasl_mechanism"] == "PLAIN"
        assert cfg["sasl_username"] == "user1"
        assert cfg["sasl_password"] == "secret"

    def test_default_topics_from_env(self):
        """Topic names fall back to env vars / defaults when not in app config."""
        mock_cfg = {"kafka": {"bootstrapServers": "b:9092", "security": {}}}
        with patch("config.otel_config.os.getenv") as mock_getenv, \
             patch("config.config.get_config", return_value=mock_cfg):
            mock_getenv.side_effect = lambda k, d=None: {
                "KAFKA_TOPIC_TRACES": "my-traces",
                "KAFKA_TOPIC_LOGS": "my-logs",
                "KAFKA_TOPIC_METRICS": "my-metrics",
            }.get(k, d)

            from config.otel_config import _get_kafka_config
            cfg = _get_kafka_config()

        assert cfg["topic_traces"] == "my-traces"
        assert cfg["topic_logs"] == "my-logs"
        assert cfg["topic_metrics"] == "my-metrics"

    def test_fallback_to_env_vars_on_config_error(self):
        """Falls back to env vars when config.config raises an exception."""
        env = {
            "KAFKA_BOOTSTRAP_SERVERS": "fallback:9092",
            "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
            "KAFKA_SASL_MECHANISM": "SCRAM-SHA-256",
            "KAFKA_SASL_USERNAME": "fb_user",
            "KAFKA_SASL_PASSWORD": "fb_pass",
            "KAFKA_TOPIC_TRACES": "fb-traces",
            "KAFKA_TOPIC_LOGS": "fb-logs",
            "KAFKA_TOPIC_METRICS": "fb-metrics",
        }
        with patch("config.config.get_config", side_effect=Exception("unavailable")), \
             patch.dict(os.environ, env):
            import importlib
            import config.otel_config
            importlib.reload(config.otel_config)
            cfg = config.otel_config._get_kafka_config()

        assert cfg["bootstrap_servers"] == "fallback:9092"
        assert cfg["security_protocol"] == "SASL_SSL"
        assert cfg["sasl_mechanism"] == "SCRAM-SHA-256"
        assert cfg["sasl_username"] == "fb_user"
        assert cfg["sasl_password"] == "fb_pass"

    def test_empty_sasl_username_becomes_none(self):
        """Empty string saslUsername converts to None so SASL is not activated."""
        mock_cfg = {
            "kafka": {
                "bootstrapServers": "b:9092",
                "security": {
                    "protocol": "PLAINTEXT",
                    "saslMechanism": "PLAIN",
                    "saslUsername": "",   # empty string
                    "saslPassword": "",
                },
            }
        }
        with patch("config.config.get_config", return_value=mock_cfg):
            from config.otel_config import _get_kafka_config
            cfg = _get_kafka_config()

        assert cfg["sasl_username"] is None
        assert cfg["sasl_password"] is None


# ---------------------------------------------------------------------------
# _build_producer
# ---------------------------------------------------------------------------

class TestBuildProducer:
    """Tests for _build_producer in otel_kafka_exporter."""

    def test_plaintext_no_sasl(self):
        """PLAINTEXT protocol – no SASL keys added to conf."""
        mock_producer_cls = MagicMock()
        with patch("config.otel_kafka_exporter.Producer", mock_producer_cls):
            from config.otel_kafka_exporter import _build_producer
            _build_producer("broker:9092", security_protocol="PLAINTEXT")

        conf = mock_producer_cls.call_args[0][0]
        assert conf["security.protocol"] == "PLAINTEXT"
        assert "sasl.username" not in conf
        assert "sasl.mechanism" not in conf

    def test_sasl_plaintext_with_credentials(self):
        """SASL_PLAINTEXT with credentials → SASL keys present."""
        mock_producer_cls = MagicMock()
        with patch("config.otel_kafka_exporter.Producer", mock_producer_cls):
            from config.otel_kafka_exporter import _build_producer
            _build_producer(
                "broker:9092",
                sasl_username="u",
                sasl_password="p",
                security_protocol="SASL_PLAINTEXT",
                sasl_mechanism="PLAIN",
            )

        conf = mock_producer_cls.call_args[0][0]
        assert conf["security.protocol"] == "SASL_PLAINTEXT"
        assert conf["sasl.mechanism"] == "PLAIN"
        assert conf["sasl.username"] == "u"
        assert conf["sasl.password"] == "p"

    def test_sasl_ssl_with_credentials(self):
        """SASL_SSL also triggers SASL key injection."""
        mock_producer_cls = MagicMock()
        with patch("config.otel_kafka_exporter.Producer", mock_producer_cls):
            from config.otel_kafka_exporter import _build_producer
            _build_producer(
                "broker:9093",
                sasl_username="u",
                sasl_password="p",
                security_protocol="SASL_SSL",
                sasl_mechanism="SCRAM-SHA-256",
            )

        conf = mock_producer_cls.call_args[0][0]
        assert conf["security.protocol"] == "SASL_SSL"
        assert conf["sasl.mechanism"] == "SCRAM-SHA-256"

    def test_sasl_not_injected_without_credentials(self):
        """SASL_PLAINTEXT without matching credentials – SASL keys omitted."""
        mock_producer_cls = MagicMock()
        with patch("config.otel_kafka_exporter.Producer", mock_producer_cls):
            from config.otel_kafka_exporter import _build_producer
            _build_producer(
                "broker:9092",
                sasl_username=None,
                sasl_password=None,
                security_protocol="SASL_PLAINTEXT",
            )

        conf = mock_producer_cls.call_args[0][0]
        assert "sasl.username" not in conf

    def test_returns_none_on_import_error(self):
        """Returns None when confluent_kafka is not installed."""
        with patch("config.otel_kafka_exporter.Producer", side_effect=ImportError):
            from config.otel_kafka_exporter import _build_producer

            # Need to force re-import of Producer inside the function
            import builtins
            real_import = builtins.__import__

            def mock_import(name, *args, **kwargs):
                if name == "confluent_kafka":
                    raise ImportError
                return real_import(name, *args, **kwargs)

            with patch("builtins.__import__", side_effect=mock_import):
                result = _build_producer("broker:9092")
            assert result is None

    def test_returns_none_on_producer_exception(self):
        """Returns None (not raises) when Producer() raises."""
        with patch("config.otel_kafka_exporter.Producer", side_effect=Exception("connect fail")):
            from config.otel_kafka_exporter import _build_producer
            result = _build_producer("bad:9092")
        assert result is None


# ---------------------------------------------------------------------------
# KafkaSpanExporter
# ---------------------------------------------------------------------------

class TestKafkaSpanExporter:
    """Tests for KafkaSpanExporter."""

    def _make_span(self):
        span = MagicMock()
        span.context.trace_id = 0xDEADBEEF
        span.context.span_id = 0xCAFE
        span.parent = None
        span.name = "test-span"
        span.kind = "SpanKind.SERVER"
        span.start_time = 1000
        span.end_time = 2000
        span.status.status_code = "OK"
        span.status.description = None
        span.attributes = {"http.method": "GET"}
        span.events = []
        return span

    def test_export_success(self):
        """Successful export returns SUCCESS and produces one OTLP JSON message."""
        from opentelemetry.sdk.trace.export import SpanExportResult

        mock_producer = MagicMock()
        mock_producer.flush.return_value = 0

        with patch("config.otel_kafka_exporter._build_producer", return_value=mock_producer), \
             patch("config.otel_kafka_exporter._encode_spans", return_value=MagicMock()), \
             patch("config.otel_kafka_exporter._to_otlp_json_bytes", return_value=b'{"resourceSpans":[]}'):
            from config.otel_kafka_exporter import KafkaSpanExporter
            exporter = KafkaSpanExporter("broker:9092", security_protocol="PLAINTEXT")
            result = exporter.export([self._make_span()])

        assert result == SpanExportResult.SUCCESS
        mock_producer.produce.assert_called_once()

    def test_export_returns_failure_with_no_producer(self):
        """Returns FAILURE when the producer could not be created."""
        from opentelemetry.sdk.trace.export import SpanExportResult

        with patch("config.otel_kafka_exporter._build_producer", return_value=None):
            from config.otel_kafka_exporter import KafkaSpanExporter
            exporter = KafkaSpanExporter("broker:9092")
            result = exporter.export([self._make_span()])

        assert result == SpanExportResult.FAILURE

    def test_forwards_security_params(self):
        """__init__ forwards security_protocol and sasl_mechanism to _build_producer."""
        with patch("config.otel_kafka_exporter._build_producer") as mock_build:
            from config.otel_kafka_exporter import KafkaSpanExporter
            KafkaSpanExporter(
                "b:9092", sasl_username="u", sasl_password="p",
                security_protocol="SASL_PLAINTEXT", sasl_mechanism="PLAIN",
            )
        mock_build.assert_called_once_with(
            "b:9092", "u", "p",
            security_protocol="SASL_PLAINTEXT", sasl_mechanism="PLAIN",
        )


# ---------------------------------------------------------------------------
# KafkaLogExporter
# ---------------------------------------------------------------------------

class TestKafkaLogExporter:
    """Tests for KafkaLogExporter."""

    def _make_log_data(self):
        log_data = MagicMock()
        lr = log_data.log_record
        lr.timestamp = 999
        lr.severity_text = "INFO"
        lr.severity_number = 9
        lr.body = "test log"
        lr.attributes = {}
        lr.trace_id = 0xABC
        lr.span_id = 0x123
        lr.resource = None
        return log_data

    def test_export_success(self):
        from opentelemetry.sdk._logs.export import LogExportResult

        mock_producer = MagicMock()
        with patch("config.otel_kafka_exporter._build_producer", return_value=mock_producer), \
             patch("config.otel_kafka_exporter._encode_logs", return_value=MagicMock()), \
             patch("config.otel_kafka_exporter._to_otlp_json_bytes", return_value=b'{"resourceLogs":[]}'):
            from config.otel_kafka_exporter import KafkaLogExporter
            exporter = KafkaLogExporter("broker:9092", security_protocol="SASL_PLAINTEXT")
            result = exporter.export([self._make_log_data()])

        assert result == LogExportResult.SUCCESS

    def test_export_failure_no_producer(self):
        from opentelemetry.sdk._logs.export import LogExportResult

        with patch("config.otel_kafka_exporter._build_producer", return_value=None):
            from config.otel_kafka_exporter import KafkaLogExporter
            exporter = KafkaLogExporter("broker:9092")
            result = exporter.export([self._make_log_data()])

        assert result == LogExportResult.FAILURE

    def test_forwards_security_params(self):
        with patch("config.otel_kafka_exporter._build_producer") as mock_build:
            from config.otel_kafka_exporter import KafkaLogExporter
            KafkaLogExporter(
                "b:9092", sasl_username="u", sasl_password="p",
                security_protocol="SASL_PLAINTEXT", sasl_mechanism="PLAIN",
            )
        mock_build.assert_called_once_with(
            "b:9092", "u", "p",
            security_protocol="SASL_PLAINTEXT", sasl_mechanism="PLAIN",
        )


# ---------------------------------------------------------------------------
# KafkaMetricExporter
# ---------------------------------------------------------------------------

class TestKafkaMetricExporter:
    """Tests for KafkaMetricExporter."""

    def _make_metrics_data(self):
        dp = MagicMock()
        dp.attributes = {"env": "test"}
        dp.time_unix_nano = 123456
        dp.value = 42

        metric = MagicMock()
        metric.name = "test.counter"
        metric.description = "desc"
        metric.unit = "1"
        metric.data.data_points = [dp]

        scope_metrics = MagicMock()
        scope_metrics.metrics = [metric]

        resource_metrics = MagicMock()
        resource_metrics.scope_metrics = [scope_metrics]
        resource_metrics.resource = None

        md = MagicMock()
        md.resource_metrics = [resource_metrics]
        return md

    def test_export_success(self):
        from opentelemetry.sdk.metrics.export import MetricExportResult

        mock_producer = MagicMock()
        with patch("config.otel_kafka_exporter._build_producer", return_value=mock_producer), \
             patch("config.otel_kafka_exporter._encode_metrics", return_value=MagicMock()), \
             patch("config.otel_kafka_exporter._to_otlp_json_bytes", return_value=b'{"resourceMetrics":[]}'):
            from config.otel_kafka_exporter import KafkaMetricExporter
            exporter = KafkaMetricExporter("broker:9092", security_protocol="PLAINTEXT")
            result = exporter.export(self._make_metrics_data())

        assert result == MetricExportResult.SUCCESS

    def test_export_failure_no_producer(self):
        from opentelemetry.sdk.metrics.export import MetricExportResult

        with patch("config.otel_kafka_exporter._build_producer", return_value=None):
            from config.otel_kafka_exporter import KafkaMetricExporter
            exporter = KafkaMetricExporter("broker:9092")
            result = exporter.export(self._make_metrics_data())

        assert result == MetricExportResult.FAILURE

    def test_forwards_security_params(self):
        with patch("config.otel_kafka_exporter._build_producer") as mock_build:
            from config.otel_kafka_exporter import KafkaMetricExporter
            KafkaMetricExporter(
                "b:9092", sasl_username="u", sasl_password="p",
                security_protocol="SASL_SSL", sasl_mechanism="SCRAM-SHA-256",
            )
        mock_build.assert_called_once_with(
            "b:9092", "u", "p",
            security_protocol="SASL_SSL", sasl_mechanism="SCRAM-SHA-256",
        )

    def test_force_flush(self):
        mock_producer = MagicMock()
        with patch("config.otel_kafka_exporter._build_producer", return_value=mock_producer):
            from config.otel_kafka_exporter import KafkaMetricExporter
            exporter = KafkaMetricExporter("b:9092")
            result = exporter.force_flush(5000)

        assert result is True
        mock_producer.flush.assert_called_with(timeout=5.0)


# ---------------------------------------------------------------------------
# _parse_exporters
# ---------------------------------------------------------------------------

class TestParseExporters:
    """Tests for _parse_exporters."""

    def test_none_string_returns_empty(self):
        with patch.dict(os.environ, {"OTEL_LOGS_EXPORTER": "none"}):
            from config.otel_config import _parse_exporters
            assert _parse_exporters("OTEL_LOGS_EXPORTER") == []

    def test_single_kafka(self):
        with patch.dict(os.environ, {"OTEL_TRACES_EXPORTER": "kafka"}):
            from config.otel_config import _parse_exporters
            assert _parse_exporters("OTEL_TRACES_EXPORTER") == ["kafka"]

    def test_comma_separated(self):
        with patch.dict(os.environ, {"OTEL_TRACES_EXPORTER": "kafka,otlp"}):
            from config.otel_config import _parse_exporters
            assert _parse_exporters("OTEL_TRACES_EXPORTER") == ["kafka", "otlp"]

    def test_missing_env_var_uses_default(self):
        env_without_key = {k: v for k, v in os.environ.items() if k != "OTEL_TRACES_EXPORTER"}
        with patch.dict(os.environ, env_without_key, clear=True):
            from config.otel_config import _parse_exporters
            assert _parse_exporters("OTEL_TRACES_EXPORTER", default="none") == []


# ---------------------------------------------------------------------------
# _b64_to_hex  /  _fix_otlp_ids
# ---------------------------------------------------------------------------

class TestOtlpIdNormalisation:
    """Tests for _b64_to_hex and _fix_otlp_ids."""

    def test_b64_to_hex_trace_id(self):
        """16-byte base64 → 32-char hex (traceId)."""
        from config.otel_kafka_exporter import _b64_to_hex
        import base64
        raw = bytes.fromhex("b075ede2027ade267b971677f5e0632a")
        b64 = base64.b64encode(raw).decode()
        assert _b64_to_hex(b64) == "b075ede2027ade267b971677f5e0632a"

    def test_b64_to_hex_span_id(self):
        """8-byte base64 → 16-char hex (spanId)."""
        from config.otel_kafka_exporter import _b64_to_hex
        import base64
        raw = bytes.fromhex("f1a416d3af1fd815")
        b64 = base64.b64encode(raw).decode()
        assert _b64_to_hex(b64) == "f1a416d3af1fd815"

    def test_b64_to_hex_passthrough_on_decode_error(self):
        """Returns the original string unchanged when base64 decoding raises."""
        from config.otel_kafka_exporter import _b64_to_hex
        with patch("config.otel_kafka_exporter.base64.b64decode", side_effect=Exception("bad input")):
            assert _b64_to_hex("some=value") == "some=value"

    def test_b64_to_hex_empty_string(self):
        from config.otel_kafka_exporter import _b64_to_hex
        assert _b64_to_hex("") == ""

    def test_fix_otlp_ids_converts_base64_fields(self):
        """base64 traceId/spanId/parentSpanId are converted to hex."""
        from config.otel_kafka_exporter import _fix_otlp_ids
        import base64
        trace_hex = "b075ede2027ade267b971677f5e0632a"
        span_hex = "f1a416d3af1fd815"
        payload = {
            "resourceSpans": [{
                "scopeSpans": [{
                    "spans": [{
                        "traceId": base64.b64encode(bytes.fromhex(trace_hex)).decode(),
                        "spanId": base64.b64encode(bytes.fromhex(span_hex)).decode(),
                        "parentSpanId": base64.b64encode(bytes.fromhex(span_hex)).decode(),
                        "name": "test",
                    }]
                }]
            }]
        }
        result = _fix_otlp_ids(payload)
        span = result["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        assert span["traceId"] == trace_hex
        assert span["spanId"] == span_hex
        assert span["parentSpanId"] == span_hex

    def test_fix_otlp_ids_leaves_hex_fields_unchanged(self):
        """Already-hex IDs (no base64 indicators) are not modified."""
        from config.otel_kafka_exporter import _fix_otlp_ids
        payload = {"traceId": "b075ede2027ade267b971677f5e0632a", "name": "x"}
        result = _fix_otlp_ids(payload)
        assert result["traceId"] == "b075ede2027ade267b971677f5e0632a"

    def test_to_otlp_json_bytes_produces_hex_ids(self):
        """_to_otlp_json_bytes replaces base64 IDs with hex in the final output."""
        import json, base64
        from config.otel_kafka_exporter import _to_otlp_json_bytes
        trace_hex = "b075ede2027ade267b971677f5e0632a"
        span_hex = "f1a416d3af1fd815"
        b64_trace = base64.b64encode(bytes.fromhex(trace_hex)).decode()
        b64_span = base64.b64encode(bytes.fromhex(span_hex)).decode()
        fake_json = json.dumps({
            "resourceSpans": [{"scopeSpans": [{"spans": [{
                "traceId": b64_trace,
                "spanId": b64_span,
            }]}]}]
        })
        mock_proto = MagicMock()
        with patch("config.otel_kafka_exporter._MessageToJson", return_value=fake_json):
            result = json.loads(_to_otlp_json_bytes(mock_proto))
        span = result["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        assert span["traceId"] == trace_hex
        assert span["spanId"] == span_hex
