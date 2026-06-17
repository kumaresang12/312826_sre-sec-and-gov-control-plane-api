import csv
import io
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
import json
from fastapi import HTTPException

from service import evidencePackValidationService as ev


def _iso_csv_line(ts: str, event_type: str) -> str:
    """Build a minimal CSV row for _parse_csv_events unit tests."""
    return f"{ts},{event_type}\n"


_AUDIT_CSV_HEADER = (
    "event_id,event_type,event_version,tenant_id,timestamp,actor_id,"
    "actor_roles,resource_type,resource_id,action,trace_id,"
    "request_id,service,region,previous_event_hash,signature,waiver_ids\n"
)


def _audit_csv_line(ts: str, event_type: str) -> str:
    """Build a full audit-event CSV row with defaults for all columns."""
    return (
        f"00000000-0000-0000-0000-000000000000,{event_type},1.0,tenant-001,"
        f"{ts},actor-001,\"[]\",policy,res-001,evaluate,"
        f"trace-001,req-001,opa,us-east-1,,,\n"
    )


def _audit_csv_with_waiver_values(waiver_ids: str = "") -> bytes:
    """Build a full audit-event CSV with configurable waiver enrichment cells."""
    output = io.StringIO()
    fieldnames = [
        "event_id", "event_type", "event_version", "tenant_id", "timestamp",
        "actor_id", "actor_roles", "resource_type", "resource_id", "action",
        "trace_id", "request_id", "service", "region",
        "previous_event_hash", "signature", "waiver_ids",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerow({
        "event_id": "00000000-0000-0000-0000-000000000000",
        "event_type": "auth.denied",
        "event_version": "1.0",
        "tenant_id": "tenant-001",
        "timestamp": "2026-01-01T00:00:00Z",
        "actor_id": "actor-001",
        "actor_roles": "[]",
        "resource_type": "policy",
        "resource_id": "res-001",
        "action": "evaluate",
        "trace_id": "trace-001",
        "request_id": "req-001",
        "service": "opa",
        "region": "us-east-1",
        "previous_event_hash": "",
        "signature": "",
        "waiver_ids": waiver_ids,
    })
    return output.getvalue().encode("utf-8")


def _context(**overrides):
    defaults = {
        "control_id": "C-1",
        "item_ids": [],
        "csv_paths": ["control-C-1/evidence.csv"],
        "csv_cache": {},
        "events_by_csv": {},
        "timestamps": [],
        "required_defs": [],
        "time_start": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "time_end": datetime(2026, 1, 2, tzinfo=timezone.utc),
    }
    defaults.update(overrides)
    return ev.ValidationContext(**defaults)


def test__parse_datetime_iso_z_string_returns_utc_datetime():
    dt = ev._parse_datetime("2026-01-01T00:00:00Z", name="start")
    assert dt.tzinfo == timezone.utc
    assert dt.isoformat() == "2026-01-01T00:00:00+00:00"


def test__parse_datetime_naive_datetime_returns_utc_aware_datetime():
    dt = ev._parse_datetime(datetime(2026, 1, 1, 0, 0, 0), name="start")
    assert dt.tzinfo == timezone.utc


def test__parse_datetime_invalid_type_raises_value_error():
    with pytest.raises(ValueError, match="must be a datetime or ISO string"):
        ev._parse_datetime(123, name="start")


def test__make_finding_builds_dict_with_required_keys():
    
    finding = ev._make_finding("VAL001", "ERROR", "missing", "C-1")
    assert finding == {
        "rule_id": "VAL001",
        "severity": "ERROR",
        "message": "missing",
        "control_id": "C-1",
    }


def test__apply_strict_mode_promotes_warning_findings_to_errors():
    findings = [
        ev._make_finding("VAL004", "WARNING", "gap found", "C-1"),
        ev._make_finding("VAL005", "ERROR", "outside window", "C-1"),
    ]

    promoted = ev._apply_strict_mode(findings, strict_mode=True)

    assert promoted[0]["severity"] == "ERROR"
    assert promoted[1]["severity"] == "ERROR"


def test__parse_csv_events_valid_rows_returns_events_without_errors():
    csv_bytes = (
        "timestamp,event_type\n"
        + _iso_csv_line("2026-01-01T00:00:00Z", "auth.denied")
    ).encode("utf-8")

    events, errors = ev._parse_csv_events(csv_bytes)
    assert len(events) == 1
    assert errors == []
    assert events[0]["event_type"] == "auth.denied"


def test__parse_csv_events_missing_required_fields_returns_row_errors():
    csv_bytes = (
        "timestamp,event_type\n"
        + _iso_csv_line("", "auth.denied")
        + _iso_csv_line("2026-01-01T00:00:00Z", "")
    ).encode("utf-8")

    events, errors = ev._parse_csv_events(csv_bytes)
    assert events == []
    assert any("missing timestamp" in error for error in errors)
    assert any("missing event_type" in error for error in errors)


def test__parse_csv_events_invalid_timestamp_returns_error_and_skips_row():
    csv_bytes = "timestamp,event_type\nbad-timestamp,auth.denied\n".encode("utf-8")
    events, errors = ev._parse_csv_events(csv_bytes)
    assert events == []
    assert any("invalid timestamp" in error for error in errors)


def test__normalize_expected_controls_valid_input_returns_normalized_definitions():
    controls = [
        {
            "control_id": "C-1",
            "required_evidence": [
                {
                    "type": "audit_event",
                    "pattern": "auth.*",
                    "filename": "evidence_access",
                },
                {"type": "artifact", "pattern": "ignored"},
            ],
        }
    ]
    normalized = ev._normalize_expected_controls(controls)
    assert len(normalized) == 1
    assert normalized[0].control_id == "C-1"
    assert len(normalized[0].required_audit_evidence) == 1
    assert normalized[0].required_audit_evidence[0].pattern == "auth.*"
    assert normalized[0].required_audit_evidence[0].filename == "evidence_access"


def test__normalize_expected_controls_missing_control_id_raises_value_error():
    with pytest.raises(ValueError, match="must include control_id"):
        ev._normalize_expected_controls([{"required_evidence": []}])


def test__normalize_expected_controls_missing_filename_raises_value_error():
    controls = [
        {
            "control_id": "C-1",
            "required_evidence": [{"type": "audit_event", "pattern": "auth.*"}],
        }
    ]
    with pytest.raises(ValueError, match="requires a non-empty filename"):
        ev._normalize_expected_controls(controls)


def test__normalize_expected_controls_multiple_audit_event_entries_returns_multiple_definitions():
    controls = [
        {
            "control_id": "C-1",
            "required_evidence": [
                {"type": "audit_event", "pattern": "auth.*", "filename": "evidence_access"},
                {"type": "audit_event", "pattern": "auth.login", "filename": "evidence_login"},
            ],
        }
    ]
    normalized = ev._normalize_expected_controls(controls)
    assert [entry.filename for entry in normalized[0].required_audit_evidence] == [
        "evidence_access",
        "evidence_login",
    ]


def test__choose_control_csv_path_when_required_filename_exists_returns_matching_files():
    required_defs = [ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="evidence_access",
    )]
    result = ev._choose_control_csv_path(
        ["control-1/readme.txt", "control-1/evidence_access.csv", "control-1/other.csv"],
        required_defs,
    )
    assert result == ["control-1/evidence_access.csv"]


def test__choose_control_csv_path_when_required_filename_includes_csv_still_matches():
    required_defs = [ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="evidence_access.csv",
    )]
    result = ev._choose_control_csv_path(
        ["control-1/readme.txt", "control-1/evidence_access.csv", "control-1/other.csv"],
        required_defs,
    )
    assert result == ["control-1/evidence_access.csv"]


def test__choose_control_csv_path_when_required_filename_missing_returns_empty_list():
    required_defs = [ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="not_present",
    )]
    result = ev._choose_control_csv_path(
        ["control-1/readme.txt", "control-1/evidence_access.csv", "control-1/other.csv"],
        required_defs,
    )
    assert result == []


def test__choose_control_csv_path_when_multiple_required_filenames_exist_returns_all_matches():
    required_defs = [
        ev.RequiredAuditEvidence(pattern="auth.*", filename="allow_events"),
        ev.RequiredAuditEvidence(pattern="auth.login", filename="deny_events.csv"),
    ]
    result = ev._choose_control_csv_path(
        ["control-1/allow_events.csv", "control-1/deny_events.csv", "control-1/other.csv"],
        required_defs,
    )
    assert result == ["control-1/allow_events.csv", "control-1/deny_events.csv"]


