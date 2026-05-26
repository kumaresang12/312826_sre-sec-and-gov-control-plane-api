import asyncio
import csv
import fnmatch
import io
import json
import logging
import re
import time
import uuid
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from fastapi import HTTPException
from pydantic import BaseModel

from config.otel_config import get_meter
from data.storage.s3 import S3StorageAdapter
from service.databaseService import DatabaseService

logger = logging.getLogger(__name__)

_meter = get_meter("evidence.validation")
_validation_duration_histogram = _meter.create_histogram(
    "evidence.pack.validation.duration_ms",
    description="Time spent validating the generated pack against the control rules in milliseconds",
    unit="ms",
)
_packs_validated_counter = _meter.create_counter(
    "evidence.packs.validated.total",
    description="Number of evidence packs successfully validated.",
    unit="1",
)
_packs_incomplete_counter = _meter.create_counter(
    "evidence.packs.incomplete.total",
    description="Number of evidence packs that were generated but have validation gaps and the pack is marked incomplete.",
    unit="1",
)

_CSV_PREFETCH_CONCURRENCY = 10
_POLICY_VERSION_FILENAME = "policy_version.json"

# Required columns for a valid audit-event CSV.
# Waiver enrichment columns are always required as headers (cells may be empty).
_AUDIT_EVENT_COLUMNS: frozenset[str] = frozenset({
    "event_id", "event_type", "event_version", "tenant_id", "timestamp",
    "actor_id", "actor_roles", "resource_type", "resource_id", "action",
    "trace_id", "request_id", "service", "region",
    "previous_event_hash", "signature",
    # Waiver enrichment columns:
    "waiver_ids",
})


@dataclass(frozen=True)
class RequiredAuditEvidence:
    """Normalized required audit definition"""
    pattern: str
    filename: str
    reason_code: str | list[str] | None = None
    raw_filter: dict[str, Any] | None = None



@dataclass(frozen=True)
class RequiredPolicyEvidence:
    """Normalized required policy definition for VAL-POL001."""
    path: str
    filename: str


@dataclass(frozen=True)
class ExpectedControlEvidence:
    """Normalized per-control expected evidence inputs for validation."""
    control_id: str
    required_audit_evidence: list[RequiredAuditEvidence]
    required_policy_evidence: list[RequiredPolicyEvidence] = field(default_factory=list)


@dataclass(frozen=True)
class ValidationContext:
    """All inputs a validator may need. Passed to every validator unchanged."""
    control_id: str
    item_ids: list[uuid.UUID]
    csv_paths: list[str]
    csv_cache: dict[str, tuple[bytes, list[str]]]
    events_by_csv: dict[str, list[dict[str, Any]]]
    timestamps: list[datetime]
    required_defs: list[RequiredAuditEvidence]
    time_start: datetime
    time_end: datetime
    required_policy_defs: list[RequiredPolicyEvidence] = field(default_factory=list)
    policy_cache: dict[str, bytes] = field(default_factory=dict)


class EvidencePack(BaseModel):
    """Pydantic model validating an `evidence_packs` DB row."""
    pack_id: uuid.UUID
    control_set: str
    tenant_id: str
    time_window_start: datetime
    time_window_end: datetime
    generated_by: uuid.UUID
    created_at: Optional[datetime] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_finding(
    rule_id: str,
    severity: str,
    message: str,
    control_id: str | None = None,
) -> dict[str, Any]:
    """Construct a finding dict. control_id is None for pack-level findings."""
    return {
        "rule_id": rule_id,
        "severity": severity,
        "message": message,
        "control_id": control_id,
    }


def _apply_strict_mode(findings: list[dict[str, Any]], *, strict_mode: bool) -> list[dict[str, Any]]:
    """Promote warning findings to errors when strict mode is enabled."""
    if not strict_mode:
        return findings

    promoted_findings: list[dict[str, Any]] = []
    for finding in findings:
        if str(finding.get("severity", "")).upper() == "WARNING":
            promoted_findings.append({**finding, "severity": "ERROR"})
        else:
            promoted_findings.append(finding)
    return promoted_findings


def _parse_datetime(value: Any, *, name: str) -> datetime:
    """Parse a datetime value (string or datetime) into UTC-aware datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    else:
        raise ValueError(f"time_window.{name} must be a datetime or ISO string.")

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt


def _extract_reason_codes(payload: Any) -> set[str]:
    """Extract reason codes from an audit-event JSON payload."""
    if not isinstance(payload, dict):
        return set()

    codes: set[str] = set()

    response_payload = payload.get("response_payload")
    if isinstance(response_payload, dict):
        reasons = response_payload.get("reasons")
        if isinstance(reasons, list):
            for item in reasons:
                if isinstance(item, dict) and "code" in item and item["code"] is not None:
                    codes.add(str(item["code"]))
    return codes


def _parse_payload_json(payload_raw: str) -> Any:
    """Parse payload JSON, with support for single quoted JSON if standard parsing fails."""
    try:
        return json.loads(payload_raw)
    except json.JSONDecodeError as first_error:
        stripped_payload = payload_raw.strip()
        if not stripped_payload or stripped_payload[0] not in "[{" or "'" not in stripped_payload:
            raise first_error

        normalized_chars: list[str] = []
        in_single_quote = False
        in_double_quote = False
        is_escaped = False

        for char in stripped_payload:
            if is_escaped:
                normalized_chars.append(char)
                is_escaped = False
                continue

            if char == "\\":
                normalized_chars.append(char)
                is_escaped = True
                continue

            if char == "'" and not in_double_quote:
                normalized_chars.append('"')
                in_single_quote = not in_single_quote
                continue

            if char == '"' and not in_single_quote:
                normalized_chars.append(char)
                in_double_quote = not in_double_quote
                continue

            normalized_chars.append(char)

        if in_single_quote or in_double_quote:
            raise first_error

        return json.loads("".join(normalized_chars))


def _parse_csv_events(csv_bytes: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse CSV bytes into a list of audit events."""
    logger.debug("Parsing CSV bytes: size=%d", len(csv_bytes))
    text = csv_bytes.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))

    events: list[dict[str, Any]] = []
    errors: list[str] = []

    for i, row in enumerate(reader, start=2):  # header is line 1
        ts_raw = row.get("timestamp")
        event_type = row.get("event_type")
        payload_raw = row.get("payload")

        if not ts_raw or not str(ts_raw).strip():
            errors.append(f"row {i}: missing timestamp")
            continue
        if not event_type or not str(event_type).strip():
            errors.append(f"row {i}: missing event_type")
            continue

        try:
            ts = _parse_datetime(str(ts_raw), name="timestamp")
        except Exception:
            errors.append(f"row {i}: invalid timestamp '{ts_raw}'")
            continue

        payload = None
        if payload_raw is not None and str(payload_raw).strip():
            try:
                payload = _parse_payload_json(str(payload_raw))
            except Exception as e:
                errors.append(f"row {i}: invalid JSON in payload: {e}")
                continue

        reason_codes = _extract_reason_codes(payload)

        events.append({
            "timestamp": ts,
            "event_type": str(event_type),
            "reason_codes": reason_codes,
        })

    logger.debug("Parsed CSV events: events=%d errors=%d", len(events), len(errors))
    return events, errors


