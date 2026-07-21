"""
Database service — business logic facade over the database adapter.

Callers (routes, background consumers, etc.) interact with this service
rather than the adapter directly.  This keeps SQL / JSONB details out of
the application layer and makes swapping the backend straightforward.

Usage example:

    from service.databaseService import DatabaseService

    svc = DatabaseService()
    await svc.connect()

    # Filter by reason_code nested inside a JSONB array of objects (details)
    trails = await svc.find(
        table="evidence_audit_trail",
        filters=[
            {"field": "tenant_id", "value": "tenant-123"},
            {"field": "details", "json_array_key": "reason_code", "value": "WAIVER_OVERRIDE"},
        ],
    )

    await svc.disconnect()
"""
import logging
from typing import Any

from app.config import get_config
from data.databases.postgres.postgresAdapter import PostgresAdapter
from data.databaseAdapter import AdapterError, DatabaseAdapter

logger = logging.getLogger(__name__)


class DatabaseServiceError(Exception):
    """Raised when the database cannot be reached or a query fails."""


def _build_adapter() -> DatabaseAdapter:
    """Construct the configured database adapter from environment config."""
    config = get_config()
    pg_cfg = config.get("postgres", {})

    def _get_int(key: str) -> int | None:
        value = pg_cfg.get(key)
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if stripped == "":
                return None
            value = stripped
        return int(value)

    kwargs = {
        "dsn": pg_cfg.get("dsn"),
        "host": pg_cfg.get("host"),
        "port": _get_int("port"),
        "database": pg_cfg.get("database"),
        "user": pg_cfg.get("user"),
        "password": pg_cfg.get("password"),
        "schema": pg_cfg.get("schema"),
        "min_size": _get_int("pool_min_size"),
        "max_size": _get_int("pool_max_size"),
    }
    kwargs = {k: v for k, v in kwargs.items() if v is not None}
    return PostgresAdapter(**kwargs)


class DatabaseService:
    """
    Facade that exposes business-oriented query methods and delegates
    to the underlying DatabaseAdapter.

    Lifecycle:
        Call connect() once at application startup (e.g. in FastAPI lifespan),
        and disconnect() at shutdown.
    """

    def __init__(self, adapter: DatabaseAdapter | None = None) -> None:
        self._adapter: DatabaseAdapter = adapter or _build_adapter()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Open the database connection pool."""
        await self._adapter.connect()

    async def disconnect(self) -> None:
        """Close the database connection pool."""
        await self._adapter.disconnect()

    # ------------------------------------------------------------------
    # Generic pass-through methods
    # ------------------------------------------------------------------

    async def find(
        self,
        table: str,
        filters: list[dict[str, Any]] | None = None,
        order_by: str | None = None,
        order_dir: str = "ASC",
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[dict[str, Any]]:
        """
        Generic find on any table with dynamic parameterised filters.

        Filter shapes:

          Simple column match (NULL-safe equality):
            {"field": "status", "value": "approved"}
            {"field": "deleted_at", "value": None}   # matches NULL rows

          Dot-notation JSONB path (plain nested object — NOT an array):
            {"field": "details.priority", "value": "high"}               # single level
            {"field": "details.address.city", "value": "Boston"}         # multi-level

          JSON array element match (string match inside a JSONB array of objects):
            {"field": "details", "json_array_key": "reason_code", "value": "WAIVER_OVERRIDE"}

            Dot-notation on "field" navigates to a nested array before expanding it:
            {"field": "payload.denial_reasons", "json_array_key": "code", "value": "CROSS_REGION"}

        All filter values are bound as query parameters — never interpolated into SQL.
        Returns list of row dicts.

        Raises:
            ValueError:           Invalid caller input, such as an unknown column
                                  name, unsafe/unsupported identifier, or malformed
                                  filter arguments passed to the adapter.
            DatabaseServiceError: Database connectivity or query execution failure.
        """
        try:
            return await self._adapter.find(
                table=table,
                filters=filters,
                order_by=order_by,
                order_dir=order_dir,
                limit=limit,
                offset=offset,
            )
        except (AdapterError, ValueError) as exc:
            logger.debug("Database error in find: %s", exc)
            logger.error("Database query failed.")
            raise DatabaseServiceError("Database query failed.") from exc

    async def delete(
        self,
        table: str,
        primary_key: dict[str, Any],
    ) -> int:
        """
        Delete the row identified by *primary_key*.

        Returns the number of rows deleted.

        Raises:
            DatabaseServiceError: Database connectivity or query execution failure.
        """
        try:
            return await self._adapter.delete(table=table, primary_key=primary_key)
        except (AdapterError, ValueError) as exc:
            logger.debug("Database error in delete: %s", exc)
            logger.error("Database delete operation failed.")
            raise DatabaseServiceError("Database delete operation failed.") from exc

    async def count(
        self,
        table: str,
        filters: list[dict[str, Any]] | None = None,
    ) -> int:
        """
        Generic count on any table with dynamic parameterised filters.

        Returns the number of rows that match the supplied filters.

        Raises:
            ValueError:           Invalid caller input, such as an unknown column
                                  name, unsafe/unsupported identifier, or malformed
                                  filter arguments passed to the adapter.
            DatabaseServiceError: Database connectivity or query execution failure.
        """
        try:
            return await self._adapter.count(
                table=table,
                filters=filters,
            )
        except (AdapterError, ValueError) as exc:
            logger.debug("Database error in count: %s", exc)
            logger.error("Database count operation failed.")
            raise DatabaseServiceError("Database count operation failed.") from exc

    async def update(
        self,
        table: str,
        primary_key: dict[str, Any],
        updates: dict[str, Any],
    ) -> int:
        """
        Update columns on the row identified by *primary_key*.

        Returns the number of rows updated.

        Raises:
            DatabaseServiceError: Database connectivity or query execution failure.
            ValueError: If *primary_key* or *updates* is empty, or if unsafe identifiers
            are provided and rejected by the underlying adapter.
        """
        try:
            return await self._adapter.update(
                table=table,
                primary_key=primary_key,
                updates=updates,
            )
        except (AdapterError, ValueError) as exc:
            logger.debug("Database error in update: %s", exc)
            logger.error("Database update operation failed.")
            raise DatabaseServiceError("Database update operation failed.") from exc

    async def insert(
        self,
        table: str,
        row: dict[str, Any],
    ) -> None:
        """
        Insert a single row into *table*.

        Raises:
            DatabaseServiceError: Database connectivity or query execution failure.
            ValueError: If *row* is empty or contains unsafe identifiers.
        """
        try:
            await self._adapter.insert(table=table, row=row)
        except (AdapterError, ValueError) as exc:
            logger.debug("Database error in insert: %s", exc)
            logger.error("Database insert operation failed.")
            raise DatabaseServiceError("Database insert operation failed.") from exc
