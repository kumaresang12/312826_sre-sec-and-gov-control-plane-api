"""
Evidence pack export service — assembles a full export response for a given pack_id.

Workflow:
  1. Validate pack_id (UUID format) via Pydantic.
  2. Fetch evidence_packs row from PostgreSQL.
  3. Resolve presigned download URL from S3.
  4. Fetch evidence_pack_items rows and enrich with control titles.
  5. Return assembled export object.
"""
import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, field_validator

from app.config import get_config
from data.storage.s3 import S3StorageAdapter
from service.databaseService import DatabaseService, DatabaseServiceError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Pydantic request model
# ---------------------------------------------------------------------------

class EvidencePackExportRequest(BaseModel):
    pack_id: str

    @field_validator("pack_id")
    @classmethod
    def validate_pack_id(cls, v: str) -> str:
        try:
            uuid.UUID(v)
        except ValueError:
            raise ValueError("pack_id must be a valid UUID")
        return v


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_iso(dt: Any) -> str | None:
    """Convert datetime or string to ISO-8601 string; pass through None."""
    if dt is None:
        return None
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    return str(dt)


def _pack_not_found_error(pack_id: str, trace_id: str = "abc-123-def") -> dict:
    return {
        "error": {
            "code": "PACK_NOT_FOUND",
            "message": f"Evidence pack with ID {pack_id} not found",
            "details": [],
            "trace_id": trace_id,
        }
    }