def _normalize_expected_controls(expected_controls: list[dict[str, Any]]) -> list[ExpectedControlEvidence]:
    """Normalize caller-provided expected_controls into validation-ready inputs."""
    normalized: list[ExpectedControlEvidence] = []
    for ctrl in expected_controls:
        control_id = ctrl.get("control_id")
        if not control_id:
            raise ValueError("expected_controls must include control_id for each control.")

        required_raw = ctrl.get("required_evidence") or []
        required_defs: list[RequiredAuditEvidence] = []
        for entry in required_raw:
            if entry.get("type") != "audit_event":
                continue
            pattern = entry.get("pattern")
            if not pattern:
                raise ValueError(
                    f"control '{control_id}' audit_event evidence requires a non-empty pattern."
                )

            filename = entry.get("filename")
            if not filename or not str(filename).strip():
                raise ValueError(
                    f"control '{control_id}' audit_event evidence requires a non-empty filename."
                )
            normalized_filename = str(filename).strip()

            filt = entry.get("filter") if isinstance(entry.get("filter"), dict) else None
            reason_code = None
            if filt and filt.get("reason_code") is not None:
                raw_rc = filt["reason_code"]
                if isinstance(raw_rc, list):
                    codes = [str(c).strip() for c in raw_rc if str(c).strip()]
                    if codes:
                        reason_code = codes
                elif str(raw_rc).strip():
                    reason_code = str(raw_rc).strip()

            required_defs.append(
                RequiredAuditEvidence(
                    pattern=str(pattern),
                    reason_code=reason_code,
                    raw_filter=filt,
                    filename=normalized_filename,
                )
            )

        # Populate required policy evidence from entries with type == 'policy'
        policy_defs: list[RequiredPolicyEvidence] = []
        for entry in required_raw:
            if entry.get("type") != "policy":
                continue
            path = entry.get("path")
            if not path or not str(path).strip():
                raise ValueError(
                    f"control '{control_id}' policy evidence requires a non-empty path."
                )
            filename = entry.get("filename")
            if not filename or not str(filename).strip():
                raise ValueError(
                    f"control '{control_id}' policy evidence requires a non-empty filename."
                )
            policy_defs.append(
                RequiredPolicyEvidence(
                    path=str(path).strip(),
                    filename=str(filename).strip(),
                )
            )

        normalized.append(
            ExpectedControlEvidence(
                control_id=str(control_id),
                required_audit_evidence=required_defs,
                required_policy_evidence=policy_defs,
            )
        )
    return normalized


def _basename(path: str) -> str:
    """Return basename from ZIP-style or OS-style path."""
    return re.split(r"[\\/]", str(path))[-1]


def _expected_csv_name(filename: str) -> str:
    """Normalize required filename into a CSV basename (appends .csv if missing)."""
    base = _basename(filename).strip().lower()
    return base if base.endswith(".csv") else f"{base}.csv"


def _choose_control_csv_path(
    control_files: Iterable[str],
    required_defs: Iterable[RequiredAuditEvidence] | None = None,
) -> list[str]:
    """Select CSV paths within a control folder for validation"""
    csv_files = sorted([p for p in control_files if str(p).lower().endswith(".csv")])
    if not csv_files:
        return []
    if required_defs:
        required_names = {
            _expected_csv_name(required_def.filename)
            for required_def in required_defs
        }
        return [
            p for p in csv_files
            if _basename(p).lower() in required_names
        ]

    return []


def _get_control_csv_paths(
    control_id: str,
    zip_entries: list[str],
    required_defs: Iterable[RequiredAuditEvidence] | None = None,
) -> list[str]:
    """Return selected CSV paths for a control from ZIP entries."""
    control_folder_re = re.compile(rf"^control[-_ ]?{re.escape(control_id)}/", flags=re.IGNORECASE)
    control_files = [p for p in zip_entries if control_folder_re.match(str(p))]
    return _choose_control_csv_path(control_files, required_defs)


# ---------------------------------------------------------------------------
# Per-control validators
# ---------------------------------------------------------------------------

