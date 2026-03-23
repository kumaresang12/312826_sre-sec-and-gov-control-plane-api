"""
Audit event query service — retrieves audit events from PostgreSQL to
support evidence pack generation.

Usage example (within a FastAPI route or service):

    events = await AuditEventQueryService(request.app.state.db).retrieve_audit_events(
        event_type="policy.decision.denied",
        reason_code="CROSS_REGION",      # reserved keyword — checks denial_reasons[*].code
        actor_id="svc-account-xyz",      # attribute filter — root-level column equality
    )

The DatabaseService (app.state.db) is created and connected at application
startup via the FastAPI lifespan. Pass it in; do not manage adapter lifecycle here.
"""
import logging
from typing import Any

from service.databaseService import DatabaseService, DatabaseServiceError

logger = logging.getLogger(__name__)


class AuditEventQueryError(Exception):
    """Raised when audit event retrieval fails due to a database error."""


class AuditEventQueryService:
    """
    Retrieves audit events from PostgreSQL for evidence pack generation.

    Filtering layers:
      Layer 1 — event_type: simple string equality against the event_type column.
      Layer 2 — **attribute_filters: column equality; dot-notation supported for
                JSONB fields (e.g. payload.decision_id).
      Layer 3 — reason_code: checks whether any element of payload->'denial_reasons'
                has a "code" field matching the supplied value.

    Raises:
        ValueError:           Invalid/empty inputs or unsafe column name segments.
        AuditEventQueryError: Database connectivity or query execution failure.
    """

    def __init__(self, db: DatabaseService) -> None:
        self._db = db

    async def retrieve_audit_events(
        self,
        event_type: str,
        *,
        reason_code: str | None = None,
        limit: int | None = None,
        **attribute_filters: str,
    ) -> list[dict[str, Any]]:
        """
        Retrieve audit events matching the supplied criteria.

        Args:
            event_type:          Exact string match against the event_type column (Layer 1).
            reason_code:         Optional. Checks whether any element of
                                 payload->'denial_reasons' has a "code" field equal to
                                 this value (Layer 3 reserved keyword).
            limit:               Optional maximum number of rows to return.
            **attribute_filters: Column equality filters (Layer 2).
                                 Dot-notation supported for JSONB paths, but
                                 dotted keys must be passed via dict-expansion
                                 because they are not valid Python identifiers:
                                 e.g. actor_id="svc-account-xyz"
                                      **{"payload.decision_id": "dec-001"}

        Returns:
            List of matching audit event dicts in ascending timestamp order.

        Raises:
            ValueError:           event_type/reason_code is blank, or an
                                  attribute_filters key contains an unsafe segment.
            AuditEventQueryError: Database connectivity or query execution failure.
        """
        # --- Input validation ---
        if not event_type or not event_type.strip():
            raise ValueError("event_type must be a non-empty string.")

        if reason_code is not None and not reason_code.strip():
            raise ValueError("reason_code must be a non-empty string when provided.")

        # --- Build filter list ---
        filters: list[dict[str, Any]] = [
            {"field": "event_type", "value": event_type},
        ]

        # Layer 2: column (or JSONB dot-path) equality
        for key, value in attribute_filters.items():
            filters.append({"field": key, "value": value})

        # Layer 3: reason_code → denial_reasons[*].code
        if reason_code is not None:
            filters.append({
                "field": "payload.denial_reasons",
                "json_array_key": "code",
                "value": reason_code,
            })

        # --- Execute ---
        try:
            return await self._db.find(
                table="audit_events",
                filters=filters,
                order_by="timestamp",
                order_dir="ASC",
                limit=limit,
            )
        except DatabaseServiceError as exc:
            logger.debug("Failed to retrieve audit events: %s", exc)
            raise AuditEventQueryError("Failed to retrieve audit events.") from exc