def test__choose_control_csv_path_when_required_filename_is_absent_returns_empty_list():
    result = ev._choose_control_csv_path(["control-1/a.csv", "control-1/b.csv"])
    assert result == []


def test__choose_control_csv_path_when_no_csv_files_returns_empty_list():
    assert ev._choose_control_csv_path(["control-1/readme.md"]) == []


def test__get_control_csv_paths_without_required_filename_returns_empty_list():
    entries = [
        "control-C-1/evidence.csv",
        "control-C-2/evidence.csv",
        "control-C-1/readme.md",
    ]
    assert ev._get_control_csv_paths("C-1", entries) == []


def test__get_control_csv_paths_uses_required_filenames_for_selection():
    entries = [
        "control-C-1/evidence.csv",
        "control-C-1/activity.csv",
        "control-C-2/activity.csv",
    ]
    required_defs = [ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="activity",
    )]
    assert ev._get_control_csv_paths("C-1", entries, required_defs) == ["control-C-1/activity.csv"]


def test__run_val001_all_present_returns_no_findings():
    required = ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence_access")
    ctx = _context(
        control_id="C-1",
        required_defs=[required],
        csv_paths=["control-C-1/evidence_access.csv"],
        item_ids=[uuid.uuid4()],
    )
    assert ev._run_val001(ctx) == []


def test__run_val001_missing_csv_returns_error():
    required = ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence_access")
    ctx = _context(
        control_id="C-1",
        required_defs=[required],
        csv_paths=[],
        item_ids=[uuid.uuid4()],
    )
    findings = ev._run_val001(ctx)
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "VAL001"
    assert "missing required CSVs" in findings[0]["message"]


def test__run_val001_no_required_defs_returns_error():
    ctx = _context(control_id="C-1", required_defs=[], item_ids=[uuid.uuid4()])
    findings = ev._run_val001(ctx)
    assert len(findings) == 1
    assert "No required evidence definitions" in findings[0]["message"]


def test__run_val001_no_items_returns_error():
    required = ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence_access")
    ctx = _context(
        control_id="C-1",
        required_defs=[required],
        csv_paths=["control-C-1/evidence_access.csv"],
        item_ids=[],
    )
    findings = ev._run_val001(ctx)
    assert len(findings) == 1
    assert "No evidence pack items" in findings[0]["message"]


def test__run_val002_currently_returns_no_findings():
    assert ev._run_val002(_context()) == []


