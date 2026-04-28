"""
Evidence pack export service — assembles a full export response for a given pack_id.

Workflow:
  1. Validate pack_id (UUID format) via Pydantic.
  2. Fetch evidence_packs row from PostgreSQL.
  3. Resolve presigned download URL from S3.
  4. Fetch evidence_pack_items rows and enrich with control titles.
  5. Return assembled export object.
  6. Emit ``evidence.pack.exported`` audit event to Kafka.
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
from service.evidencePackAuditService import emit_exported
from service.evidencePackRetrievalService import EvidencePackNotFoundError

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

def _build_evidence_item(item: dict) -> dict:
    """Map a single evidence_pack_items row to the export response shape."""
    control_id = item.get("control_id", "")
    evidence_type = item.get("evidence_type", "")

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

    return {
        "item_id": str(item.get("item_id", "")),
        "control_id": control_id,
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
        except (DatabaseServiceError, ValueError) as exc:
            logger.error("DB error fetching pack %s: %s", pack_id, exc)
            raise EvidencePackExportError(str(exc)) from exc

        if not packs:
            logger.info("Pack not found in DB: %s", pack_id)
            raise EvidencePackNotFoundError(pack_id)

        pack = packs[0]

        # 2. Resolve presigned URL from S3 -----------------------------------
        s3_cfg = get_config().get("aws", {}).get("s3", {})
        storage = S3StorageAdapter(s3_cfg)

        artifact_refs = pack.get("artifact_refs")
        s3_url = artifact_refs.get("artifact_uri") if isinstance(artifact_refs, dict) else None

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
        except (DatabaseServiceError, ValueError) as exc:
            logger.error("DB error fetching items for pack %s: %s", pack_id, exc)
            raise EvidencePackExportError(str(exc)) from exc

        # 4. Count WARNING-severity findings from validation_details ---------
        validation_details = pack.get("validation_details") or {}
        findings: list = (
            validation_details.get("findings", [])
            if isinstance(validation_details, dict)
            else []
        )
        controls_warning = sum(1 for f in findings if f.get("severity") == "WARNING")

        completed_at = datetime.now(timezone.utc)
        
        try:
        # 5. Assemble response -------------------------------------------------------
            resObj = {
                "pack_id": str(pack["pack_id"]),
                "tenant_id": pack.get("tenant_id"),
                "control_set": pack.get("control_set"),
                "time_window": {
                    "start": _to_iso(pack.get("time_window_start")),
                    "end": _to_iso(pack.get("time_window_end")),
                },
                "status": pack.get("status"),
                "requested_by": token_payload.get("preferred_username"),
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
                "evidence_items": [_build_evidence_item(item) for item in items],
                "artifact_ref": artifact_refs,
                "export_uri": presigned_url,
            }
        
        except Exception as exc:
            logger.error("Failed building export response for %s: %s", pack_id, exc)
            raise EvidencePackExportError(str(exc)) from exc

        # 6. Log Audit Event  -------------------------------------------------------
        try:
            emit_exported(
                pack_id=pack_id,
                token_payload=token_payload,
                tenant_id=pack.get("tenant_id"),
                trace_id=trace_id,
                request_id=request_id,
            )
        except Exception as audit_exc:
            logger.warning("Failed to emit exported audit event for %s: %s", pack_id, audit_exc)

        return resObj

class EvidencePackExportError(Exception):
    """Raised when an unexpected error occurs during evidence pack export."""


# ---------------------------------------------------------------------------
# Audit helpers (kept as thin back-compat shims)
# ---------------------------------------------------------------------------
# The canonical implementation now lives in
# ``service.evidencePackAuditService``.  These shims preserve the previous
# public API so existing callers and tests keep working.

def _build_export_audit_event(
    pack_id: str,
    tenant_id: str | None,
    token_payload: dict,
    trace_id: str,
    request_id: str,
) -> dict:
    """Back-compat: build an ``evidence.pack.exported`` audit envelope.

    Delegates to :func:`service.evidencePackAuditService.build_event`.
    """
    from service.evidencePackAuditService import EVENT_EXPORTED, build_event

    return build_event(
        event_type=EVENT_EXPORTED,
        action="export",
        pack_id=pack_id,
        token_payload=token_payload,
        tenant_id=tenant_id,
        trace_id=trace_id,
        request_id=request_id,
    )


async def call_audit_event(
    pack_id: str,
    tenant_id: str | None,
    token_payload: dict,
    trace_id: str,
    request_id: str,
) -> None:
    """Back-compat fire-and-forget wrapper around :func:`emit_exported`."""
    try:
        emit_exported(
            pack_id=pack_id,
            token_payload=token_payload,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as exc:
        logger.warning("Audit event build failed for pack %s: %s", pack_id, exc)
