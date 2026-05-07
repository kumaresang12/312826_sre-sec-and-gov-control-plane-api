"""
Expire Waiver Service — core logic for the waiver expiry cron job.

Responsibility:
  1. Query PostgreSQL for waivers past their expiry date whose status is
     still a non-terminal value (``approved`` or ``requested``).
  2. For approved waivers, remove the entry from OPA (best-effort — the
     waiver is already ignored by OPA at evaluation time once it has expired,
     so a removal failure is not critical).
  3. Update each expired waiver's status to ``expired`` in PostgreSQL.
  4. Emit a ``waiver.expired`` audit event for each processed waiver.

No rollback is performed: if OPA removal succeeds but the database update
fails, the next run will find the waiver still in ``approved`` status,
skip OPA (entry not found → idempotent), and retry the database update.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List

from app.config import get_config
from service.databaseService import DatabaseService, DatabaseServiceError
from service.policyManagerService import PolicyManagerService, PolicyManagerServiceError
from service.waiverAuditService import emit_waiver_expired

logger = logging.getLogger(__name__)

# Non-terminal statuses whose waivers can expire.
# Only ``approved`` waivers are present in OPA; ``requested`` waivers that
# lapse without approval only need a database status update.
_EXPIRABLE_STATUSES = ("approved", "requested")

# Loaded once at module import — safe because the config is read-only after startup.
_config = get_config()
WAIVERS_TABLE: str = _config["postgres"]["tables"]["waivers"]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _iso(value: Any) -> str | None:
    """Convert a datetime (or string) to an ISO-8601 string, or return None."""
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


async def _fetch_expired_waivers(db: DatabaseService) -> List[Dict[str, Any]]:
    """Return all non-terminal waivers whose ``expires_at`` is before now.

    Uses a server-side ``<`` comparison so only rows that are genuinely past
    their expiry date are returned, regardless of how large the waivers table
    grows.
    """
    now = datetime.now(timezone.utc).isoformat()
    try:
        rows = await db.find(
            table=WAIVERS_TABLE,
            filters=[
                {
                    "field": "status",
                    "operator": "in",
                    "value": list(_EXPIRABLE_STATUSES),
                },
                {
                    "field": "expires_at",
                    "operator": "lt",
                    "value": now,
                },
            ],
        )
    except DatabaseServiceError as exc:
        logger.error("Failed to query expired waivers: %s", exc)
        raise
    return rows


def _remove_from_opa(
    policy_manager: PolicyManagerService,
    waiver: Dict[str, Any],
) -> bool:
    """Attempt to remove a waiver entry from OPA.

    Returns ``True`` if the removal succeeded or the entry was already absent.
    Returns ``False`` on an OPA communication failure so the caller can log
    and continue — expiry processing should not be halted by OPA issues.
    """
    tenant_id: str | None = waiver.get("tenant_id")
    waiver_type: str | None = waiver.get("scope_resource_type")
    resource_id: str | None = waiver.get("scope_resource_id")
    waiver_id: str = str(waiver.get("waiver_id", ""))

    if not all([tenant_id, waiver_type, resource_id, waiver_id]):
        logger.warning(
            "Skipping OPA removal for waiver %s — missing required scope fields",
            waiver_id,
        )
        return True  # Nothing to remove; treat as success.

    try:
        policy_manager.delete_policy_waiver(
            tenant=tenant_id,  # type: ignore[arg-type]
            waiver_type=waiver_type,  # type: ignore[arg-type]
            resource_id=resource_id,  # type: ignore[arg-type]
            waiver_id=waiver_id,
        )
        logger.info("Removed waiver %s from OPA (tenant=%s)", waiver_id, tenant_id)
        return True
    except PolicyManagerServiceError as exc:
        logger.error(
            "OPA removal failed for waiver %s (tenant=%s): %s — continuing",
            waiver_id,
            tenant_id,
            exc,
        )
        return False


async def _mark_expired_in_db(
    db: DatabaseService,
    waiver: Dict[str, Any],
) -> bool:
    """Set waiver status to ``expired`` in PostgreSQL.

    Returns ``True`` on success, ``False`` on failure so the caller can continue
    processing the remaining waivers rather than aborting the entire run.
    """
    waiver_id_raw = waiver.get("waiver_id")
    waiver_id: str = str(waiver_id_raw)
    now = datetime.now(timezone.utc).isoformat()

    try:
        updated = await db.update(
            table=WAIVERS_TABLE,
            primary_key={"waiver_id": uuid.UUID(waiver_id)},
            updates={"status": "expired", "updated_at": now},
        )
        if updated:
            logger.info("Marked waiver %s as expired in database", waiver_id)
        else:
            logger.warning(
                "Waiver %s row not found during status update (already deleted?)",
                waiver_id,
            )
        return True
    except (DatabaseServiceError, ValueError) as exc:
        logger.error(
            "Failed to update waiver %s status to expired: %s — continuing",
            waiver_id,
            exc,
        )
        return False


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def run_expire_waivers() -> None:
    """Run one full expiry sweep.

    Lifecycle:
      - Opens a fresh ``DatabaseService`` connection.
      - Fetches expired waivers.
      - For each waiver, sequentially:
          1. (approved only) Remove from OPA — failure is non-fatal.
          2. Update database status to ``expired``.
          3. (on DB success) Emit ``waiver.expired`` audit event.
      - Closes the database connection when done.

    This function is designed to be called from a scheduler loop or a
    one-shot CLI invocation.
    """
    db = DatabaseService()
    await db.connect()

    policy_manager = PolicyManagerService()

    processed = 0
    failed_opa = 0
    failed_db = 0

    try:
        expired_waivers = await _fetch_expired_waivers(db)
        logger.info("Expire-waivers sweep: found %d waiver(s) to process", len(expired_waivers))

        for waiver in expired_waivers:
            waiver_id: str = str(waiver.get("waiver_id", ""))
            tenant_id: str | None = waiver.get("tenant_id")
            status: str = waiver.get("status", "")
            expires_at_str: str | None = _iso(waiver.get("expires_at"))

            # Step 1 — Remove from OPA (only approved waivers are synced to OPA).
            if status == "approved":
                opa_ok = _remove_from_opa(policy_manager, waiver)
                if not opa_ok:
                    failed_opa += 1
                    # Non-fatal: continue to DB update so the waiver is still
                    # marked expired and a re-run won't re-attempt OPA removal.

            # Step 2 — Mark expired in the database.
            db_ok = await _mark_expired_in_db(db, waiver)
            if not db_ok:
                failed_db += 1
                # Skip audit event when the DB update failed — the waiver will
                # be retried on the next run.
                continue

            # Step 3 — Emit waiver.expired audit event (fire-and-forget).
            try:
                emit_waiver_expired(
                    waiver_id=waiver_id,
                    expires_at=expires_at_str,
                    tenant_id=tenant_id,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to emit waiver.expired event for %s: %s", waiver_id, exc
                )

            processed += 1

    finally:
        await db.disconnect()

    logger.info(
        "Expire-waivers sweep complete: processed=%d failed_opa=%d failed_db=%d",
        processed,
        failed_opa,
        failed_db,
    )