def _run_val001(ctx: ValidationContext) -> list[dict[str, Any]]:
    """VAL001: per-control completeness check.

    Verifies:
    1. Control has required evidence definitions.
    2. Required files are present in the evidence pack (by filename, case-insensitive).
    3. Evidence pack item rows exist for the control.
    """
    findings: list[dict[str, Any]] = []

    if not ctx.required_defs and not ctx.required_policy_defs:
        findings.append(_make_finding(
            "VAL001", "ERROR",
            f"No required evidence definitions for control {ctx.control_id}.",
            ctx.control_id,
        ))
        return findings

    found_basenames = {_basename(p).lower() for p in ctx.csv_paths}
    missing_csvs = [
        req.filename for req in ctx.required_defs
        if _expected_csv_name(req.filename) not in found_basenames
    ]
    if missing_csvs:
        findings.append(_make_finding(
            "VAL001", "ERROR",
            (
                f"Evidence pack incomplete for control {ctx.control_id}: "
                f"missing required CSVs: {', '.join(missing_csvs)}"
            ),
            ctx.control_id,
        ))
    
    found_jsons = {str(p).strip().lower() for p in ctx.policy_cache.keys()}
    missing_jsons = [ req.filename for req in ctx.required_policy_defs
        if req.filename.strip().lower() not in found_jsons
    ]
    if missing_jsons:
        findings.append(_make_finding(
            "VAL001", "ERROR",
            (
                f"Evidence pack incomplete for control {ctx.control_id}: "
                f"missing required JSONs: {', '.join(missing_jsons)}"
            ),
            ctx.control_id,
        ))
    if not ctx.item_ids:
        findings.append(_make_finding(
            "VAL001", "ERROR",
            f"No evidence pack items found for control {ctx.control_id}.",
            ctx.control_id,
        ))

    return findings


def _run_val002(ctx: ValidationContext) -> list[dict[str, Any]]:
    """VAL002: Not Implemented"""
    return []