def test__run_val003_when_required_event_matches_returns_no_findings():
    required = ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="evidence_access",
    )
    ctx = _context(
        required_defs=[required],
        csv_paths=["control-C-1/evidence_access.csv"],
        events_by_csv={"control-C-1/evidence_access.csv": [{"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc)}]},
    )
    assert ev._run_val003(ctx) == []


def test__run_val003_when_required_event_missing_returns_error_finding():
    required = ev.RequiredAuditEvidence(
        pattern="billing.*",
        filename="evidence_billing",
    )
    ctx = _context(
        required_defs=[required],
        csv_paths=["control-C-1/evidence_billing.csv"],
        events_by_csv={"control-C-1/evidence_billing.csv": [{"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc)}]},
    )
    findings = ev._run_val003(ctx)
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "VAL003"
    assert "billing.*" in findings[0]["message"]


def test__run_val003_when_any_required_event_is_missing_returns_error_per_missing_requirement():
    required_defs = [
        ev.RequiredAuditEvidence(pattern="auth.allow", filename="allow_events"),
        ev.RequiredAuditEvidence(pattern="auth.deny", filename="deny_events"),
    ]
    ctx = _context(
        required_defs=required_defs,
        csv_paths=["control-C-1/allow_events.csv", "control-C-1/deny_events.csv"],
        events_by_csv={
            "control-C-1/allow_events.csv": [{"event_type": "auth.allow", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc)}],
            "control-C-1/deny_events.csv": [],
        },
    )
    findings = ev._run_val003(ctx)
    assert len(findings) == 1
    assert "auth.deny" in findings[0]["message"]


def test__run_val003_csv_missing_audit_columns_returns_error():
    csv_bytes = b"timestamp,event_type\n2026-01-01T00:00:00Z,auth.denied\n"
    csv_path = "control-C-1/evidence.csv"
    required = ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence")
    ctx = _context(
        required_defs=[required],
        csv_paths=[csv_path],
        csv_cache={csv_path: (csv_bytes, [])},
        events_by_csv={csv_path: [{"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc)}]},
    )
    findings = ev._run_val003(ctx)
    column_findings = [f for f in findings if "missing required" in f["message"]]
    assert len(column_findings) == 1
    assert "audit event columns" in column_findings[0]["message"]


def test__run_val003_csv_with_all_audit_columns_passes_column_check():
    csv_bytes = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T00:00:00Z", "auth.denied")
    ).encode("utf-8")
    csv_path = "control-C-1/evidence.csv"
    required = ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence")
    ctx = _context(
        required_defs=[required],
        csv_paths=[csv_path],
        csv_cache={csv_path: (csv_bytes, [])},
        events_by_csv={csv_path: [{"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc)}]},
    )
    findings = ev._run_val003(ctx)
    assert findings == []


def test__run_val003_csv_without_payload_still_passes_column_check():
    csv_bytes = (
        "event_id,event_type,event_version,tenant_id,timestamp,actor_id,"
        "actor_roles,resource_type,resource_id,action,trace_id,request_id,service,"
        "region,previous_event_hash,signature,waiver_ids\n"
        + "00000000-0000-0000-0000-000000000000,auth.denied,1.0,tenant-001,"
        "2026-01-01T00:00:00Z,actor-001,[],policy,res-001,evaluate,trace-001,"
        "req-001,opa,us-east-1,,,\n"
    ).encode("utf-8")
    csv_path = "control-C-1/evidence.csv"
    required = ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence")
    ctx = _context(
        required_defs=[required],
        csv_paths=[csv_path],
        csv_cache={csv_path: (csv_bytes, [])},
        events_by_csv={csv_path: [{"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc)}]},
    )
    findings = ev._run_val003(ctx)
    assert findings == []


def test__run_val003_csv_missing_waiver_ids_returns_error():
    original_columns = [
        "event_id", "event_type", "event_version", "tenant_id", "timestamp",
        "actor_id", "actor_roles", "resource_type", "resource_id", "action",
        "payload", "trace_id", "request_id", "service", "region",
        "previous_event_hash", "signature",
    ]
    csv_bytes = (",".join(original_columns) + "\n").encode("utf-8")
    csv_path = "control-C-1/evidence.csv"
    ctx = _context(
        csv_paths=[csv_path],
        csv_cache={csv_path: (csv_bytes, [])},
    )

    findings = ev._run_val003(ctx)

    assert any(
        finding["rule_id"] == "VAL003"
        and finding["severity"] == "ERROR"
        and "waiver_ids" in finding["message"]
        for finding in findings
    )



def test__run_val003_swapped_files_fails_per_file_not_per_control():
    """If allow.csv has deny events and deny.csv has allow events, VAL003 must fail both."""
    allow_csv_path = "control-C-1/allow_events.csv"
    deny_csv_path = "control-C-1/deny_events.csv"
    allow_csv_bytes = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T01:00:00Z", "auth.deny")
    ).encode("utf-8")
    deny_csv_bytes = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T01:00:00Z", "auth.allow")
    ).encode("utf-8")
    required_defs = [
        ev.RequiredAuditEvidence(pattern="auth.allow", filename="allow_events"),
        ev.RequiredAuditEvidence(pattern="auth.deny", filename="deny_events"),
    ]
    ctx = _context(
        required_defs=required_defs,
        csv_paths=[allow_csv_path, deny_csv_path],
        csv_cache={
            allow_csv_path: (allow_csv_bytes, []),
            deny_csv_path: (deny_csv_bytes, []),
        },
        events_by_csv={
            allow_csv_path: [{"event_type": "auth.deny", "timestamp": datetime(2026, 1, 1, 1, tzinfo=timezone.utc)}],
            deny_csv_path: [{"event_type": "auth.allow", "timestamp": datetime(2026, 1, 1, 1, tzinfo=timezone.utc)}],
        },
    )
    findings = ev._run_val003(ctx)
    pattern_findings = [f for f in findings if "No audit events matched" in f["message"]]
    assert len(pattern_findings) == 2
    patterns_in_findings = {f["message"] for f in pattern_findings}
    assert any("auth.allow" in m for m in patterns_in_findings)
    assert any("auth.deny" in m for m in patterns_in_findings)


def test__run_val004_when_gap_exceeds_24h_returns_warning():
    t1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    t2 = datetime(2026, 1, 3, tzinfo=timezone.utc)
    findings = ev._run_val004(_context(timestamps=[t1, t2]))
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "VAL004"


def test__extract_reason_codes_from_payload_json():
    payload = '{"response_payload": {"reasons": [{"code": "CROSS_REGION_RESTRICTED", "source": "residency"}], "decision": "deny"}}'
    assert ev._extract_reason_codes(json.loads(payload)) == {"CROSS_REGION_RESTRICTED"}


def test__extract_reason_codes_allow_decision_returns_empty_list():
    payload = '{"response_payload": {"reasons": [], "decision": "allow"}}'
    assert ev._extract_reason_codes(json.loads(payload)) == set()


def test__extract_reason_codes_multiple_reasons_returns_all_codes():
    payload = '{"response_payload": {"reasons": [{"code": "A"}, {"code": "B"}]}}'
    assert ev._extract_reason_codes(json.loads(payload)) == {"A", "B"}


def test__extract_reason_codes_missing_payload_returns_empty_list():
    assert ev._extract_reason_codes(None) == set()
    assert ev._extract_reason_codes("") == set()


def test__extract_reason_codes_invalid_json_returns_empty_list():
    assert ev._extract_reason_codes("not-json") == set()


def test__parse_csv_events_extracts_reason_codes_from_payload():
    payload_denied = '{"response_payload": {"reasons": [{"code": "POLICY_VIOLATION"}], "decision": "deny"}}'
    payload_allow = '{"response_payload": {"reasons": [], "decision": "allow"}}'
    csv_bytes = (
        "timestamp,event_type,payload\n"
        f"2026-01-01T00:00:00Z,auth.denied,\"{payload_denied.replace(chr(34), chr(34)+chr(34))}\"\n"
        f"2026-01-01T01:00:00Z,auth.allowed,\"{payload_allow.replace(chr(34), chr(34)+chr(34))}\"\n"
    ).encode("utf-8")
    events, errors = ev._parse_csv_events(csv_bytes)
    assert len(events) == 2
    assert errors == []
    assert events[0]["reason_codes"] == {"POLICY_VIOLATION"}
    assert events[1]["reason_codes"] == set()


def test__run_val003_reason_code_match_returns_no_findings():
    required = ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="evidence_access",
        reason_code="POLICY_VIOLATION",
    )
    csv_path = "control-C-1/evidence_access.csv"
    ctx = _context(
        required_defs=[required],
        csv_paths=[csv_path],
        events_by_csv={csv_path: [
            {"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc), "reason_codes": ["POLICY_VIOLATION"]},
        ]},
    )
    findings = ev._run_val003(ctx)
    pattern_findings = [f for f in findings if "No audit events matched" in f.get("message", "")]
    assert pattern_findings == []


def test__run_val003_reason_code_mismatch_returns_error():
    required = ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="evidence_access",
        reason_code="POLICY_VIOLATION",
    )
    csv_path = "control-C-1/evidence_access.csv"
    ctx = _context(
        required_defs=[required],
        csv_paths=[csv_path],
        events_by_csv={csv_path: [
            {"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc), "reason_codes": ["OTHER_REASON"]},
        ]},
    )
    findings = ev._run_val003(ctx)
    pattern_findings = [f for f in findings if "No audit events matched" in f.get("message", "")]
    assert len(pattern_findings) == 1
    assert "reason_code" in pattern_findings[0]["message"]
    assert "POLICY_VIOLATION" in pattern_findings[0]["message"]


def test__run_val003_no_reason_code_requirement_ignores_event_reason_codes():
    required = ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="evidence_access",
    )
    csv_path = "control-C-1/evidence_access.csv"
    ctx = _context(
        required_defs=[required],
        csv_paths=[csv_path],
        events_by_csv={csv_path: [
            {"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc), "reason_codes": ["ANYTHING"]},
        ]},
    )
    findings = ev._run_val003(ctx)
    pattern_findings = [f for f in findings if "No audit events matched" in f.get("message", "")]
    assert pattern_findings == []


def test__run_val003_multiple_reason_codes_matches_if_any_match():
    required = ev.RequiredAuditEvidence(
        pattern="auth.*",
        filename="evidence_access",
        reason_code="CODE_B",
    )
    csv_path = "control-C-1/evidence_access.csv"
    ctx = _context(
        required_defs=[required],
        csv_paths=[csv_path],
        events_by_csv={csv_path: [
            {"event_type": "auth.denied", "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc), "reason_codes": ["CODE_A", "CODE_B"]},
        ]},
    )
    findings = ev._run_val003(ctx)
    pattern_findings = [f for f in findings if "No audit events matched" in f.get("message", "")]
    assert pattern_findings == []


def test__run_val004_when_gap_is_24h_returns_no_findings():
    t1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    t2 = datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert ev._run_val004(_context(timestamps=[t1, t2])) == []


def test__run_val005_when_no_timestamps_returns_error_finding():
    findings = ev._run_val005(_context(timestamps=[], required_defs=[ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence")]))
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "VAL005"


def test__run_val005_when_timestamp_outside_window_returns_error_finding():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = datetime(2026, 1, 2, tzinfo=timezone.utc)
    ctx = _context(
        timestamps=[datetime(2026, 1, 3, tzinfo=timezone.utc)],
        time_start=start,
        time_end=end,
    )
    findings = ev._run_val005(ctx)
    assert len(findings) == 1
    assert "outside the requested time window" in findings[0]["message"]


def test__run_validators_short_circuits_after_val001_failure():
    """When VAL001 fails, remaining validators are skipped."""
    ctx = _context(csv_paths=[], timestamps=[], required_defs=[])
    findings = ev._run_validators(ctx)
    rule_ids = [f["rule_id"] for f in findings]
    assert "VAL001" in rule_ids
    assert "VAL005" not in rule_ids


def test__run_validators_runs_all_when_val001_passes():
    """When VAL001 passes, all validators run."""
    required = ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence")
    ctx = _context(
        csv_paths=["control-C-1/evidence.csv"],
        timestamps=[],
        required_defs=[required],
        item_ids=[uuid.uuid4()],
    )
    findings = ev._run_validators(ctx)
    rule_ids = [f["rule_id"] for f in findings]
    assert "VAL001" not in rule_ids
    assert "VAL005" in rule_ids


def test__derive_item_status_with_no_findings_returns_validated_and_passed_note():
    item_status, notes = ev._derive_item_status([])
    assert item_status == "validated"
    assert notes == "Validation passed."


def test__derive_item_status_with_csv_errors_only_returns_insufficient():
    item_status, notes = ev._derive_item_status([], csv_errors=["bad.csv: empty"])
    assert item_status == "insufficient"
    assert "CSV errors:" in notes
    assert "Validation passed." in notes


def test__derive_item_status_with_missing_csv_errors_returns_missing_and_notes():
    findings = [ev._make_finding("VAL001", "ERROR", "missing", "C-1")]
    item_status, notes = ev._derive_item_status(findings, csv_errors=["bad.csv: empty"])
    assert item_status == "missing"
    assert "CSV errors:" in notes
    assert "VAL001 failed" in notes


def test__build_validation_details_derives_rule_counts_from_all_rules_and_findings():
    pack_findings = [
        {"rule_id": "VAL001", "severity": "ERROR"},
        {"rule_id": "VAL004", "severity": "WARNING"},
        {"rule_id": "VAL999", "severity": "ERROR"},
    ]

    details = ev._build_validation_details(pack_findings)

    _all_rule_count = len(ev.VALIDATOR_REGISTRY)
    assert details["rules_evaluated"] == _all_rule_count
    assert details["rules_passed"] == _all_rule_count - 2  # VAL001=failed, VAL004=warning
    assert details["rules_warning"] == 1
    assert details["rules_failed"] == 1
    assert details["findings"] == pack_findings


@pytest.mark.asyncio
async def test__read_csv_from_zip_success_returns_bytes_and_no_errors():
    storage = MagicMock()
    storage.zipDownloadStreaming.return_value = b"csv-content"
    data, errors = await ev._read_csv_from_zip(storage, "pack-1", "control-1/evidence.csv")
    assert data == b"csv-content"
    assert errors == []


@pytest.mark.asyncio
async def test__read_csv_from_zip_file_not_found_returns_empty_bytes_and_error():
    storage = MagicMock()
    storage.zipDownloadStreaming.side_effect = FileNotFoundError()
    data, errors = await ev._read_csv_from_zip(storage, "pack-1", "missing.csv")
    assert data == b""
    assert "file not found in ZIP" in errors[0]


@pytest.mark.asyncio
async def test__read_csv_from_zip_unexpected_exception_returns_read_failure_error():
    storage = MagicMock()
    storage.zipDownloadStreaming.side_effect = RuntimeError("boom")
    data, errors = await ev._read_csv_from_zip(storage, "pack-1", "bad.csv")
    assert data == b""
    assert "Failed to read bad.csv from ZIP" in errors[0]
    assert "boom" not in errors[0]


@pytest.mark.asyncio
async def test__load_controls_and_definitions_happy_path_returns_normalized_controls_and_titles():
    db = AsyncMock()
    db.find.side_effect = [
        [{"control_id": "C-1"}],
        [{"control_id": "C-1", "title": "Control One", "required_evidence": []}],
    ]
    controls, titles = await ev._load_controls_and_definitions(db, "CIS")
    assert len(controls) == 1
    assert controls[0].control_id == "C-1"
    assert titles["C-1"] == "Control One"


@pytest.mark.asyncio
async def test__load_controls_and_definitions_missing_mapping_raises_http_404():
    db = AsyncMock()
    db.find.return_value = []
    with pytest.raises(HTTPException) as exc:
        await ev._load_controls_and_definitions(db, "CIS")
    assert exc.value.status_code == 404
    assert "no controls mapped" in str(exc.value.detail).lower()


@pytest.mark.asyncio
async def test__load_controls_and_definitions_missing_controls_raises_http_404():
    db = AsyncMock()
    db.find.side_effect = [[{"control_id": "C-1"}], []]
    with pytest.raises(HTTPException) as exc:
        await ev._load_controls_and_definitions(db, "CIS")
    assert exc.value.status_code == 404
    assert "no active controls found" in str(exc.value.detail).lower()


@pytest.mark.asyncio
async def test__load_controls_and_definitions_empty_normalized_controls_raises_value_error(monkeypatch):
    db = AsyncMock()
    db.find.side_effect = [[{"control_id": "C-1"}], [{"control_id": "C-1", "required_evidence": []}]]
    monkeypatch.setattr(ev, "_normalize_expected_controls", lambda _: [])
    with pytest.raises(ValueError, match="at least one control"):
        await ev._load_controls_and_definitions(db, "CIS")


@pytest.mark.asyncio
async def test__load_evidence_pack_items_when_all_controls_present_returns_item_map():
    db = AsyncMock()
    item_id = uuid.uuid4()
    row = {"control_id": "C-1", "item_id": item_id, "evidence_type": "audit_events", "evidence_filename": "evidence.csv"}
    db.find.return_value = [row]
    result = await ev._load_evidence_pack_items(db, "pack-1", ["C-1"])
    assert result == {"C-1": [row]}


@pytest.mark.asyncio
async def test__load_evidence_pack_items_multiple_items_per_control_returns_all():
    db = AsyncMock()
    id1, id2 = uuid.uuid4(), uuid.uuid4()
    row1 = {"control_id": "C-1", "item_id": id1, "evidence_type": "audit_events", "evidence_filename": "allow.csv"}
    row2 = {"control_id": "C-1", "item_id": id2, "evidence_type": "audit_events", "evidence_filename": "deny.csv"}
    db.find.return_value = [row1, row2]
    result = await ev._load_evidence_pack_items(db, "pack-1", ["C-1"])
    assert len(result["C-1"]) == 2
    assert result["C-1"] == [row1, row2]


@pytest.mark.asyncio
async def test__load_evidence_pack_items_missing_control_returns_empty_for_that_control():
    db = AsyncMock()
    row = {"control_id": "C-1", "item_id": uuid.uuid4(), "evidence_type": "audit_events", "evidence_filename": "evidence.csv"}
    db.find.return_value = [row]
    result = await ev._load_evidence_pack_items(db, "pack-1", ["C-1", "C-2"])
    assert "C-1" in result
    assert "C-2" not in result


@pytest.mark.asyncio
async def test__validate_single_control_no_required_defs_returns_missing_status():
    expected = ev.ExpectedControlEvidence(control_id="C-1", required_audit_evidence=[])
    item_id = uuid.uuid4()
    result, findings = await ev._validate_single_control(
        expected=expected,
        item_rows=[{"item_id": item_id, "evidence_type": "audit_events", "evidence_filename": None}],
        control_title="Control One",
        csv_paths=[],
        csv_cache={},
        time_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert result["item_status"] == "missing"
    assert item_id in result["item_ids"]
    assert any(f["rule_id"] == "VAL001" for f in findings)


@pytest.mark.asyncio
async def test__validate_single_control_valid_csv_and_events_returns_validated_status():
    expected = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[ev.RequiredAuditEvidence(
            pattern="auth.*",
            filename="evidence",
        )],
    )
    item_id = uuid.uuid4()
    csv_path = "control-C-1/evidence.csv"
    csv_bytes = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T01:00:00Z", "auth.allowed")
    ).encode("utf-8")

    result, findings = await ev._validate_single_control(
        expected=expected,
        item_rows=[{"item_id": item_id, "evidence_type": "audit_events", "evidence_filename": "evidence"}],
        control_title="Control One",
        csv_paths=[csv_path],
        csv_cache={csv_path: (csv_bytes, [])},
        time_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert result["item_status"] == "validated"
    assert item_id in result["item_ids"]
    assert findings == []


@pytest.mark.asyncio
async def test__validate_single_control_with_empty_cached_csv_matches_current_error_path():
    expected = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[ev.RequiredAuditEvidence(
            pattern="auth.*",
            filename="evidence",
        )],
    )
    item_id = uuid.uuid4()
    csv_path = "control-C-1/evidence.csv"

    result, findings = await ev._validate_single_control(
        expected=expected,
        item_rows=[{"item_id": item_id, "evidence_type": "audit_events", "evidence_filename": "evidence"}],
        control_title="Control One",
        csv_paths=[csv_path],
        csv_cache={csv_path: (b"", [])},
        time_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert result["item_status"] == "insufficient"
    per_item_notes = result["per_item_results"][0]["validation_notes"]
    assert "VAL003 failed" in per_item_notes
    assert "VAL005 failed" in per_item_notes
    assert {finding["rule_id"] for finding in findings} == {"VAL003", "VAL005"}


@pytest.mark.asyncio
async def test__validate_single_control_strict_mode_promotes_warning_to_error_status():
    expected = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[
            ev.RequiredAuditEvidence(
                pattern="auth.*",
                filename="evidence",
            )
        ],
    )
    item_id = uuid.uuid4()
    csv_path = "control-C-1/evidence.csv"
    csv_bytes = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T00:00:00Z", "auth.allowed")
        + _audit_csv_line("2026-01-03T00:00:00Z", "auth.allowed")
    ).encode("utf-8")

    result, findings = await ev._validate_single_control(
        expected=expected,
        item_rows=[{"item_id": item_id, "evidence_type": "audit_events", "evidence_filename": "evidence"}],
        control_title="Control One",
        csv_paths=[csv_path],
        csv_cache={csv_path: (csv_bytes, [])},
        time_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_end=datetime(2026, 1, 4, tzinfo=timezone.utc),
        strict_mode=True,
    )

    assert result["item_status"] == "insufficient"
    assert result["has_warning"] is False
    per_item_notes = result["per_item_results"][0]["validation_notes"]
    assert "VAL004 failed" in per_item_notes
    assert findings == [
        {
            "rule_id": "VAL004",
            "severity": "ERROR",
            "message": "Gap of 48 hours detected between 2026-01-01T00:00:00+00:00 and 2026-01-03T00:00:00+00:00",
            "control_id": "C-1",
        }
    ]



@pytest.mark.asyncio
async def test__validate_single_control_csv_with_valid_and_malformed_rows_returns_insufficient():
    """A CSV with one valid row and one malformed row must be insufficient, not validated."""
    expected = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[ev.RequiredAuditEvidence(
            pattern="auth.*",
            filename="evidence",
        )],
    )
    item_id = uuid.uuid4()
    csv_path = "control-C-1/evidence.csv"
    csv_bytes = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T01:00:00Z", "auth.allowed")
        + _audit_csv_line("not-a-date", "auth.allowed")
    ).encode("utf-8")

    result, findings = await ev._validate_single_control(
        expected=expected,
        item_rows=[{"item_id": item_id, "evidence_type": "audit_events", "evidence_filename": "evidence"}],
        control_title="Control One",
        csv_paths=[csv_path],
        csv_cache={csv_path: (csv_bytes, [])},
        time_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert result["item_status"] == "insufficient"
    per_item_notes = result["per_item_results"][0]["validation_notes"]
    assert "CSV errors:" in per_item_notes


@pytest.mark.asyncio
async def test__validate_single_control_swapped_files_fails_validation():
    """Two required CSVs with events in the wrong files must fail per-file matching."""
    expected = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[
            ev.RequiredAuditEvidence(pattern="auth.allow", filename="allow_events"),
            ev.RequiredAuditEvidence(pattern="auth.deny", filename="deny_events"),
        ],
    )
    allow_id, deny_id = uuid.uuid4(), uuid.uuid4()
    allow_path = "control-C-1/allow_events.csv"
    deny_path = "control-C-1/deny_events.csv"
    allow_csv = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T01:00:00Z", "auth.deny")
    ).encode("utf-8")
    deny_csv = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T01:00:00Z", "auth.allow")
    ).encode("utf-8")

    result, findings = await ev._validate_single_control(
        expected=expected,
        item_rows=[
            {"item_id": allow_id, "evidence_type": "audit_events", "evidence_filename": "allow_events"},
            {"item_id": deny_id, "evidence_type": "audit_events", "evidence_filename": "deny_events"},
        ],
        control_title="Control One",
        csv_paths=[allow_path, deny_path],
        csv_cache={
            allow_path: (allow_csv, []),
            deny_path: (deny_csv, []),
        },
        time_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert result["item_status"] == "insufficient"
    val003_findings = [f for f in findings if f["rule_id"] == "VAL003" and "No audit events matched" in f["message"]]
    assert len(val003_findings) == 2


@pytest.mark.asyncio
async def test__validate_single_control_two_defs_one_fails_produces_independent_item_statuses():
    """A control with two audit evidence defs where one fails must assign independent statuses."""
    allow_id, deny_id = uuid.uuid4(), uuid.uuid4()
    expected = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[
            ev.RequiredAuditEvidence(pattern="auth.allow", filename="allow_events"),
            ev.RequiredAuditEvidence(pattern="auth.deny", filename="deny_events"),
        ],
    )
    allow_path = "control-C-1/allow_events.csv"
    deny_path = "control-C-1/deny_events.csv"
    # allow_events.csv has matching allow events; deny_events.csv has NO deny events
    allow_csv = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T01:00:00Z", "auth.allow")
    ).encode("utf-8")
    deny_csv = (
        _AUDIT_CSV_HEADER
        + _audit_csv_line("2026-01-01T01:00:00Z", "auth.allow")  # wrong event type
    ).encode("utf-8")

    result, findings = await ev._validate_single_control(
        expected=expected,
        item_rows=[
            {"item_id": allow_id, "evidence_type": "audit_events", "evidence_filename": "allow_events"},
            {"item_id": deny_id, "evidence_type": "audit_events", "evidence_filename": "deny_events"},
        ],
        control_title="Control One",
        csv_paths=[allow_path, deny_path],
        csv_cache={
            allow_path: (allow_csv, []),
            deny_path: (deny_csv, []),
        },
        time_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    # Aggregate control status is worst-case = insufficient
    assert result["item_status"] == "insufficient"

    # Per-item results have independent statuses
    per_item_by_id = {str(r["item_id"]): r for r in result["per_item_results"]}
    assert per_item_by_id[str(allow_id)]["item_status"] == "validated"
    assert per_item_by_id[str(deny_id)]["item_status"] == "insufficient"


@pytest.mark.asyncio
async def test__prefetch_csv_cache_task_exception_returns_sanitized_error():
    """Backend exception details must not leak into the persisted error string."""
    storage = MagicMock()
    storage.zipDownloadStreaming.side_effect = RuntimeError("s3://secret-bucket/internal-path: AccessDenied")
    cache = await ev._prefetch_csv_cache(storage, "pack-1", ["control-C-1/evidence.csv"])
    _bytes, errors = cache["control-C-1/evidence.csv"]
    assert _bytes == b""
    assert len(errors) == 1
    assert "Failed to read" in errors[0]
    assert "secret-bucket" not in errors[0]
    assert "AccessDenied" not in errors[0]


@pytest.mark.asyncio
async def test__persist_control_results_for_each_control_calls_db_update_with_normalized_values():
    db = AsyncMock()
    item_id = uuid.uuid4()
    results = [
        {
            "control_id": "C-1",
            "item_status": "validated",
            "per_item_results": [
                {
                    "item_id": item_id,
                    "item_status": "validated",
                    "validation_notes": "ok",
                }
            ],
        }
    ]
    await ev._persist_control_results(db, results)
    db.update.assert_awaited_once()
    updates = db.update.await_args.kwargs["updates"]
    assert updates["item_status"] == "validated"
    assert updates["validation_notes"] == "ok"

@pytest.mark.asyncio
async def test__persist_control_results_updates_all_item_ids_per_control():
    db = AsyncMock()
    id1, id2 = uuid.uuid4(), uuid.uuid4()
    results = [
        {
            "control_id": "C-1",
            "item_status": "validated",
            "per_item_results": [
                {"item_id": id1, "item_status": "validated", "validation_notes": "ok"},
                {"item_id": id2, "item_status": "insufficient", "validation_notes": "VAL003 failed"},
            ],
        }
    ]
    await ev._persist_control_results(db, results)
    assert db.update.await_count == 2
    updated_item_ids = {call.kwargs["primary_key"]["item_id"] for call in db.update.await_args_list}
    assert updated_item_ids == {id1, id2}
    # Verify each item gets its own status
    statuses = {call.kwargs["primary_key"]["item_id"]: call.kwargs["updates"]["item_status"] for call in db.update.await_args_list}
    assert statuses[id1] == "validated"
    assert statuses[id2] == "insufficient"


@pytest.mark.asyncio
async def test__persist_pack_status_computes_counts_and_updates_pack_row():
    db = AsyncMock()
    control_results = [
        {"audit_event_count": 2, "item_status": "validated", "has_warning": False},
        {"audit_event_count": 0, "item_status": "missing", "has_warning": False},
    ]
    validation_details = {
        "rules_evaluated": len(ev.VALIDATOR_REGISTRY),
        "rules_passed": len(ev.VALIDATOR_REGISTRY),
        "rules_warning": 0,
        "rules_failed": 0,
        "findings": [],
    }
    await ev._persist_pack_status(
        db=db,
        pack_id="pack-1",
        status_response="incomplete",
        validation_status="incomplete",
        control_results=control_results,
        validation_details=validation_details,
    )
    db.update.assert_awaited_once()
    updates = db.update.await_args.kwargs["updates"]
    assert updates["total_controls"] == 2
    assert updates["controls_with_evidence"] == 1
    assert updates["controls_missing_evidence"] == 1
    assert updates["status"] == "incomplete"


@pytest.mark.parametrize(
    "pack_failed,pack_incomplete,pack_warnings_only,expected",
    [
        (True, False, False, "failed"),
        (False, True, False, "incomplete"),
        (False, False, True, "complete_with_warnings"),
        (False, False, False, "complete"),
    ],
)
def test__derive_validation_status_for_flag_combination_returns_expected_value(
    pack_failed, pack_incomplete, pack_warnings_only, expected
):
    assert ev._derive_validation_status(pack_failed, pack_incomplete, pack_warnings_only) == expected


def test__build_response_maps_statuses_and_builds_summary_counts():
    now = datetime.now(timezone.utc)
    control_results = [
        {
            "item_ids": ["1"], "control_id": "C-1", "control_title": "One",
            "item_status": "validated", "has_warning": False,
            "per_item_results": [{"item_id": "1", "item_status": "validated"}],
        },
        {
            "item_ids": ["2"], "control_id": "C-2", "control_title": "Two",
            "item_status": "validated", "has_warning": True,
            "per_item_results": [{"item_id": "2", "item_status": "validated"}],
        },
        {
            "item_ids": ["3"], "control_id": "C-3", "control_title": "Three",
            "item_status": "insufficient", "has_warning": False,
            "per_item_results": [{"item_id": "3", "item_status": "insufficient"}],
        },
    ]
    validation_details = {
        "rules_evaluated": len(ev.VALIDATOR_REGISTRY),
        "rules_passed": len(ev.VALIDATOR_REGISTRY),
        "rules_warning": 0,
        "rules_failed": 0,
        "findings": [],
    }
    response = ev._build_response(
        pack_id="pack-1",
        tenant_id="tenant-a",
        control_set="CIS",
        time_start=now - timedelta(hours=1),
        time_end=now,
        validation_status="complete_with_warnings",
        status_response="validated",
        requested_by=uuid.uuid4(),
        requested_at_value=now,
        now=now,
        control_results=control_results,
        validation_details=validation_details,
        artifact_ref={"artifact_uri": "s3://bucket/key"},
    )
    assert response["summary"]["total_controls"] == 3
    assert response["summary"]["controls_complete"] == 1
    assert response["summary"]["controls_warning"] == 1
    assert response["summary"]["controls_failed"] == 1
    assert response["summary"]["controls_incomplete"] == 0
    assert response["evidence_items"][0]["status"] == "validated"
    assert response["evidence_items"][2]["status"] == "insufficient"


@pytest.mark.asyncio
async def test_evidencePackValidationService_storage_missing_required_methods_raises_type_error():
    pack = ev.EvidencePack(
        pack_id=uuid.uuid4(),
        control_set="CIS",
        tenant_id="tenant-a",
        time_window_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_window_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
        generated_by=uuid.uuid4(),
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    with pytest.raises(TypeError, match="storage must provide"):
        await ev.evidencePackValidationService(
            pack=pack,
            storage=object(),
            db=AsyncMock(),
        )


@pytest.mark.asyncio
async def test_evidencePackValidationService_missing_zip_raises_http_404(monkeypatch):
    pack = ev.EvidencePack(
        pack_id=uuid.uuid4(),
        control_set="CIS",
        tenant_id="tenant-a",
        time_window_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_window_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
        generated_by=uuid.uuid4(),
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(ev, "_load_controls_and_definitions", AsyncMock(return_value=([], {})))
    monkeypatch.setattr(ev, "_load_evidence_pack_items", AsyncMock(return_value={}))

    storage = MagicMock()
    storage.listFilesInZip.side_effect = FileNotFoundError("missing zip")
    storage.zipDownloadStreaming = MagicMock()

    with pytest.raises(HTTPException) as exc:
        await ev.evidencePackValidationService(
            pack=pack,
            storage=storage,
            db=AsyncMock(),
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == f"Evidence pack ZIP for '{pack.pack_id}' not found."


@pytest.mark.asyncio
async def test_evidencePackValidationService_non_list_zip_entries_raises_type_error(monkeypatch):
    pack = ev.EvidencePack(
        pack_id=uuid.uuid4(),
        control_set="CIS",
        tenant_id="tenant-a",
        time_window_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_window_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
        generated_by=uuid.uuid4(),
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(ev, "_load_controls_and_definitions", AsyncMock(return_value=([], {})))
    monkeypatch.setattr(ev, "_load_evidence_pack_items", AsyncMock(return_value={}))

    storage = MagicMock()
    storage.listFilesInZip.return_value = "not-a-list"
    storage.zipDownloadStreaming = MagicMock()

    with pytest.raises(TypeError, match="must return a list"):
        await ev.evidencePackValidationService(
            pack=pack,
            storage=storage,
            db=AsyncMock(),
        )


# ===========================================================================
# _make_finding – optional control_id (diff change)
# ===========================================================================

def test__make_finding_with_none_control_id_builds_pack_level_finding():
    """_make_finding now accepts control_id=None for pack-level findings."""
    finding = ev._make_finding("VAL001", "ERROR", "missing policy_version.json")
    assert finding == {
        "rule_id": "VAL001",
        "severity": "ERROR",
        "message": "missing policy_version.json",
        "control_id": None,
    }


def test__make_finding_with_control_id_still_works():
    """Explicit control_id continues to be stored in the finding dict."""
    finding = ev._make_finding("VAL001", "ERROR", "no evidence", "C-99")
    assert finding["control_id"] == "C-99"


# ===========================================================================
# _coerce_item_id (new module-level function in diff)
# ===========================================================================

def test__coerce_item_id_uuid_input_returns_same_uuid():
    """A uuid.UUID value is returned as-is."""
    value = uuid.UUID("12345678-1234-5678-1234-567812345678")
    assert ev._coerce_item_id(value) is value


def test__coerce_item_id_string_input_converts_to_uuid():
    """A valid UUID string is converted to uuid.UUID."""
    raw = "12345678-1234-5678-1234-567812345678"
    result = ev._coerce_item_id(raw)
    assert isinstance(result, uuid.UUID)
    assert str(result) == raw


def test__coerce_item_id_invalid_string_raises_value_error():
    """An invalid string raises ValueError (standard uuid.UUID behaviour)."""
    with pytest.raises(ValueError):
        ev._coerce_item_id("not-a-uuid")


# ===========================================================================
# _make_item_result (new function in diff)
# ===========================================================================

def test__make_item_result_no_findings_returns_validated_status():
    """An empty findings list produces item_status='validated' and has_warning=False."""
    result = ev._make_item_result(uuid.uuid4(), [])
    assert result["item_status"] == "validated"
    assert result["has_warning"] is False


def test__make_item_result_preserves_item_id():
    """The item_id supplied is stored verbatim in the result."""
    item_id = uuid.uuid4()
    result = ev._make_item_result(item_id, [])
    assert result["item_id"] == item_id


def test__make_item_result_none_item_id_is_preserved():
    """item_id=None (unmatched definition) is passed through without error."""
    result = ev._make_item_result(None, [])
    assert result["item_id"] is None


def test__make_item_result_error_finding_returns_insufficient_status():
    """A VAL003/VAL004/VAL005 ERROR finding produces status='insufficient'."""
    findings = [ev._make_finding("VAL003", "ERROR", "no events matched", "C-1")]
    result = ev._make_item_result(uuid.uuid4(), findings)
    assert result["item_status"] == "insufficient"


def test__make_item_result_val001_error_returns_missing_status():
    """A VAL001 ERROR finding produces status='missing'."""
    findings = [ev._make_finding("VAL001", "ERROR", "no required evidence", "C-1")]
    result = ev._make_item_result(uuid.uuid4(), findings)
    assert result["item_status"] == "missing"


def test__make_item_result_warning_finding_sets_has_warning_true():
    """A WARNING finding auto-sets has_warning=True while status remains 'validated'."""
    findings = [ev._make_finding("VAL004", "WARNING", "gap > 24h", "C-1")]
    result = ev._make_item_result(uuid.uuid4(), findings)
    assert result["item_status"] == "validated"
    assert result["has_warning"] is True


def test__make_item_result_explicit_has_warning_overrides_auto_detect():
    """Passing has_warning=False overrides the auto-detected True from a WARNING finding."""
    findings = [ev._make_finding("VAL004", "WARNING", "gap", "C-1")]
    result = ev._make_item_result(uuid.uuid4(), findings, has_warning=False)
    assert result["has_warning"] is False


def test__make_item_result_csv_errors_appended_to_validation_notes():
    """csv_errors content appears in the validation_notes string."""
    result = ev._make_item_result(uuid.uuid4(), [], csv_errors=["evidence.csv: empty file"])
    assert "evidence.csv: empty file" in result["validation_notes"]
    assert result["item_status"] == "insufficient"


def test__make_item_result_result_dict_has_required_keys():
    """Result always contains item_id, item_status, validation_notes, has_warning."""
    result = ev._make_item_result(uuid.uuid4(), [])
    assert set(result.keys()) == {"item_id", "item_status", "validation_notes", "has_warning"}


# ===========================================================================
# Pack-level policy_version.json validation (new in diff – via full service)
# ===========================================================================

def _make_pack(tenant_id: str = "tenant-a") -> ev.EvidencePack:
    """Return a minimal EvidencePack for full-service integration tests."""
    return ev.EvidencePack(
        pack_id=uuid.uuid4(),
        control_set="CIS",
        tenant_id=tenant_id,
        time_window_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_window_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
        generated_by=uuid.uuid4(),
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def _make_storage_with_zip(entries: list, downloads: dict) -> MagicMock:
    """Return a storage mock whose listFilesInZip returns entries and whose
    zipDownloadStreaming returns bytes keyed by the zip path argument."""
    storage = MagicMock()
    storage.listFilesInZip.return_value = entries
    storage.zipDownloadStreaming.side_effect = lambda pack_id, path: downloads.get(path, b"")
    storage.get_s3_url = MagicMock(return_value="s3://bucket/key")
    return storage


@pytest.mark.asyncio
async def test_evidencePackValidationService_missing_policy_version_json_produces_val001_finding(
    monkeypatch,
):
    """When policy_version.json is absent from the ZIP, a VAL001 ERROR finding is generated."""
    pack = _make_pack()
    control = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[ev.RequiredAuditEvidence(pattern="auth.*", filename="ev")],
    )
    monkeypatch.setattr(ev, "_load_controls_and_definitions", AsyncMock(return_value=([control], {"C-1": "C-1"})))
    monkeypatch.setattr(ev, "_load_evidence_pack_items", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_prefetch_csv_cache", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_persist_control_results", AsyncMock())
    monkeypatch.setattr(ev, "_persist_pack_status", AsyncMock())

    # ZIP has no policy_version.json entry
    storage = _make_storage_with_zip(
        entries=["control-C-1/ev.csv"],
        downloads={"control-C-1/ev.csv": b""},
    )

    response = await ev.evidencePackValidationService(pack=pack, storage=storage, db=AsyncMock())

    # The pack-level finding must be captured; validate by checking validation_details
    # (findings accumulate into pack_findings → validation_details)
    val_details = response.get("validation_details", {})
    assert response.get("status") == "failed"
    assert response.get("validation_status") == "failed"
    assert val_details.get("rules_failed", 0) >= 1 or response.get("status") in (
        "failed", "incomplete"
    )


@pytest.mark.asyncio
async def test_evidencePackValidationService_valid_policy_version_json_does_not_add_val001(
    monkeypatch,
):
    """A well-formed policy_version.json with a non-empty version does not produce a VAL001 finding."""
    import json as _json

    pack = _make_pack()
    control = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[ev.RequiredAuditEvidence(pattern="auth.*", filename="ev")],
    )
    monkeypatch.setattr(ev, "_load_controls_and_definitions", AsyncMock(return_value=([control], {"C-1": "C-1"})))
    monkeypatch.setattr(ev, "_load_evidence_pack_items", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_prefetch_csv_cache", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_persist_control_results", AsyncMock())
    monkeypatch.setattr(ev, "_persist_pack_status", AsyncMock())

    policy_version_bytes = _json.dumps({"version": "sha256-abc"}).encode("utf-8")
    storage = _make_storage_with_zip(
        entries=["policy_version.json", "control-C-1/ev.csv"],
        downloads={
            "policy_version.json": policy_version_bytes,
            "control-C-1/ev.csv": b"",
        },
    )

    response = await ev.evidencePackValidationService(pack=pack, storage=storage, db=AsyncMock())

    # No pack-level VAL001 finding means rules_failed == 0 for pack-level only
    # (control-level VAL001 may still fire because CSV is empty; we only check pack-level)
    val_details = response.get("validation_details", {})
    pack_findings = val_details.get("findings", [])
    pack_level_val001 = [
        f for f in pack_findings
        if f.get("rule_id") == "VAL001" and f.get("control_id") is None
    ]
    assert pack_level_val001 == []


@pytest.mark.asyncio
async def test_evidencePackValidationService_policy_version_json_with_invalid_json_produces_val001(
    monkeypatch,
):
    """policy_version.json containing invalid JSON content produces a VAL001 ERROR finding."""
    pack = _make_pack()
    control = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[ev.RequiredAuditEvidence(pattern="auth.*", filename="ev")],
    )
    monkeypatch.setattr(ev, "_load_controls_and_definitions", AsyncMock(return_value=([control], {"C-1": "C-1"})))
    monkeypatch.setattr(ev, "_load_evidence_pack_items", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_prefetch_csv_cache", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_persist_control_results", AsyncMock())
    monkeypatch.setattr(ev, "_persist_pack_status", AsyncMock())

    storage = _make_storage_with_zip(
        entries=["policy_version.json", "control-C-1/ev.csv"],
        downloads={
            "policy_version.json": b"{{not valid json}}",
            "control-C-1/ev.csv": b"",
        },
    )

    response = await ev.evidencePackValidationService(pack=pack, storage=storage, db=AsyncMock())

    val_details = response.get("validation_details", {})
    pack_findings = val_details.get("findings", [])
    pack_level_val001 = [
        f for f in pack_findings
        if f.get("rule_id") == "VAL001" and f.get("control_id") is None
    ]
    assert len(pack_level_val001) >= 1


@pytest.mark.asyncio
async def test_evidencePackValidationService_policy_version_json_missing_version_key_produces_val001(
    monkeypatch,
):
    """policy_version.json with a missing 'version' key produces a VAL001 ERROR finding."""
    import json as _json

    pack = _make_pack()
    control = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[ev.RequiredAuditEvidence(pattern="auth.*", filename="ev")],
    )
    monkeypatch.setattr(ev, "_load_controls_and_definitions", AsyncMock(return_value=([control], {"C-1": "C-1"})))
    monkeypatch.setattr(ev, "_load_evidence_pack_items", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_prefetch_csv_cache", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_persist_control_results", AsyncMock())
    monkeypatch.setattr(ev, "_persist_pack_status", AsyncMock())

    storage = _make_storage_with_zip(
        entries=["policy_version.json", "control-C-1/ev.csv"],
        downloads={
            "policy_version.json": _json.dumps({"other_key": "value"}).encode("utf-8"),
            "control-C-1/ev.csv": b"",
        },
    )

    response = await ev.evidencePackValidationService(pack=pack, storage=storage, db=AsyncMock())

    val_details = response.get("validation_details", {})
    pack_findings = val_details.get("findings", [])
    pack_level_val001 = [
        f for f in pack_findings
        if f.get("rule_id") == "VAL001" and f.get("control_id") is None
    ]
    assert len(pack_level_val001) >= 1


@pytest.mark.asyncio
async def test_evidencePackValidationService_policy_version_json_empty_version_produces_val001(
    monkeypatch,
):
    """policy_version.json with an empty string 'version' value produces a VAL001 ERROR."""
    import json as _json

    pack = _make_pack()
    control = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[ev.RequiredAuditEvidence(pattern="auth.*", filename="ev")],
    )
    monkeypatch.setattr(ev, "_load_controls_and_definitions", AsyncMock(return_value=([control], {"C-1": "C-1"})))
    monkeypatch.setattr(ev, "_load_evidence_pack_items", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_prefetch_csv_cache", AsyncMock(return_value={}))
    monkeypatch.setattr(ev, "_persist_control_results", AsyncMock())
    monkeypatch.setattr(ev, "_persist_pack_status", AsyncMock())

    storage = _make_storage_with_zip(
        entries=["policy_version.json", "control-C-1/ev.csv"],
        downloads={
            "policy_version.json": _json.dumps({"version": "  "}).encode("utf-8"),
            "control-C-1/ev.csv": b"",
        },
    )

    response = await ev.evidencePackValidationService(pack=pack, storage=storage, db=AsyncMock())

    val_details = response.get("validation_details", {})
    pack_findings = val_details.get("findings", [])
    pack_level_val001 = [
        f for f in pack_findings
        if f.get("rule_id") == "VAL001" and f.get("control_id") is None
    ]
    assert len(pack_level_val001) >= 1


@pytest.mark.asyncio
async def test_evidencePackValidationService_happy_path_returns_built_response_and_persists_results(monkeypatch):
    pack = ev.EvidencePack(
        pack_id=uuid.uuid4(),
        control_set="CIS",
        tenant_id="tenant-a",
        time_window_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_window_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
        generated_by=uuid.uuid4(),
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    control = ev.ExpectedControlEvidence(
        control_id="C-1",
        required_audit_evidence=[
            ev.RequiredAuditEvidence(pattern="auth.*", filename="evidence"),
        ],
    )
    item_id = uuid.uuid4()
    control_result = {
        "item_ids": [item_id],
        "per_item_results": [
            {
                "item_id": item_id,
                "item_status": "validated",
                "validation_notes": "Validation passed.",
                "audit_event_count": 1,
                "events_sample": [],
                "has_warning": False,
            }
        ],
        "control_id": "C-1",
        "control_title": "Control One",
        "item_status": "validated",
        "required_audit_evidence": [],
        "events_sample": [],
        "audit_event_count": 1,
        "has_warning": False,
    }

    load_controls = AsyncMock(return_value=([control], {"C-1": "Control One"}))
    load_items = AsyncMock(return_value={"C-1": [
        {"item_id": item_id, "evidence_type": "audit_events", "evidence_filename": "evidence.csv"}
    ]})
    validate_control = AsyncMock(return_value=(control_result, []))
    persist_controls = AsyncMock()
    persist_pack = AsyncMock()
    build_response = MagicMock(
        return_value={
            "ok": True,
            "summary": {
                "total_controls": 1,
                "controls_complete": 1,
                "controls_warning": 0,
                "controls_incomplete": 0,
            },
        }
    )

    monkeypatch.setattr(ev, "_load_controls_and_definitions", load_controls)
    monkeypatch.setattr(ev, "_load_evidence_pack_items", load_items)
    monkeypatch.setattr(ev, "_validate_single_control", validate_control)
    monkeypatch.setattr(ev, "_persist_control_results", persist_controls)
    monkeypatch.setattr(ev, "_persist_pack_status", persist_pack)
    monkeypatch.setattr(ev, "_build_response", build_response)

    storage = MagicMock()
    storage.listFilesInZip.return_value = ["control-C-1/evidence.csv"]
    storage.zipDownloadStreaming = MagicMock(return_value=b"timestamp,event_type,payload\n")
    storage.get_s3_url.return_value = "s3://bucket/pack-1.zip"

    response = await ev.evidencePackValidationService(
        pack=pack,
        storage=storage,
        db=AsyncMock(),
    )
    assert response["ok"] is True
    persist_controls.assert_awaited_once()
    persist_pack.assert_awaited_once()


# ---------------------------------------------------------------------------
# VAL001 — policy evidence completeness
# ---------------------------------------------------------------------------


def test__run_val001_with_missing_policy_json_returns_error():
    pol = ev.RequiredPolicyEvidence(path="authz/v1/decision", filename="policy.json")
    ctx = _context(
        required_defs=[],
        required_policy_defs=[pol],
        policy_cache={},  # file not present
        item_ids=[uuid.uuid4()],
    )
    findings = ev._run_val001(ctx)
    assert any("missing required JSONs" in f["message"] for f in findings)
    assert all(f["rule_id"] == "VAL001" for f in findings)


def test__run_val001_with_present_policy_json_passes():
    pol = ev.RequiredPolicyEvidence(path="authz/v1/decision", filename="policy.json")
    ctx = _context(
        required_defs=[],
        required_policy_defs=[pol],
        policy_cache={"policy.json": b'{"result": true}'},
        item_ids=[uuid.uuid4()],
    )
    findings = [f for f in ev._run_val001(ctx) if "missing required JSONs" in f["message"]]
    assert findings == []


def test__run_val001_policy_only_no_required_defs_does_not_trigger_no_definitions_error():
    pol = ev.RequiredPolicyEvidence(path="authz/v1/decision", filename="policy.json")
    ctx = _context(
        required_defs=[],
        required_policy_defs=[pol],
        policy_cache={"policy.json": b'{"result": true}'},
        item_ids=[uuid.uuid4()],
    )
    findings = ev._run_val001(ctx)
    assert not any("No required evidence definitions" in f["message"] for f in findings)


# ---------------------------------------------------------------------------
# VAL003 — policy artifact content validation
# ---------------------------------------------------------------------------


def _policy_ctx(policy_bytes: bytes) -> ev.ValidationContext:
    """Build a minimal ValidationContext focused on policy evidence."""
    pol = ev.RequiredPolicyEvidence(path="authz/v1/decision", filename="policy.json")
    return _context(
        required_defs=[],
        required_policy_defs=[pol],
        policy_cache={"policy.json": policy_bytes},
    )


def test__run_val003_policy_empty_bytes_returns_error():
    findings = ev._run_val003(_policy_ctx(b""))
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "VAL003"
    assert "is empty" in findings[0]["message"]


def test__run_val003_policy_whitespace_only_returns_error():
    findings = ev._run_val003(_policy_ctx(b"   \n"))
    assert len(findings) == 1
    assert "is empty" in findings[0]["message"]


def test__run_val003_policy_invalid_json_returns_error():
    findings = ev._run_val003(_policy_ctx(b"{not valid json"))
    assert len(findings) == 1
    assert "not valid JSON" in findings[0]["message"]


def test__run_val003_policy_json_array_not_object_returns_error():
    findings = ev._run_val003(_policy_ctx(b'["allow", "deny"]'))
    assert len(findings) == 1
    assert "must contain a JSON object" in findings[0]["message"]
    assert "list" in findings[0]["message"]


def test__run_val003_policy_object_missing_result_key_returns_error():
    findings = ev._run_val003(_policy_ctx(b'{"decision": "allow"}'))
    assert len(findings) == 1
    assert "lacks proof of existence" in findings[0]["message"]


def test__run_val003_policy_valid_object_with_result_returns_no_findings():
    findings = ev._run_val003(_policy_ctx(b'{"result": true}'))
    assert findings == []


def test__run_val003_policy_result_false_is_still_valid():
    # OPA returns {"result": false} for deny — the key presence is what matters
    findings = ev._run_val003(_policy_ctx(b'{"result": false}'))
    assert findings == []


def test__run_val003_policy_result_null_is_valid():
    findings = ev._run_val003(_policy_ctx(b'{"result": null}'))
    assert findings == []


# ---------------------------------------------------------------------------
# VAL005 — policy-only controls are exempt from time-window check
# ---------------------------------------------------------------------------


def test__run_val005_policy_only_control_with_no_timestamps_returns_no_findings():
    pol = ev.RequiredPolicyEvidence(path="authz/v1/decision", filename="policy.json")
    ctx = _context(
        required_defs=[],          # no audit evidence required
        required_policy_defs=[pol],
        timestamps=[],
    )
    # VAL005 must be silent for policy-only controls — no timestamps exist to validate
    assert ev._run_val005(ctx) == []


# ---------------------------------------------------------------------------
# _normalize_expected_controls — policy evidence entries
# ---------------------------------------------------------------------------


def test__normalize_expected_controls_policy_entry_returns_policy_defs():
    controls = [
        {
            "control_id": "C-1",
            "required_evidence": [
                {"type": "policy", "path": "authz/v1/decision", "filename": "policy.json"},
            ],
        }
    ]
    normalized = ev._normalize_expected_controls(controls)
    assert len(normalized[0].required_policy_evidence) == 1
    assert normalized[0].required_policy_evidence[0].path == "authz/v1/decision"
    assert normalized[0].required_policy_evidence[0].filename == "policy.json"


def test__normalize_expected_controls_policy_entry_missing_path_raises():
    controls = [
        {
            "control_id": "C-1",
            "required_evidence": [{"type": "policy", "filename": "policy.json"}],
        }
    ]
    with pytest.raises(ValueError, match="requires a non-empty path"):
        ev._normalize_expected_controls(controls)


def test__normalize_expected_controls_policy_entry_missing_filename_raises():
    controls = [
        {
            "control_id": "C-1",
            "required_evidence": [{"type": "policy", "path": "authz/v1/decision"}],
        }
    ]
    with pytest.raises(ValueError, match="requires a non-empty filename"):
        ev._normalize_expected_controls(controls)


def test__normalize_expected_controls_mixed_audit_and_policy_entries_normalized_separately():
    controls = [
        {
            "control_id": "C-1",
            "required_evidence": [
                {"type": "audit_event", "pattern": "auth.*", "filename": "evidence_access"},
                {"type": "policy", "path": "authz/v1/decision", "filename": "policy.json"},
            ],
        }
    ]
    normalized = ev._normalize_expected_controls(controls)
    assert len(normalized[0].required_audit_evidence) == 1
    assert len(normalized[0].required_policy_evidence) == 1
