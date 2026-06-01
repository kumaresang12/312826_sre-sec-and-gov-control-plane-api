"""
Evidence pack generation service.

Creates the evidence_packs row (status='generating'), returns immediately,
then runs a background task that: collects audit_event evidence per control,
uploads CSV files into a ZIP on S3, and runs VAL001-VAL005 validation checks.
"""
import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any
from collections import defaultdict


from data.storage.s3 import S3StorageAdapter
from service.policyManagerService import PolicyManagerService, PolicyManagerServiceError
from utils.csv_converter import json_to_csv
from utils.waiverOpaMapper import _to_json_value
from service.databaseService import DatabaseService, DatabaseServiceError
from service.evidencePackAuditService import (
    emit_generated,
    emit_generating,
)
from service.evidencePackAuditService import (
    emit_generated,
    emit_generating,
)
from service.evidencePackValidationService import EvidencePack, evidencePackValidationService
from config.otel_config import get_meter

logger = logging.getLogger(__name__)

_meter = get_meter("evidence.generation")
_generation_duration_histogram = _meter.create_histogram(
    "evidence.pack.generation.duration_ms",
    description="Time spent only on the evidence pack generation stage in milliseconds",
    unit="ms",
)
_packs_generated_counter = _meter.create_counter(
    "evidence.packs.generated.total",
    description="Number of evidence packs successfully generated.",
    unit="1",
)

_ESTIMATED_COMPLETION_SECONDS = 120


# ---------------------------------------------------------------------------
# Public error type
# ---------------------------------------------------------------------------

class EvidencePackGenerationError(Exception):
    """Raised when evidence pack generation fails unexpectedly."""


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _is_valid_uuid(value: str) -> bool:
    """Return True if *value* is a valid UUID string."""
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError):
        return False

# Column order matching the audit_events table definition.
# Waiver enrichment columns are appended at the end as headers
_AUDIT_EVENT_COLUMNS: list[str] = [
    "event_id", "event_type", "event_version", "tenant_id", "timestamp",
    "actor_id", "actor_roles", "resource_type", "resource_id", "action",
    "payload", "trace_id", "request_id", "service", "region",
    "previous_event_hash", "signature",
    # Waiver enrichment columns added during evidence pack generation:
    "waiver_ids",       # minimal + expanded: flat JSON array of waiver ID strings
    "waiver_metadata",  # expanded only: omitted from minimal event dicts
]