def _run_val003(ctx: ValidationContext) -> list[dict[str, Any]]:
    """VAL003: evidence items must be valid.

    For audit events:
    1. Checks required columns are present in the CSV.
    2. Checks at least one event matches the required pattern and optional reason_code filter.

    For policy evidence:
    1. Checks the required policy file is present and non-empty.
    2. Checks the required policy file contains valid JSON.
    """
    findings: list[dict[str, Any]] = []

    # --- Audit event: column completeness check ---
    for csv_path in ctx.csv_paths:
        csv_bytes, _ = ctx.csv_cache.get(csv_path, (b"", []))
        if not csv_bytes:
            continue
        text = csv_bytes.decode("utf-8", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        if reader.fieldnames is not None:
            headers = {h.strip().lower() for h in reader.fieldnames}
            missing_cols = _AUDIT_EVENT_COLUMNS - headers
            if missing_cols:
                findings.append(_make_finding(
                    "VAL003", "ERROR",
                    (
                        f"CSV '{_basename(csv_path)}' is missing required "
                        f"audit event columns: {', '.join(sorted(missing_cols))}"
                    ),
                    ctx.control_id,
                ))

    # --- Audit event: event-type + reason_code pattern matching (per-file) ---
    for req in ctx.required_defs:
        target_csv_name = _expected_csv_name(req.filename)
        target_events: list[dict[str, Any]] = []
        for csv_path, csv_events in ctx.events_by_csv.items():
            if _basename(csv_path).lower() == target_csv_name:
                target_events.extend(csv_events)
        def _reason_code_matches(ev: dict[str, Any]) -> bool:
            if not req.reason_code:
                return True
            ev_codes = ev.get("reason_codes", set())
            if isinstance(req.reason_code, list):
                return any(code in ev_codes for code in req.reason_code)
            return req.reason_code in ev_codes

        matched = any(
            fnmatch.fnmatchcase(ev["event_type"], req.pattern)
            and _reason_code_matches(ev)
            for ev in target_events
        )
        if not matched:
            rc_label = (
                "[" + ", ".join(f"'{c}'" for c in req.reason_code) + "]"
                if isinstance(req.reason_code, list)
                else f"'{req.reason_code}'"
            ) if req.reason_code else None
            findings.append(_make_finding(
                "VAL003", "ERROR",
                (
                    f"No audit events matched pattern '{req.pattern}' in '{req.filename}'"
                    + (f" with reason_code {rc_label}" if rc_label else "")
                ),
                ctx.control_id,
            ))

    # --- Policy evidence: presence and JSON validity check ---
    for pol_def in ctx.required_policy_defs:
        cache_key = pol_def.filename.strip().lower()
        json_bytes = ctx.policy_cache.get(cache_key)

        if not json_bytes or not json_bytes.strip():
            findings.append(_make_finding(
                "VAL003", "ERROR",
                f"Policy artifact '{pol_def.filename}' is empty for control {ctx.control_id}.",
                ctx.control_id,
            ))
            continue

        try:
            content = json.loads(json_bytes)
            if not isinstance(content, dict):
                findings.append(_make_finding(
                    "VAL003", "ERROR",
                    f"Policy artifact '{pol_def.filename}' must contain a JSON object (got {type(content).__name__}) for control {ctx.control_id}.",
                    ctx.control_id,
                ))
                continue
            # Non existent path is a json file but with no result key
            if "result" not in content and not content.get("result"):
                findings.append(_make_finding(
                    "VAL003", "ERROR",
                    f"Policy artifact '{pol_def.filename}' lacks proof of existence — required key missing for control {ctx.control_id}.",
                    ctx.control_id,
                ))
                continue

        except (json.JSONDecodeError, ValueError):
            findings.append(_make_finding(
                "VAL003", "ERROR",
                f"Policy artifact '{pol_def.filename}' is not valid JSON for control {ctx.control_id}.",
                ctx.control_id,
            ))
            continue

    return findings


def _run_val004(ctx: ValidationContext) -> list[dict[str, Any]]:
    """VAL004: timeline gaps > 24 h."""
    findings = []
    if ctx.timestamps:
        for i in range(len(ctx.timestamps) - 1):
            delta = ctx.timestamps[i + 1] - ctx.timestamps[i]
            gap_hours = delta.total_seconds() / 3600.0
            if gap_hours > 24:
                findings.append(_make_finding(
                    "VAL004", "WARNING",
                    (
                        f"Gap of {gap_hours:.0f} hours detected between "
                        f"{ctx.timestamps[i].isoformat()} and {ctx.timestamps[i + 1].isoformat()}"
                    ),
                    ctx.control_id,
                ))
    return findings


def _run_val005(ctx: ValidationContext) -> list[dict[str, Any]]:
    """VAL005: all timestamps must fall within the requested time window.

    Note: time-window validation only applies when audit evidence is required.
    Controls that require policy evidence only are exempt — policy JSON artifacts
    are point-in-time snapshots and carry no auditable timestamp.
    """
    if ctx.required_defs:
        if not ctx.timestamps:
            return [_make_finding(
                "VAL005", "ERROR",
                f"No timestamps found in evidence for control {ctx.control_id}.",
                ctx.control_id,
            )]
    return [
        _make_finding(
            "VAL005", "ERROR",
            f"Timestamp {ts.isoformat()} is outside the requested time window.",
            ctx.control_id,
        )
        for ts in ctx.timestamps
        if not (ctx.time_start <= ts <= ctx.time_end)
    ]


# ---------------------------------------------------------------------------
# Evidence item validators (per-control)
# ---------------------------------------------------------------------------

VALIDATOR_REGISTRY: OrderedDict[str, Callable[[ValidationContext], list[dict[str, Any]]]] = OrderedDict([
    ("VAL001", _run_val001),
    ("VAL002", _run_val002),
    ("VAL003", _run_val003),
    ("VAL004", _run_val004),
    ("VAL005", _run_val005),
])


def _run_validators(ctx: ValidationContext) -> list[dict[str, Any]]:
    """Run every registered validator in order, short-circuiting on VAL001 errors."""
    all_findings: list[dict[str, Any]] = []
    for rule_id, validator in VALIDATOR_REGISTRY.items():
        findings = validator(ctx)
        all_findings.extend(findings)
        if rule_id == "VAL001" and findings:
            break
    return all_findings


# ---------------------------------------------------------------------------
# Status derivation
# ---------------------------------------------------------------------------

def _make_item_result(
    item_id: uuid.UUID | None,
    findings: list[dict[str, Any]],
    *,
    csv_errors: list[str] | None = None,
    has_warning: bool | None = None,
) -> dict[str, Any]:
    """Build a per-item result dict from a finding list."""
    status, notes = _derive_item_status(findings, csv_errors=csv_errors)
    return {
        "item_id": item_id,
        "item_status": status,
        "validation_notes": notes,
        "has_warning": has_warning if has_warning is not None else bool(
            findings and any(f["severity"] == "WARNING" for f in findings)
        ),
    }


def _derive_item_status(findings: list[dict[str, Any]], csv_errors: list[str] = None) -> tuple[str, str]:
    """Return (item_status, validation_notes) derived from the finding list."""
    errors = [f for f in findings if f["severity"] == "ERROR"]

    all_parts = []
    if csv_errors:
        all_parts.append(f"CSV errors: {'; '.join(csv_errors)}")

    if any(f["rule_id"] == "VAL001" for f in findings):
        item_status = "missing"
    elif errors or csv_errors:
        item_status = "insufficient"
    else:
        item_status = "validated"

    if not findings:
        notes = "Validation passed."
    else:
        by_rule: dict[str, list] = defaultdict(list)
        for f in findings:
            by_rule[f["rule_id"]].append(f)
        parts = [
            f"{rule_id} {'warning' if rule_findings[0]['severity'] == 'WARNING' else 'failed'}"
            for rule_id, rule_findings in by_rule.items()
        ]
        notes = "; ".join(parts)
    all_parts.append(notes)
    notes = "\n".join(all_parts)

    return item_status, notes


def _build_validation_details(pack_findings: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize validator outcomes from pack-level and evidence-item validators."""
    all_rule_ids = list(VALIDATOR_REGISTRY.keys())
    rule_status_by_id = {rule_id: "passed" for rule_id in all_rule_ids}

    for finding in pack_findings:
        rule_id = finding.get("rule_id")
        if rule_id not in rule_status_by_id:
            continue

        level = str(finding.get("level") or finding.get("severity") or "").upper()
        current_status = rule_status_by_id[rule_id]

        if level == "ERROR":
            rule_status_by_id[rule_id] = "failed"
        elif level == "WARNING" and current_status == "passed":
            rule_status_by_id[rule_id] = "warning"

    return {
        "rules_evaluated": len(all_rule_ids),
        "rules_passed": sum(1 for status in rule_status_by_id.values() if status == "passed"),
        "rules_warning": sum(1 for status in rule_status_by_id.values() if status == "warning"),
        "rules_failed": sum(1 for status in rule_status_by_id.values() if status == "failed"),
        "findings": pack_findings,
    }


# ---------------------------------------------------------------------------
# S3 / ZIP helpers
# ---------------------------------------------------------------------------

async def _read_csv_from_zip(
    storage: S3StorageAdapter, pack_id: str, csv_path: str
) -> tuple[bytes, list[str]]:
    """Read CSV from ZIP with error handling."""
    try:
        logger.debug("Downloading CSV from ZIP: pack_id=%s path=%s", pack_id, csv_path)
        loop = asyncio.get_running_loop()
        csv_bytes = await loop.run_in_executor(None, storage.zipDownloadStreaming, pack_id, csv_path)
        logger.debug("Downloaded CSV: pack_id=%s path=%s bytes=%d", pack_id, csv_path, len(csv_bytes or b""))
        return csv_bytes, []
    except FileNotFoundError:
        logger.warning("CSV not found in ZIP: pack_id=%s path=%s", pack_id, csv_path)
        return b"", [f"{csv_path}: file not found in ZIP"]
    except Exception as exc:
        logger.exception("Failed to read CSV from ZIP: pack_id=%s path=%s error=%s", pack_id, csv_path, exc)
        return b"", [f"Failed to read {csv_path} from ZIP"]


async def _prefetch_csv_cache(
    storage: S3StorageAdapter,
    pack_id: str,
    csv_paths: Iterable[str],
    max_concurrency: int = _CSV_PREFETCH_CONCURRENCY,
) -> dict[str, tuple[bytes, list[str]]]:
    """Download CSV files with bounded concurrency."""
    ordered_paths = sorted(set(csv_paths))
    if not ordered_paths:
        logger.info("No CSV paths to prefetch: pack_id=%s", pack_id)
        return {}
    logger.info(
        "Prefetching CSV files: pack_id=%s files=%d concurrency=%d",
        pack_id,
        len(ordered_paths),
        max(1, max_concurrency),
    )

    semaphore = asyncio.Semaphore(max(1, max_concurrency))

    async def _fetch_one(path: str) -> tuple[bytes, list[str]]:
        async with semaphore:
            return await _read_csv_from_zip(storage, pack_id, path)

    results = await asyncio.gather(*(_fetch_one(path) for path in ordered_paths), return_exceptions=True)

    cache: dict[str, tuple[bytes, list[str]]] = {}
    for path, result in zip(ordered_paths, results):
        if isinstance(result, Exception):
            logger.exception("CSV prefetch task failed: pack_id=%s path=%s error=%s", pack_id, path, result)
            cache[path] = (b"", [f"{path}: read failed"])
        else:
            cache[path] = result
    return cache


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------


async def _load_controls_and_definitions(
    db: DatabaseService, control_set: str
) -> tuple[list[ExpectedControlEvidence], dict[str, str]]:
    """Load controls and normalize expected evidence."""
    logger.info("Loading controls for control_set=%s", control_set)
    cs_rows = await db.find(
        table="controls_to_control_set",
        filters=[{"field": "control_set", "value": control_set}],
    )
    cs_control_ids = [r["control_id"] for r in cs_rows if "control_id" in r]
    if not cs_control_ids:
        logger.warning("No control mappings found for control_set=%s", control_set)
        raise HTTPException(
            status_code=404,
            detail=f"No controls mapped to control_set='{control_set}'.",
        )

    expected_controls = await db.find(
        table="controls",
        filters=[{"field": "control_id", "operator": "in", "value": cs_control_ids}],
    )
    if not expected_controls:
        logger.warning("No active controls found for control_set=%s", control_set)
        raise HTTPException(
            status_code=404,
            detail=f"No active controls found for control_set='{control_set}'.",
        )

    normalized_controls = _normalize_expected_controls(expected_controls)
    if not normalized_controls:
        logger.error("Normalized controls were empty for control_set=%s", control_set)
        raise ValueError("expected_controls must contain at least one control.")

    title_by_control_id = {
        str(ctrl["control_id"]): ctrl.get("title", str(ctrl["control_id"]))
        for ctrl in expected_controls if "control_id" in ctrl
    }
    return normalized_controls, title_by_control_id


async def _load_evidence_pack_items(
    db: DatabaseService,
    pack_id: str,
    normalized_control_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """Load existing evidence pack items, returning full item rows grouped by control_id."""
    logger.info("Loading evidence_pack_items: pack_id=%s controls=%d", pack_id, len(normalized_control_ids))
    existing_item_rows = await db.find(
        table="evidence_pack_items",
        filters=[
            {"field": "pack_id", "value": pack_id},
            {"field": "evidence_type", "operator": "in", "value": ["audit_events", "policy"]},
            {"field": "control_id", "operator": "in", "value": normalized_control_ids},
        ],
    )
    items_by_control: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in existing_item_rows:
        if "control_id" in r and "item_id" in r:
            items_by_control[str(r["control_id"])].append(r)

    return dict(items_by_control)


def _coerce_item_id(value: Any) -> uuid.UUID:
    """Return a normalized UUID for an evidence_pack_items primary key value."""
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


# ---------------------------------------------------------------------------
# Evidence definition ↔ item matching
# ---------------------------------------------------------------------------

def _match_items_to_defs(
    item_rows: list[dict[str, Any]],
    expected: ExpectedControlEvidence,
) -> list[tuple[uuid.UUID | None, RequiredAuditEvidence | RequiredPolicyEvidence]]:
    """Pair each required evidence definition with its evidence_pack_items row.

    Matches each def against the item whose evidence_filename matches req.filename
    (case-insensitive). Items with no evidence_filename (legacy rows) are skipped.
    If no item matches a def, item_id is None.
    """
    items_with_filename = [r for r in item_rows if r.get("evidence_filename")]

    matched: list[tuple[uuid.UUID | None, RequiredAuditEvidence | RequiredPolicyEvidence]] = []

    for req in [*expected.required_audit_evidence, *expected.required_policy_evidence]:
        req_name = req.filename.strip().lower()
        item = next(
            (r for r in items_with_filename if str(r["evidence_filename"]).strip().lower() == req_name),
            None,
        )
        matched.append((_coerce_item_id(item["item_id"]) if item else None, req))

    return matched


# ---------------------------------------------------------------------------
# Single-control validation
# ---------------------------------------------------------------------------

async def _validate_single_control(
    expected: ExpectedControlEvidence,
    item_rows: list[dict[str, Any]],
    control_title: str,
    csv_paths: list[str],
    csv_cache: dict[str, tuple[bytes, list[str]]],
    time_start: datetime,
    time_end: datetime,
    strict_mode: bool = False,
    policy_cache: dict[str, bytes] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate a single control, producing per-evidence-definition item statuses."""
    control_id = expected.control_id
    logger.info("Validating control: control_id=%s items=%d", control_id, len(item_rows))

    # Parse all CSVs upfront so every validator shares the same parsed event data.
    events: list[dict[str, Any]] = []
    events_by_csv: dict[str, list[dict[str, Any]]] = {}
    csv_errors_by_path: dict[str, list[str]] = {}
    for csv_path in csv_paths:
        csv_bytes, read_errors = csv_cache.get(csv_path, (b"", [f"{csv_path}: not in cache"]))
        per_file_events: list[dict[str, Any]] = []
        per_file_errors = list(read_errors)
        if csv_bytes:
            parsed, parse_errors = _parse_csv_events(csv_bytes)
            per_file_events.extend(parsed)
            per_file_errors.extend(parse_errors)
        events_by_csv[csv_path] = per_file_events
        csv_errors_by_path[csv_path] = per_file_errors
        events.extend(per_file_events)

    all_item_ids = [
        _coerce_item_id(r["item_id"])
        for r in item_rows if "item_id" in r
    ]

    # Match each required evidence definition to its DB item row.
    matched_pairs = _match_items_to_defs(item_rows, expected)

    # If there are no evidence definitions at all, run VAL001 once at the
    # control level to produce the standard "no required evidence" finding.
    if not matched_pairs:
        no_def_ctx = ValidationContext(
            control_id=control_id,
            item_ids=all_item_ids,
            csv_paths=[], csv_cache={}, events_by_csv={},
            timestamps=[], required_defs=[], time_start=time_start, time_end=time_end,
            required_policy_defs=[], policy_cache={},
        )
        no_def_findings = _run_validators(no_def_ctx)
        no_def_findings = _apply_strict_mode(no_def_findings, strict_mode=strict_mode)
        return (
            {
                "item_ids": all_item_ids,
                "per_item_results": [],
                "control_id": control_id,
                "control_title": control_title,
                "item_status": "missing",
                "has_warning": False,
            },
            no_def_findings,
        )

    # Validate each definition independently and collect per-item results.
    per_item_results: list[dict[str, Any]] = []
    all_findings: list[dict[str, Any]] = []

    for item_id, req_def in matched_pairs:
        if isinstance(req_def, RequiredAuditEvidence):
            def_csv_paths = [p for p in csv_paths if _basename(p).lower() == _expected_csv_name(req_def.filename)]
            def_csv_errors = [e for p in def_csv_paths for e in csv_errors_by_path.get(p, [])]
            def_events_by_csv = {p: events_by_csv[p] for p in def_csv_paths if p in events_by_csv}
            def_events = [ev for evs in def_events_by_csv.values() for ev in evs]
            def_timestamps = sorted(ev["timestamp"] for ev in def_events)
            def_policy_cache: dict[str, bytes] = {}
        elif isinstance(req_def, RequiredPolicyEvidence):
            cache_key = req_def.filename.strip().lower()
            def_csv_paths, def_csv_errors, def_events_by_csv, def_events, def_timestamps = [], [], {}, [], []
            normalized_policy_cache = policy_cache or {}
            def_policy_cache = {cache_key: normalized_policy_cache[cache_key]} if cache_key in normalized_policy_cache else {}
        else:
            raise TypeError(f"Unhandled evidence definition type: {type(req_def).__name__}")

        ctx = ValidationContext(
            control_id=control_id,
            item_ids=[item_id] if item_id else [],
            csv_paths=def_csv_paths,
            csv_cache=csv_cache if isinstance(req_def, RequiredAuditEvidence) else {},
            events_by_csv=def_events_by_csv,
            timestamps=def_timestamps,
            required_defs=[req_def] if isinstance(req_def, RequiredAuditEvidence) else [],
            time_start=time_start,
            time_end=time_end,
            required_policy_defs=[req_def] if isinstance(req_def, RequiredPolicyEvidence) else [],
            policy_cache=def_policy_cache,
        )

        raw_findings = _run_validators(ctx)
        raw_findings = _apply_strict_mode(raw_findings, strict_mode=strict_mode)

        per_item_results.append(_make_item_result(item_id, raw_findings, csv_errors=def_csv_errors))
        all_findings.extend(raw_findings)

    # Aggregate worst-case status across all defs for pack-level flags.
    _status_rank = {"missing": 2, "insufficient": 1, "validated": 0}
    aggregate_status = max(
        (r["item_status"] for r in per_item_results),
        key=lambda s: _status_rank.get(s, 0),
        default="missing" if not per_item_results else "validated",
    )

    return (
        {
            "item_ids": all_item_ids,
            "per_item_results": per_item_results,
            "control_id": control_id,
            "control_title": control_title,
            "item_status": aggregate_status,
            "has_warning": bool(all_findings and any(f["severity"] == "WARNING" for f in all_findings)),
        },
        all_findings,
    )


# ---------------------------------------------------------------------------
# Persist helpers
# ---------------------------------------------------------------------------

async def _persist_control_results(
    db: DatabaseService, control_results: list[dict[str, Any]]
) -> None:
    """Persist per-evidence-definition validation results to each evidence_pack_items row."""
    logger.info("Persisting control validation results: controls=%d", len(control_results))
    for r in control_results:
        for per_item in r.get("per_item_results", []):
            item_id = per_item.get("item_id")
            if item_id is None:
                # Definition has no matching item row (unmatched def) — nothing to update.
                continue
            logger.debug(
                "Updating evidence_pack_item: item_id=%s control_id=%s status=%s",
                item_id, r["control_id"], per_item["item_status"],
            )
            await db.update(
                table="evidence_pack_items",
                primary_key={"item_id": item_id},
                updates={
                    "item_status": per_item["item_status"],
                    "validation_notes": per_item.get("validation_notes"),
                },
            )


async def _persist_pack_status(
    db: DatabaseService,
    pack_id: uuid.UUID | str,
    status_response: str,
    validation_status: str,
    control_results: list[dict[str, Any]],
    validation_details: dict[str, Any],
) -> None:
    """Persist pack-level status."""
    logger.info("Persisting pack status: pack_id=%s status=%s", pack_id, status_response)
    total_controls = len(control_results)
    controls_with_missing_evidence = sum(1 for r in control_results if r["item_status"] == "missing")
    controls_with_evidence = total_controls - controls_with_missing_evidence

    now = datetime.now(timezone.utc)

    await db.update(
        table="evidence_packs",
        primary_key={"pack_id": pack_id},
        updates={
            "status": status_response,
            "validation_status": validation_status,
            "validation_details": validation_details,
            "validated_at": now,
            "total_controls": total_controls,
            "controls_with_evidence": controls_with_evidence,
            "controls_missing_evidence": controls_with_missing_evidence,
        },
    )


# ---------------------------------------------------------------------------
# Pack-level validation derivation
# ---------------------------------------------------------------------------

def _derive_validation_status(pack_failed: bool, pack_incomplete: bool, pack_warnings_only: bool) -> str:
    """Derive the pack validation outcome from aggregated control flags."""
    if pack_failed:
        return "failed"
    if pack_incomplete:
        return "incomplete"
    if pack_warnings_only:
        return "complete_with_warnings"
    return "complete"


# ---------------------------------------------------------------------------
# Response builder
# ---------------------------------------------------------------------------

def _build_response(
    pack_id: str,
    tenant_id: str,
    control_set: str,
    time_start: datetime,
    time_end: datetime,
    validation_status: str,
    status_response: str,
    requested_by: uuid.UUID,
    requested_at_value: datetime,
    now: datetime,
    control_results: list[dict[str, Any]],
    validation_details: dict[str, Any],
    artifact_ref: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Build final API response."""
    total_controls = len(control_results)
    controls_complete = sum(
        1 for r in control_results
        if r["item_status"] == "validated" and not r.get("has_warning")
    )
    controls_warning = sum(
        1 for r in control_results
        if r["item_status"] == "validated" and r.get("has_warning")
    )
    controls_incomplete = sum(
        1 for r in control_results
        if r["item_status"] == "missing"
    )
    controls_failed = sum(
        1 for r in control_results
        if r["item_status"] == "insufficient"
    )

    evidence_items = [
        {
            "item_id": per_item["item_id"],
            "control_id": r["control_id"],
            "control_title": r["control_title"],
            "status": per_item["item_status"],
            "test_results": [],
        }
        for r in control_results
        for per_item in r.get("per_item_results", [])
        if per_item.get("item_id") is not None
    ]

    summary = {
        "total_controls": total_controls,
        "controls_complete": controls_complete,
        "controls_warning": controls_warning,
        "controls_failed": controls_failed,
        "controls_incomplete": controls_incomplete,
    }

    return {
        "pack_id": pack_id,
        "tenant_id": tenant_id,
        "control_set": control_set,
        "time_window": {"start": time_start.isoformat(), "end": time_end.isoformat()},
        "status": status_response,
        "requested_by": requested_by,
        "requested_at": requested_at_value.isoformat(),
        "completed_at": now.isoformat(),
        "summary": summary,
        "validation_status": validation_status,
        "validation_details": validation_details,
        "evidence_items": evidence_items,
        "artifact_ref": artifact_ref,
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def evidencePackValidationService(
    *,
    pack: EvidencePack,
    storage: S3StorageAdapter,
    db: DatabaseService,
    strict_mode: bool = False,
    x_trace_id: str = "",
    x_request_id: str = "",
) -> dict[str, Any]:
    """Validate an evidence pack ZIP and persist per-control validation results."""
    pack_id = pack.pack_id
    logger.info("Starting evidence pack validation: pack_id=%s tenant_id=%s", pack_id, pack.tenant_id)
    if not hasattr(storage, "listFilesInZip") or not hasattr(storage, "zipDownloadStreaming"):
        logger.error("Storage adapter missing required methods for pack_id=%s", pack_id)
        raise TypeError("storage must provide listFilesInZip(pack_id) and zipDownloadStreaming(pack_id, file_path).")

    _validation_start = time.monotonic()
    time_start = pack.time_window_start.astimezone(timezone.utc)
    time_end = pack.time_window_end.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    requested_at_value = pack.created_at.astimezone(timezone.utc) if pack.created_at else now

    # Load controls and items
    normalized_controls, title_by_control_id = await _load_controls_and_definitions(db, pack.control_set)
    normalized_control_ids = [c.control_id for c in normalized_controls]
    item_rows_by_control = await _load_evidence_pack_items(db, pack_id, normalized_control_ids)

    # Get ZIP contents
    loop = asyncio.get_running_loop()
    try:
        zip_entries = await loop.run_in_executor(None, storage.listFilesInZip, pack_id)
    except FileNotFoundError as exc:
        logger.warning("Evidence pack ZIP not found: pack_id=%s error=%s", pack_id, exc)
        raise HTTPException(status_code=404, detail=f"Evidence pack ZIP for '{pack_id}' not found.") from exc
    if not isinstance(zip_entries, list):
        logger.error("listFilesInZip returned invalid type: pack_id=%s type=%s", pack_id, type(zip_entries).__name__)
        raise TypeError("storage.listFilesInZip(pack_id) must return a list of zip entry paths.")

    # Build the control-to-CSV map once to eliminate repeated ZIP scans.
    csv_paths_by_control: dict[str, list[str]] = {}
    all_relevant_paths: set[str] = set()
    for expected in normalized_controls:
        paths = _get_control_csv_paths(
            expected.control_id,
            zip_entries,
            expected.required_audit_evidence,
        )
        csv_paths_by_control[expected.control_id] = paths
        all_relevant_paths.update(paths)

    csv_cache = await _prefetch_csv_cache(storage, pack_id, all_relevant_paths)

    # Pre-fetch policy JSON files per control, using bounded parallelism (same approach as CSV).
    policy_cache_by_control: dict[str, dict[str, bytes]] = {}

    # Build a flat list of (control_id, expected_filename, zip_path) tuples to fetch.
    _policy_fetch_targets: list[tuple[str, str, str]] = []
    for expected in normalized_controls:
        control_folder_re = re.compile(
            rf"^control[-_ ]?{re.escape(expected.control_id)}/",
            flags=re.IGNORECASE,
        )
        for pol_def in expected.required_policy_evidence:
            expected_filename = pol_def.filename.strip().lower()
            for entry in zip_entries:
                if control_folder_re.match(entry) and _basename(entry).lower() == expected_filename:
                    _policy_fetch_targets.append((expected.control_id, expected_filename, entry))
                    break  # first match wins per definition

    _policy_semaphore = asyncio.Semaphore(max(1, _CSV_PREFETCH_CONCURRENCY))

    async def _fetch_policy(control_id: str, expected_filename: str, zip_path: str) -> tuple[str, str, bytes | None]:
        async with _policy_semaphore:
            try:
                data = await loop.run_in_executor(
                    None, storage.zipDownloadStreaming, str(pack_id), zip_path
                )
                return control_id, expected_filename, data
            except Exception as exc:
                logger.warning(
                    "Failed to prefetch policy artifact: pack_id=%s path=%s error=%s",
                    pack_id, zip_path, exc,
                )
                return control_id, expected_filename, None

    _policy_results = await asyncio.gather(
        *(_fetch_policy(cid, fname, zpath) for cid, fname, zpath in _policy_fetch_targets),
        return_exceptions=False,
    )
    for cid, fname, data in _policy_results:
        if data is not None:
            policy_cache_by_control.setdefault(cid, {})[fname] = data

    # Pack-level VAL001: validate policy_version.json at ZIP root before per-control validation.
    _policy_version_bytes: bytes | None = None
    _pack_validation_findings: list[dict[str, Any]] = []

    if _POLICY_VERSION_FILENAME not in zip_entries:
        _pack_validation_findings.append(_make_finding(
            "VAL001", "ERROR",
            f"Evidence pack is missing required pack-level artifact: {_POLICY_VERSION_FILENAME}",
        ))
    else:
        try:
            _policy_version_bytes = await loop.run_in_executor(
                None, storage.zipDownloadStreaming, str(pack_id), _POLICY_VERSION_FILENAME
            )
        except Exception as exc:
            logger.warning("Failed to read policy_version.json: pack_id=%s error=%s", pack_id, exc)


        if _policy_version_bytes is None:
            _pack_validation_findings.append(_make_finding(
                "VAL001", "ERROR",
                f"{_POLICY_VERSION_FILENAME} could not be read from the evidence pack ZIP.",
            ))
        else:
            try:
                _pv_data = json.loads(_policy_version_bytes.decode("utf-8"))
                _pv_str = _pv_data.get("version") if isinstance(_pv_data, dict) else None
                if not (isinstance(_pv_str, str) and _pv_str.strip()):
                    _pack_validation_findings.append(_make_finding(
                        "VAL001", "ERROR",
                        f"{_POLICY_VERSION_FILENAME} must contain a non-empty 'version' string.",
                    ))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                _pack_validation_findings.append(_make_finding(
                    "VAL001", "ERROR",
                    f"{_POLICY_VERSION_FILENAME} contains invalid JSON: {exc}",
                ))

    # Validate each control while accumulating pack-level status and rule outcomes.
    control_results, pack_findings = [], []
    pack_findings.extend(_pack_validation_findings)
    pack_failed = False
    pack_incomplete = False
    pack_has_warning = False

    if len(_pack_validation_findings) > 0:
        pack_failed = True

    for expected in normalized_controls:
        control_id = expected.control_id
        item_rows = item_rows_by_control.get(control_id, [])
        control_title = title_by_control_id.get(control_id, control_id)

        control_result, findings = await _validate_single_control(
            expected=expected,
            item_rows=item_rows,
            control_title=control_title,
            csv_paths=csv_paths_by_control.get(control_id, []),
            csv_cache=csv_cache,
            time_start=time_start,
            time_end=time_end,
            strict_mode=strict_mode,
            policy_cache=policy_cache_by_control.get(control_id, {}),
        )
        control_results.append(control_result)
        pack_findings.extend(findings)
        item_status = control_result["item_status"]

        if item_status == "missing":
            pack_incomplete = True
        elif item_status == "insufficient":
            pack_failed = True

        if control_result.get("has_warning"):
            pack_has_warning = True

    # Derive pack-level status
    pack_warnings_only = (
        not pack_failed
        and not pack_incomplete
        and pack_has_warning
    )
    validation_status = _derive_validation_status(pack_failed, pack_incomplete, pack_warnings_only)
    status_response = validation_status if validation_status in {"failed", "incomplete"} else "validated"
    validation_details = _build_validation_details(pack_findings)

    artifact_ref = (
        {"artifact_uri": storage.get_s3_url(pack_id), "created_at": now.isoformat()}
        if hasattr(storage, "get_s3_url")
        else None
    )
    gap_count = validation_details.get("rules_failed", 0)
    logger.info(
        "Evidence pack validation completed: pack_id=%s validation_status=%s gap_count=%s tenant_id=%s trace_id=%s",
        pack_id, validation_status, gap_count, pack.tenant_id, x_trace_id,
        extra={
            "pack_id": str(pack_id),
            "validation_status": validation_status,
            "gap_count": gap_count,
            "tenant_id": pack.tenant_id,
            "x-trace-id": x_trace_id,
            "x-request-id": x_request_id,
        },
    )

    # Record OTEL metrics for validation duration and pack outcome.
    _duration_ms = round((time.monotonic() - _validation_start) * 1000, 2)
    _validation_duration_histogram.record(
        _duration_ms,
        {"tenant_id": pack.tenant_id, "control_set": pack.control_set, "validation_status": validation_status},
    )
    if validation_status in {"complete", "complete_with_warnings"}:
        _packs_validated_counter.add(
            1,
            {"tenant_id": pack.tenant_id, "control_set": pack.control_set, "validation_status": validation_status},
        )
    if validation_status == "incomplete":
        _packs_incomplete_counter.add(
            1,
            {"tenant_id": pack.tenant_id, "control_set": pack.control_set},
        )

    # Persist
    await _persist_control_results(db, control_results)
    await _persist_pack_status(
        db,
        pack_id,
        status_response,
        validation_status,
        control_results,
        validation_details,
    )

    # Build and return response
    response = _build_response(
        pack_id=pack_id,
        tenant_id=pack.tenant_id,
        control_set=pack.control_set,
        time_start=time_start,
        time_end=time_end,
        validation_status=validation_status,
        status_response=status_response,
        requested_by=pack.generated_by,
        requested_at_value=requested_at_value,
        now=now,
        control_results=control_results,
        validation_details=validation_details,
        artifact_ref=artifact_ref,
    )
    return response