def _build_evidence_item(item: dict, control_map: dict[str, str]) -> dict:
    """Map a single evidence_pack_items row to the export response shape."""
    control_id = item.get("control_id", "")
    evidence_type = item.get("evidence_type", "")
    sample_events: list = item.get("sample_events") or []



    # Populate only when evidence_type is 'audit_events'.
    # audit_event_query (JSONB) is stored as-is and used as the filter field.
    audit_events_summary = {}
    audit_events_query = item.get("audit_event_query") or {}

    if evidence_type == "audit_events":
        audit_events_summary = {
            "pattern": audit_events_query.get("pattern"),
            "filter": audit_events_query.get("filter") or {},
            "total_count": item.get("audit_event_count", 0),
        }

    artifact_ref = item.get("artifact_ref")

    return {
        "item_id": str(item.get("item_id", "")),
        "control_id": control_id,
        "control_title": control_map.get(control_id, ""),
        "status": item.get("item_status", ""),
        "audit_events_summary": audit_events_summary,
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class EvidencePackExportService:
    """Assembles the full export payload for a single evidence pack."""

    def __init__(self, db: DatabaseService) -> None:
        self._db = db

    async def export(
        self,
        pack_id: str,
        token_payload: dict,
        trace_id: str = "",
        request_id: str = "",
    ) -> dict:
        """
        Build and return the evidence pack export object for *pack_id*.

        Returns either:
          - The assembled export dict on success.
          - An error dict {"error": {...}} on PACK_NOT_FOUND.

        Raises:
          EvidencePackExportError on unexpected failures (caller should catch).
        """
        requested_at = datetime.now(timezone.utc)

        # 1. Fetch pack row from DB — cast to uuid.UUID for correct type binding
        #    against the UUID column; a plain str causes a type mismatch.
        try:
            packs = await self._db.find(
                table="evidence_packs",
                filters=[{"field": "pack_id", "value": uuid.UUID(pack_id)}],
            )
            print('Fetched packs:', packs)
        except (DatabaseServiceError, ValueError) as exc:
            logger.error("DB error fetching pack %s: %s", pack_id, exc)
            raise EvidencePackExportError(str(exc)) from exc

        if not packs:
            logger.info("Pack not found in DB: %s", pack_id)
            return _pack_not_found_error(pack_id, trace_id)

        pack = packs[0]

        # 2. Resolve presigned URL from S3 -----------------------------------
        s3_cfg = get_config().get("aws", {}).get("s3", {})
        storage = S3StorageAdapter(s3_cfg)

        artifact_refs = pack.get("artifact_refs")
        print('Artifact refs:', artifact_refs)
        s3_url = artifact_refs.get("uri") if isinstance(artifact_refs, dict) else None

        if not s3_url:
            logger.info("No artifact_uri in artifact_refs for pack %s", pack_id)
            return _pack_not_found_error(pack_id, trace_id)

        try:
            presigned_url = storage.get_presigned_url(s3_url)
        except FileNotFoundError:
            logger.info("Pack not found in S3: %s", pack_id)
            return _pack_not_found_error(pack_id, trace_id)

        # 3. Fetch evidence pack items — cast to uuid.UUID for the same reason.
        try:
            items = await self._db.find(
                table="evidence_pack_items",
                filters=[{"field": "pack_id", "value": uuid.UUID(pack_id)}],
            )
            print('Fetched items:', items)
        except (DatabaseServiceError, ValueError) as exc:
            logger.error("DB error fetching items for pack %s: %s", pack_id, exc)
            raise EvidencePackExportError(str(exc)) from exc

        # 4. Build control_id -> title map (one DB query per unique control) ------
        control_map: dict[str, str] = {}
        seen_control_ids = {item.get("control_id") for item in items if item.get("control_id")}
        for cid in seen_control_ids:
            try:
                controls = await self._db.find(
                    table="controls",
                    filters=[{"field": "control_id", "value": cid}],
                )
                control_map[cid] = controls[0].get("title", "") if controls else ""
            except (DatabaseServiceError, ValueError) as exc:
                logger.warning("Could not fetch title for control %s: %s", cid, exc)
                control_map[cid] = ""

        # 5. Count WARNING-severity findings from validation_details --------------
        validation_details = pack.get("validation_details") or {}
        findings: list = (
            validation_details.get("findings", [])
            if isinstance(validation_details, dict)
            else []
        )
        controls_warning = sum(1 for f in findings if f.get("severity") == "WARNING")

        completed_at = datetime.now(timezone.utc)

        asyncio.create_task(
            call_audit_event(
                pack_id=pack_id,
                tenant_id=pack.get("tenant_id"),
                token_payload=token_payload,
                trace_id=trace_id,
                request_id=request_id,
            )
        )

        # 6. Assemble response ----------------------------------------------------
        return {
            "pack_id": str(pack["pack_id"]),
            "tenant_id": pack.get("tenant_id"),
            "control_set": pack.get("control_set"),
            "time_window": {
                "start": _to_iso(pack.get("time_window_start")),
                "end": _to_iso(pack.get("time_window_end")),
            },
            "status": pack.get("status"),
            "requested_by": "",
            "requested_at": _to_iso(requested_at),
            "completed_at": _to_iso(completed_at),
            "summary": {
                "total_controls": pack.get("total_controls", 0),
                "controls_complete": pack.get("controls_with_evidence", 0),
                "controls_warning": controls_warning,
                "controls_incomplete": pack.get("controls_missing_evidence", 0),
            },
            "validation_status": pack.get("validation_status"),
            "validation_details": validation_details,
            "evidence_items": [_build_evidence_item(item, control_map) for item in items],
            "artifact_ref": artifact_refs,
            "export_uri": presigned_url,
            "created_at": _to_iso(datetime.now(timezone.utc)),
        }

class EvidencePackExportError(Exception):
    """Raised when an unexpected error occurs during evidence pack export."""


# ---------------------------------------------------------------------------
# Audit helper
# ---------------------------------------------------------------------------

def _build_export_audit_event(
    pack_id: str,
    tenant_id: str | None,
    token_payload: dict,
    trace_id: str,
    request_id: str,
) -> dict:
    """
    Build an audit event envelope for an evidence pack export.

    The shape matches the ``audit_events`` table schema consumed by
    audit-consumer-to-audit-events/service/auditEventService.py so that
    once _publish_audit_event is ported from the POC, this dict can be
    passed directly to it.
    """
    import json as _json

    return {
        # ── Envelope ────────────────────────────────────────────────
        "event_id": str(uuid.uuid4()),
        "event_type": "evidence.pack.exported",
        "event_version": "1.0",
        "tenant_id": tenant_id or token_payload.get("tenant_id", "unknown"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        # ── Actor ───────────────────────────────────────────────────
        "actor_id": token_payload.get("preferred_username") or token_payload.get("sub", "unknown"),
        "actor_roles": token_payload.get("roles", []),
        # ── Resource ────────────────────────────────────────────────
        "resource_type": "evidence_pack",
        "resource_id": pack_id,
        "action": "export",
        # ── Payload (evidence-export-specific context) ──────────────
        "payload": {
            "pack_id": pack_id,
            "description": "Evidence pack exported",
        },
        # ── Tracing ─────────────────────────────────────────────────
        "trace_id": trace_id,
        "request_id": request_id,
        # ── Provenance ──────────────────────────────────────────────
        "service": "decision-service",
        "region": token_payload.get("region", "unknown"),
        # ── Integrity (MVP — null) ───────────────────────────────────
        "previous_event_hash": None,
        "signature": None,
    }


async def call_audit_event(
    pack_id: str,
    tenant_id: str | None,
    token_payload: dict,
    trace_id: str,
    request_id: str,
) -> None:
    """
    Fire-and-forget audit for an evidence pack export.

    Builds the audit event envelope and publishes it to Kafka so that
    audit-consumer-to-audit-events picks it up and persists it to the
    audit_events table.

    TODO: replace the log-only stub below with:
        from service.authorizationService import _publish_audit_event
        _publish_audit_event(audit_event)
    once _publish_audit_event and KafkaProducerAdapter are ported from
    312826_architecture-security-poc into this service.
    """
    try:
        audit_event = _build_export_audit_event(
            pack_id=pack_id,
            tenant_id=tenant_id,
            token_payload=token_payload,
            trace_id=trace_id,
            request_id=request_id,
        )

        # ── Port-ready hook ─────────────────────────────────────────
        # Once _publish_audit_event is available, replace these two
        # lines with:
        #   from service.authorizationService import _publish_audit_event
        #   _publish_audit_event(audit_event)
        #logger.info(
        #    "Audit event ready for pack %s (Kafka publish pending port): event_id=%s event_type=%s",
        #    pack_id,
        #    audit_event["event_id"],
        #    audit_event["event_type"],
        #)

        # ── Kafka publish ───────────────────────────────────────────
        from service.authorizationService import _publish_audit_event
        _publish_audit_event(audit_event)

    except Exception as exc:
        logger.warning("Audit event build failed for pack %s: %s", pack_id, exc)