def _flatten_waivers_applied(waivers_applied: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Flatten the waivers_applied list from an OPA decision response.

    Most entries are plain objects with a waiver_id. Agent-scope entries may
    contain a nested 'waivers' list of sub-waiver objects (one per waiver scope).
    When 'waivers' is present, replace the parent entry with its sub-entries so
    that each sub-waiver is treated as an independent waiver entry.
    """
    flat: list[dict[str, Any]] = []
    for entry in waivers_applied:
        sub = entry.get("waivers")
        if sub and isinstance(sub, list):
            flat.extend(sub)
        else:
            flat.append(entry)
    return flat


def _build_waiver_metadata(
    *,
    waiver_id: str,
    requested_by: Any,
    approved_by: Any,
    approved_at: Any,
    waiver_override_timestamp: Any,
    evidence_refs: Any,
) -> dict[str, Any]:
    """Build one waiver metadata object, omitting keys whose values are None."""
    metadata = {
        "waiver_id": waiver_id,
        "waiver_override_timestamp": waiver_override_timestamp,
    }
    if requested_by is not None:
        metadata["requested_by"] = str(requested_by)
    if approved_by is not None:
        metadata["approved_by"] = str(approved_by)
    if approved_at is not None:
        metadata["approved_at"] = _to_json_value(approved_at)
    if evidence_refs is not None:
        metadata["evidence_refs"] = evidence_refs
    return metadata


def _json_or_empty(values: list[Any]) -> str:
    """Serialize a list to JSON, or return an empty string when the list is empty."""
    return "" if not values else json.dumps(values)


async def _enrich_events_with_waiver_data(
    events: list[dict[str, Any]],
    tenant_id: str,
    waiver_detail_level: str,
    db: "DatabaseService",
) -> list[dict[str, Any]]:
    """
    Enrich each event dict with waiver metadata columns before CSV serialisation.

    Reads waivers_applied from event["payload"]["response_payload"]["waivers_applied"].
    Adds two new keys to each event dict (always present, value depends on mode):
      waiver_ids       — flat JSON array of waiver ID strings (minimal + expanded)
            waiver_metadata  — JSON array of self-describing waiver objects (expanded only)

        In 'minimal' mode: waiver_ids is a JSON array string; waiver_metadata is omitted.
    In 'expanded' mode: both keys are populated; waiver_metadata objects each carry
      their own waiver_id so a reviewer can map metadata to identifier without any
      cross-column index alignment.

    Does not mutate the original event dicts — returns new enriched dicts.
    """

    # Collect all unique waiver_id strings across all events in this batch.
    all_waiver_ids: set[str] = set()
    per_event_flat: list[list[dict[str, Any]]] = []
    for ev in events:
        raw = ev.get("payload") or {}
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                raw = {}
        if not isinstance(raw, dict):
            raw = {}
        resp = raw.get("response_payload") or {}
        if not isinstance(resp, dict):
            resp = {}
        flat = _flatten_waivers_applied(resp.get("waivers_applied") or [])
        per_event_flat.append(flat)
        for entry in flat:
            wid = entry.get("waiver_id")
            if wid and _is_valid_uuid(str(wid)):
                all_waiver_ids.add(str(wid))

    # Minimal mode: only waiver_ids column.
    if waiver_detail_level == "minimal":
        enriched: list[dict[str, Any]] = []
        for ev, flat in zip(events, per_event_flat):
            ids_list = [str(e["waiver_id"]) for e in flat if e.get("waiver_id")]
            enriched.append({**ev, "waiver_ids": _json_or_empty(ids_list)})
        return enriched

    # Expanded mode: batch-query waivers table and build self-describing objects.
    waiver_lookup: dict[str, dict[str, Any]] = {}
    if all_waiver_ids:
        try:
            rows = await db.find(
                table="waivers",
                filters=[
                    {"field": "waiver_id", "operator": "in", "value": sorted(all_waiver_ids)},
                    {"field": "tenant_id", "value": tenant_id},
                ],
            )
            for row in rows:
                waiver_lookup[str(row["waiver_id"])] = row
        except Exception:
            logger.warning(
                "Waiver DB lookup failed during evidence pack generation for tenant=%s; "
                "waiver_metadata will fall back to OPA log data.",
                tenant_id,
                exc_info=True,
            )

    enriched_expanded: list[dict[str, Any]] = []
    for ev, flat in zip(events, per_event_flat):
        ids_list: list[str] = []
        metadata_list: list[dict[str, Any]] = []
        waiver_override_timestamp = _to_json_value(ev.get("timestamp"))

        for entry in flat:
            wid = str(entry.get("waiver_id", ""))
            if not wid:
                continue
            ids_list.append(wid)
            db_row = waiver_lookup.get(wid)
            source_row = db_row or {
                "requested_by": None,
                "approved_by": entry.get("approved_by"),
                "approved_at": None,
                "evidence_refs": [],
            }
            metadata_list.append(
                _build_waiver_metadata(
                    waiver_id=wid,
                    requested_by=source_row.get("requested_by"),
                    approved_by=source_row.get("approved_by"),
                    approved_at=source_row.get("approved_at"),
                    waiver_override_timestamp=waiver_override_timestamp,
                    evidence_refs=source_row.get("evidence_refs"),
                )
            )

        enriched_expanded.append({
            **ev,
            "waiver_ids": _json_or_empty(ids_list),
            "waiver_metadata": _json_or_empty(metadata_list),
        })

    return enriched_expanded


def _normalize_csv_filename(filename: str) -> str:
    """
    Normalise the required-evidence filename to a .csv basename.
    Appends .csv if no extension is present; replaces .json with .csv.
    Example: 'policy_decisions.json' -> 'policy_decisions.csv'
    """
    base = filename.strip().lower()
    # Remove any directory prefix — keep only the last path segment.
    base = base.replace("\\", "/").split("/")[-1]
    if base.endswith(".json"):
        base = base[:-5]
    return base if base.endswith(".csv") else f"{base}.csv"


def _fnmatch_to_sql_like(pattern: str) -> str:
    """
    Translate an fnmatch-style glob pattern to a SQL LIKE pattern.

    Escapes SQL LIKE metacharacters (% and _) that appear as literals in
    the source pattern before substituting fnmatch wildcards (* → %, ? → _).
    """
    result = pattern.replace("%", "\\%").replace("_", "\\_")
    result = result.replace("*", "%").replace("?", "_")
    return result


def _build_audit_event_filters(
    pattern: str,
    raw_filter: dict[str, Any] | None,
    time_start: datetime,
    time_end: datetime,
) -> list[dict[str, Any]]:
    """
    Build the DB filter list for the audit_events query.

    Layers:
      1. event_type filter (equality for exact patterns, LIKE for wildcards).
         fnmatch-style wildcards (* and ?) in the pattern are translated to
         SQL LIKE metacharacters (% and _) so patterns like 'auth.*' or
         'deploy*' are pushed down to the DB rather than matching zero rows.
      2. Time-window range on timestamp (gte / lte).
      3. Attribute filters from required_evidence.filter mapped to payload.{key}.
         'reason_code' is a reserved keyword → payload.response_payload.reasons[*].code.
    """
    is_wildcard = "*" in pattern or "?" in pattern
    if is_wildcard:
        event_type_filter: dict[str, Any] = {
            "field": "event_type",
            "operator": "like",
            "value": _fnmatch_to_sql_like(pattern),
        }
    else:
        event_type_filter = {"field": "event_type", "value": pattern}

    filters: list[dict[str, Any]] = [
        event_type_filter,
        {"field": "timestamp", "operator": "gte", "value": time_start},
        {"field": "timestamp", "operator": "lte", "value": time_end},
    ]
    if raw_filter:
        for key, value in raw_filter.items():
            if key == "reason_code":
                if isinstance(value, list):
                    # Filter out empty/blank values (but keep numeric 0) then strip whitespace.
                    codes = [s for v in value if (v or v == 0) for s in [str(v).strip()] if s]
                    if not codes:
                        continue
                    filters.append({
                        "field": "payload.response_payload.reasons",
                        "json_array_key": "code",
                        "operator": "in",
                        "value": codes,
                    })
                else:
                    # Skip reason_code filter entirely when the value is empty or whitespace-only.
                    if not value and value != 0:
                        continue
                    str_value = str(value).strip()
                    if not str_value:
                        continue
                    filters.append({
                        "field": "payload.response_payload.reasons",
                        "json_array_key": "code",
                        "value": str_value,
                    })
            else:
                # General payload attribute filter (JSONB dot-path).
                filters.append({"field": f"payload.{key}", "value": str(value)})
    return filters

def _events_to_csv(
    events: list[dict[str, Any]],
    include_raw_events: bool = True,
    waiver_detail_level: str = "minimal",
) -> bytes:
    """
    Serialise audit_events columns to CSV bytes via csv_converter.
    When include_raw_events is False the 'payload' column is omitted.
    Values are normalised before csv_converter sees them:
      - UUID  → plain UUID string
      - datetime → ISO-8601 string
      - dict / list → proper JSON string (null preserved, not empty string)
    Returns UTF-8 encoded CSV content including a header row.
    """
    columns = list(_AUDIT_EVENT_COLUMNS)
    if not include_raw_events:
        columns = [col for col in columns if col != "payload"]
    if waiver_detail_level == "minimal":
        columns = [col for col in columns if col != "waiver_metadata"]

    # When the DB returns no events, pass a single null row so that json_to_csv
    # can still write the header row without raising ValueError on empty input.
    if not events:
         events = [{col: None for col in columns}]

    csv_content = json_to_csv(events, column_order=columns)
    return csv_content.encode("utf-8")


def _build_missing_policy_pack_item(
    control_id: str,
    opa_path: str,
    validation_notes: str,
    expected_filename: str | None = None,
) -> dict[str, Any]:
    """Build a policy evidence item representing a missing/unavailable artifact.

    If an expected filename is provided (from the control's required_evidence
    entry) it will be set on the returned item so validators can match the
    missing item to the required definition.
    """
    return {
        "control_id": control_id,
        "evidence_type": "policy",
        "audit_event_count": 0,
        "audit_event_query": None,
        "sample_events": [],
        "artifact_ref": None,
        "artifact_type": "json",
        "evidence_filename": expected_filename,
        "item_status": "missing",
        "validation_notes": (
            f"Policy evidence could not be collected for path '{opa_path}': "
            f"{validation_notes}"
        ),
    }


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

async def _create_evidence_pack_row(
    db: DatabaseService,
    pack_id: str,
    tenant_id: str,
    control_set: str,
    time_start: datetime,
    time_end: datetime,
    generated_by: str,
) -> None:
    """Insert the initial evidence_packs record (status='generating')."""
    now = datetime.now(timezone.utc)
    generated_by_uuid = uuid.UUID(generated_by) if _is_valid_uuid(generated_by) else None
    await db.insert(
        table="evidence_packs",
        row={
            "pack_id": uuid.UUID(pack_id),
            "tenant_id": tenant_id,
            "time_window_start": time_start,
            "time_window_end": time_end,
            "control_set": control_set,
            "status": "generating",
            "artifact_refs": {},
            "validation_status": None,
            "validation_details": None,
            "validated_at": None,
            "generated_by": generated_by_uuid,
            "generation_trigger": "manual",
            "generation_duration_ms": None,
            "total_controls": 0,
            "controls_with_evidence": 0,
            "controls_missing_evidence": 0,
            "total_audit_events": 0,
            "total_test_results": 0,
            "created_at": now,
            "updated_at": now,
            "version": 1,
        },
    )

# ---------------------------------------------------------------------------
# Background generation task
# ---------------------------------------------------------------------------

async def _run_generation(
    pack_id: str,
    tenant_id: str,
    x_trace_id: str,
    x_request_id: str,
    x_trace_id: str,
    x_request_id: str,
    control_set: str,
    time_start: datetime,
    time_end: datetime,
    generated_by: str,
    db: DatabaseService,
    storage: S3StorageAdapter,
    generation_start: float,
    policy_manager: PolicyManagerService | None = None,
    max_events_per_control: int | None = None,
    include_raw_events: bool = True,
    waiver_detail_level: str = "minimal",
    actor_context: dict | None = None,
    trace_id: str | None = None,
    request_id: str | None = None,
) -> None:
    """
    Fire-and-forget background task coordinating evidence collection and validation.
    Marks the pack 'failed' if any unhandled exception occurs.
    """
    try:
        await _generate_pack_content(
            pack_id=pack_id,
            control_set=control_set,
            tenant_id=tenant_id,
            x_trace_id=x_trace_id,
            x_request_id=x_request_id,
            tenant_id=tenant_id,
            x_trace_id=x_trace_id,
            x_request_id=x_request_id,
            time_start=time_start,
            time_end=time_end,
            db=db,
            storage=storage,
            generation_start=generation_start,
            policy_manager=policy_manager,
            max_events_per_control=max_events_per_control,
            include_raw_events=include_raw_events,
            waiver_detail_level=waiver_detail_level,
            actor_context=actor_context,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as exc:
        _total_duration_ms = round((time.monotonic() - generation_start) * 1000, 2)
        _generation_duration_histogram.record(
            _total_duration_ms,
            {"tenant_id": tenant_id, "control_set": control_set, "status": "error"},
        )
        _total_duration_ms = round((time.monotonic() - generation_start) * 1000, 2)
        _generation_duration_histogram.record(
            _total_duration_ms,
            {"tenant_id": tenant_id, "control_set": control_set, "status": "error"},
        )
        logger.exception(
            "Evidence pack generation failed: pack_id=%s error=%s", pack_id, exc
        )
        try:
            await db.update(
                table="evidence_packs",
                primary_key={"pack_id": uuid.UUID(pack_id)},
                updates={"status": "failed", "updated_at": datetime.now(timezone.utc)},
            )
        except Exception as update_exc:
            logger.error(
                "Failed to mark pack as failed: pack_id=%s error=%s", pack_id, update_exc
            )


async def _generate_pack_content(
    pack_id: str,
    control_set: str,
    tenant_id: str,
    time_start: datetime,
    time_end: datetime,
    db: DatabaseService,
    storage: S3StorageAdapter,
    generation_start: float,
    x_trace_id: str = "",
    x_request_id: str = "",
    x_trace_id: str = "",
    x_request_id: str = "",
    policy_manager: PolicyManagerService | None = None,
    max_events_per_control: int | None = None,
    include_raw_events: bool = True,
    waiver_detail_level: str = "minimal",
    actor_context: dict | None = None,
    trace_id: str | None = None,
    request_id: str | None = None,
) -> None:
    """
    Core generation logic:
      1. Load controls for control_set.
      2. Per control + per audit_event required_evidence: query, CSV-ify, upload.
      3. Create evidence_pack_items rows.
      4. Update pack to status='generated'.
      5. Run validation pipeline.
    """
    logger.info(
        "Starting pack content generation: pack_id=%s control_set=%s",
        pack_id, control_set,
    )

    # 1. Load controls -------------------------------------------------------
    cs_rows = await db.find(
        table="controls_to_control_set",
        filters=[{"field": "control_set", "value": control_set}],
    )
    control_ids = [r["control_id"] for r in cs_rows if "control_id" in r]
    if not control_ids:
        raise EvidencePackGenerationError(
            f"No controls found for control_set='{control_set}'."
        )

    controls = await db.find(
        table="controls",
        filters=[{"field": "control_id", "operator": "in", "value": control_ids}],
    )

    now = datetime.now(timezone.utc)
    total_audit_events = 0
    pack_items: list[dict[str, Any]] = []
    last_s3_url: str | None = None
    _opa_bundle_revision: str | None = None

    # Fetch and persist policy bundle revision at pack level (once per pack).
    if policy_manager is not None:
        try:
            _opa_bundle_revision = await asyncio.to_thread(
                policy_manager.get_policy_bundle_revision, tenant_id, None
            )
            if isinstance(_opa_bundle_revision, str) and _opa_bundle_revision.strip():
                _version_bytes = json.dumps({"version": _opa_bundle_revision.strip()}).encode("utf-8")
                await asyncio.to_thread(
                    storage.zipUploadStreaming, pack_id, "policy_version.json", _version_bytes
                )
                logger.info(
                    "Policy bundle version captured: pack_id=%s revision=%s",
                    pack_id, _opa_bundle_revision,
                )
            else:
                logger.warning(
                    "Empty or blank policy bundle revision for tenant=%s; not uploading policy_version.json for pack_id=%s",
                    tenant_id, pack_id,
                )
        except Exception as exc:
            logger.warning(
                "Failed to capture policy bundle version: pack_id=%s error=%s", pack_id, exc
            )

    # 2. Loop through controls -----------------------------------------------
    for control in controls:
        control_id = str(control.get("control_id", ""))
        required_evidences = control.get("required_evidence") or []

        for evidence_def in required_evidences:
            if evidence_def.get("type") != "audit_event":
                continue

            pattern = evidence_def.get("pattern", "")
            filename = evidence_def.get("filename", "evidence")
            raw_filter = (
                evidence_def.get("filter")
                if isinstance(evidence_def.get("filter"), dict)
                else None
            )

            # Query audit_events ---------------------------------------------
            filters = _build_audit_event_filters(
                pattern, raw_filter, time_start, time_end
            )
            events = await db.find(
                table="audit_events",
                filters=filters,
                order_by="timestamp",
                order_dir="ASC",
                limit=max_events_per_control,
            )

            # Enrich events with waiver metadata columns before CSV serialisation.
            events = await _enrich_events_with_waiver_data(
                events=events,
                tenant_id=tenant_id,
                waiver_detail_level=waiver_detail_level,
                db=db,
            )

            # Serialise all audit_events columns to CSV and upload ----------
            csv_bytes = _events_to_csv(
                events,
                include_raw_events=include_raw_events,
                waiver_detail_level=waiver_detail_level,
            )
            csv_filename = _normalize_csv_filename(filename)
            zip_path = f"control-{control_id}/{csv_filename}"

            loop = asyncio.get_running_loop()
            last_s3_url = await loop.run_in_executor(
                None, storage.zipUploadStreaming, pack_id, zip_path, csv_bytes
            )

            total_audit_events += len(events)

            # One pack_items entry per evidence definition: each definition
            # produces its own CSV file, so each deserves its own item row.
            pack_items.append({
                "control_id": control_id,
                "evidence_type": "audit_events",
                "audit_event_count": len(events),
                "audit_event_query": {"pattern": pattern, "filter": raw_filter or {}},
                "sample_events": [
                    {
                        "timestamp": (
                            ev["timestamp"].isoformat()
                            if isinstance(ev.get("timestamp"), datetime)
                            else str(ev.get("timestamp", ""))
                        ),
                        "event_type": ev.get("event_type", ""),
                    }
                    for ev in events[:20]
                ],
                "artifact_ref": last_s3_url,
                "artifact_type": "csv",
                "evidence_filename": filename,
                "item_status": "collected",
                "validation_notes": None,
            })

        
        # Policy evidence branch: retrieve raw OPA policy and upload as JSON
        for evidence_def in required_evidences:
            if evidence_def.get("type") != "policy":
                continue

            opa_path = evidence_def.get("path", "")
            filename = evidence_def.get("filename", "policy.json")
            loop = asyncio.get_running_loop()

            if policy_manager is None:
                pack_items.append(
                    _build_missing_policy_pack_item(
                        control_id,
                        opa_path,
                        "policy manager is not configured.",
                        filename,
                    )
                )
                continue

            try:
                policy_json = await loop.run_in_executor(
                    None, policy_manager.get_policy, tenant_id, opa_path
                )
            except PolicyManagerServiceError as exc:
                pack_items.append(
                    _build_missing_policy_pack_item(control_id, opa_path, str(exc), filename)
                )
                continue
            except Exception as exc:
                logger.exception(
                    "Unexpected error retrieving policy evidence for control %s and path %s",
                    control_id,
                    opa_path,
                )
                pack_items.append(
                    _build_missing_policy_pack_item(
                        control_id,
                        opa_path,
                        f"unexpected error: {exc}",
                        filename,
                    )
                )
                continue

            json_bytes = json.dumps(policy_json).encode("utf-8")
            zip_path = f"control-{control_id}/{filename}"
            last_s3_url = await loop.run_in_executor(
                None, storage.zipUploadStreaming, pack_id, zip_path, json_bytes
            )

            pack_items.append({
                "control_id": control_id,
                "evidence_type": "policy",
                "audit_event_count": 0,
                "audit_event_query": None,
                "sample_events": [],
                "artifact_ref": last_s3_url,
                "artifact_type": "json",
                "evidence_filename": filename,
                "item_status": "collected",
                "validation_notes": None,
            })

    # 3. Insert evidence_pack_items ------------------------------------------
    for item in pack_items:
        await db.insert(
            table="evidence_pack_items",
            row={
                "item_id": uuid.uuid4(),
                "pack_id": uuid.UUID(pack_id),
                "control_id": item["control_id"],
                "evidence_type": item["evidence_type"],
                "audit_event_count": item["audit_event_count"],
                "audit_event_query": item["audit_event_query"],
                "sample_events": item["sample_events"],
                "artifact_ref": item["artifact_ref"],
                "artifact_type": item["artifact_type"],
                "evidence_filename": item.get("evidence_filename"),
                "item_status": item["item_status"],
                "validation_notes": item["validation_notes"],
                "created_at": now,
            },
        )

    # 4. Compute duration and build artifact_refs ----------------------------
    s3_zip_url = (
        last_s3_url
        or f"s3://{storage.bucket_name}/evidence-pack-{pack_id}.zip"
        if hasattr(storage, "bucket_name")
        else None
    )
    artifact_refs = (
        {
            "artifact_uri": s3_zip_url,
            "created_at": now.isoformat(),
            **({"policy_bundle_version": _opa_bundle_revision} if _opa_bundle_revision else {}),
        }
        if s3_zip_url
        else {}
    )

    # A control is missing evidence if ANY of its items has a missing artifact_ref.
    control_items: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in pack_items:
        control_items[item["control_id"]].append(item)

    controls_with_evidence = 0
    controls_missing_evidence = 0
    for items in control_items.values():
        if any(not i.get("artifact_ref") for i in items):
            controls_missing_evidence += 1
        else:
            controls_with_evidence += 1
    
    generation_duration_ms = int((time.monotonic() - generation_start) * 1000)

    await db.update(
        table="evidence_packs",
        primary_key={"pack_id": uuid.UUID(pack_id)},
        updates={
            "status": "generated",
            "artifact_refs": artifact_refs,
            "generation_duration_ms": generation_duration_ms,
            "total_controls": len(controls),
            "controls_with_evidence": controls_with_evidence,
            "controls_missing_evidence": controls_missing_evidence,
            "total_audit_events": total_audit_events,
            "updated_at": datetime.now(timezone.utc),
        },
    )

    _generation_duration_histogram.record(
        generation_duration_ms,
        {"tenant_id": tenant_id, "control_set": control_set, "status": "success"},
    )
    _packs_generated_counter.add(1, {"tenant_id": tenant_id, "control_set": control_set})


    _generation_duration_histogram.record(
        generation_duration_ms,
        {"tenant_id": tenant_id, "control_set": control_set, "status": "success"},
    )
    _packs_generated_counter.add(1, {"tenant_id": tenant_id, "control_set": control_set})

    logger.info(
        "Pack generation complete: pack_id=%s duration_ms=%d events=%d",
        pack_id, generation_duration_ms, total_audit_events,
    )

    # Emit "generated" audit event — fire-and-forget; failures are swallowed
    try:
        emit_generated(
            pack_id=pack_id,
            token_payload=actor_context,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as audit_exc:
        logger.warning(
            "Failed to emit 'generated' audit event for pack %s: %s",
            pack_id, audit_exc,
        )
    )

    # Emit "generated" audit event — fire-and-forget; failures are swallowed
    try:
        emit_generated(
            pack_id=pack_id,
            token_payload=actor_context,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as audit_exc:
        logger.warning(
            "Failed to emit 'generated' audit event for pack %s: %s",
            pack_id, audit_exc,
        )

    # 5. Validate ------------------------------------------------------------
    pack_rows = await db.find(
        table="evidence_packs",
        filters=[{"field": "pack_id", "value": uuid.UUID(pack_id)}],
    )
    if not pack_rows:
        logger.error("Pack not found after generation: pack_id=%s", pack_id)
        return

    pack = pack_rows[0]
    await db.update(
        table="evidence_packs",
        primary_key={"pack_id": uuid.UUID(pack_id)},
        updates={"status": "validating", "updated_at": datetime.now(timezone.utc)},
    )

    generated_by_val = pack.get("generated_by")
    try:
        generated_by_uuid = (
            uuid.UUID(str(generated_by_val))
            if generated_by_val
            else uuid.UUID(int=0)
        )
    except (ValueError, AttributeError):
        generated_by_uuid = uuid.UUID(int=0)

    evidence_pack = EvidencePack(
        pack_id=uuid.UUID(pack_id),
        control_set=pack["control_set"],
        tenant_id=pack["tenant_id"],
        time_window_start=pack["time_window_start"],
        time_window_end=pack["time_window_end"],
        generated_by=generated_by_uuid,
        created_at=pack.get("created_at"),
    )

    try:
        validation_result = await evidencePackValidationService(
            pack=evidence_pack,
            storage=storage,
            db=db,
            x_trace_id=x_trace_id,
            x_request_id=x_request_id,
        )
    except Exception as exc:
        logger.error("Validation failed for pack_id=%s: %s", pack_id, exc)
        await db.update(
            table="evidence_packs",
            primary_key={"pack_id": uuid.UUID(pack_id)},
            updates={"status": "failed", "updated_at": datetime.now(timezone.utc)},
        )
        validation_result = None

    _total_duration_ms = round((time.monotonic() - generation_start) * 1000, 2)
    _validation_status = validation_result.get("validation_status", "") if validation_result else ""
    _gap_count = (validation_result.get("validation_details") or {}).get("rules_failed", 0) if validation_result else 0
    logger.info(
        "Evidence pack generation completed: pack_id=%s tenant_id=%s control_set=%s "
        "duration_ms=%s validation_status=%s gap_count=%s",
        pack_id, tenant_id, control_set, _total_duration_ms, _validation_status, _gap_count,
        extra={
            "pack_id": pack_id,
            "tenant_id": tenant_id,
            "validation_status": _validation_status,
            "gap_count": _gap_count,
            "x-trace-id": x_trace_id,
            "x-request-id": x_request_id,
        },
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def evidencePackGenerationService(
    *,
    pack_id: str,
    tenant_id: str,
    x_trace_id: str = "",
    x_request_id: str = "",
    x_trace_id: str = "",
    x_request_id: str = "",
    control_set: str,
    time_start: datetime,
    time_end: datetime,
    generated_by: str,
    requested_at: datetime,
    db: DatabaseService,
    storage: S3StorageAdapter,
    policy_manager: PolicyManagerService | None = None,
    max_events_per_control: int | None = None,
    include_raw_events: bool = True,
    waiver_detail_level: str = "minimal",
    actor_context: dict | None = None,
    trace_id: str | None = None,
    request_id: str | None = None,
    audit_parameters: dict | None = None,
) -> dict[str, Any]:
    """
    Persist a new evidence pack (status='generating') and kick off background
    collection, S3 upload, and validation via asyncio.create_task.
    Returns an in_progress response immediately.

    Audit:
        Emits ``evidence.pack.generating`` (with the caller-supplied
        parameters) before returning, and schedules the background task which
        will emit ``evidence.pack.generated`` on success.

    Audit:
        Emits ``evidence.pack.generating`` (with the caller-supplied
        parameters) before returning, and schedules the background task which
        will emit ``evidence.pack.generated`` on success.
    """
    if not hasattr(storage, "zipUploadStreaming") or not hasattr(storage, "listFilesInZip"):
        raise TypeError(
            "storage must provide zipUploadStreaming() and listFilesInZip()."
        )

    generation_start = time.monotonic()

    # Persist initial pack row -------------------------------------------
    await _create_evidence_pack_row(
        db=db,
        pack_id=pack_id,
        tenant_id=tenant_id,
        control_set=control_set,
        time_start=time_start,
        time_end=time_end,
        generated_by=generated_by,
    )
    logger.info(
        "Evidence pack created: pack_id=%s tenant_id=%s control_set=%s",
        pack_id, tenant_id, control_set,
    )

    # Emit "generating" audit event -------------------------------------
    try:
        emit_generating(
            pack_id=pack_id,
            parameters=audit_parameters,
            token_payload=actor_context,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as audit_exc:
        logger.warning(
            "Failed to emit 'generating' audit event for pack %s: %s",
            pack_id, audit_exc,
        )
    )

    # Emit "generating" audit event -------------------------------------
    try:
        emit_generating(
            pack_id=pack_id,
            parameters=audit_parameters,
            token_payload=actor_context,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as audit_exc:
        logger.warning(
            "Failed to emit 'generating' audit event for pack %s: %s",
            pack_id, audit_exc,
        )

    # Kick off background generation ------------------------------------
    asyncio.create_task(
        _run_generation(
            pack_id=pack_id,
            tenant_id=tenant_id,
            x_trace_id=x_trace_id,
            x_request_id=x_request_id,
            x_trace_id=x_trace_id,
            x_request_id=x_request_id,
            control_set=control_set,
            time_start=time_start,
            time_end=time_end,
            generated_by=generated_by,
            db=db,
            storage=storage,
            generation_start=generation_start,
            policy_manager=policy_manager,
            max_events_per_control=max_events_per_control,
            include_raw_events=include_raw_events,
            waiver_detail_level=waiver_detail_level,
            actor_context=actor_context,
            trace_id=trace_id,
            request_id=request_id,
        )
    )

    # Return in_progress response immediately ---------------------------
    return {
        "pack_id": pack_id,
        "tenant_id": tenant_id,
        "control_set": control_set,
        "time_window": {
            "start": time_start.isoformat(),
            "end": time_end.isoformat(),
        },
        "status": "in_progress",
        "requested_by": generated_by,
        "requested_at": requested_at.isoformat(),
        "estimated_completion_seconds": _ESTIMATED_COMPLETION_SECONDS,
        "poll_url": f"/v1/evidence-packs/{pack_id}",
    }
