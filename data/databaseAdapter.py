"""
Abstract database adapter interface.

All database implementations must conform to this interface.
The interface is intentionally technology-agnostic — callers interact
only through this contract; PostgreSQL specifics are hidden in the
concrete implementation under data/databases/postgres/.
"""
from abc import ABC, abstractmethod
from typing import Any


class AdapterError(Exception):
    """Raised by a DatabaseAdapter implementation when the backend cannot be
    reached or when a database/query operation fails (for example, due to a
    driver-reported error). Technology-specific exceptions (e.g. psycopg errors)
    must be translated into this type by the concrete adapter so callers remain
    decoupled from the DB driver."""

class DatabaseAdapter(ABC):
    """
    Interface that every database backend must implement.

    Filter specification for find():
        A list of filter dicts, each with the following shape:

        Simple column match:
            {
                "field": "tenant_id",           # column name
                "value": "tenant-123"           # equality value (string match)
            }

        Dot-notation JSONB path (plain nested object — NOT an array):
            {
                "field": "details.priority",    # col DOT key
                "value": "high"                 # value to match (string equality)
            }

        JSON array element match (string match inside a JSONB array of objects):
            {
                "field": "details",              # array column, or dot-path to nested array
                "json_array_key": "reason_code", # key inside each array element
                "value": "WAIVER_OVERRIDE"       # value to match (string equality)
            }

            Dot-notation on "field" navigates to a nested array before expanding it:
            {
                "field": "payload.denial_reasons",  # "payload" col → "denial_reasons" array
                "json_array_key": "code",
                "value": "CROSS_REGION"
            }

        All filter values are bound as query parameters — never interpolated into
        the SQL string.

    Primary key specification for delete() / update():
        A dict mapping primary key column name(s) to their values:
            {"audit_id": "uuid-abc-123"}
    """

    @abstractmethod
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
        Query rows from *table* matching all supplied *filters* (AND semantics).

        Args:
            table:     Table name (unquoted — the implementation must quote it safely).
            filters:   List of filter dicts; see class docstring for shape.
                       An empty list / None returns all rows.
            order_by:  Column name to sort by (optional).
            order_dir: "ASC" or "DESC" (default "ASC").
            limit:     Maximum number of rows to return (optional).
            offset:    Row offset for pagination (optional).

        Returns:
            List of rows, each represented as a plain dict (column → value).
        """

    @abstractmethod
    async def count(
        self,
        table: str,
        filters: list[dict[str, Any]] | None = None,
    ) -> int:
        """
        Count rows from *table* matching all supplied *filters* (AND semantics).

        Args:
            table:   Table name.
            filters: List of filter dicts; see class docstring for shape.
                     An empty list / None counts all rows.

        Returns:
            Number of matching rows.
        """

    @abstractmethod
    async def delete(
        self,
        table: str,
        primary_key: dict[str, Any],
    ) -> int:
        """
        Delete the row identified by *primary_key*.

        Args:
            table:       Table name.
            primary_key: Mapping of PK column name(s) to value(s).
                         All values are bound as query parameters.

        Returns:
            Number of rows deleted (0 if the row did not exist).
        """

    @abstractmethod
    async def update(
        self,
        table: str,
        primary_key: dict[str, Any],
        updates: dict[str, Any],
    ) -> int:
        """
        Update columns on the row identified by *primary_key*.

        Args:
            table:       Table name.
            primary_key: Mapping of PK column name(s) to value(s).
            updates:     Mapping of column name → new value.
                         All values are bound as query parameters.

        Returns:
            Number of rows updated (0 if the row did not exist).
        """

    @abstractmethod
    async def insert(
        self,
        table: str,
        row: dict[str, Any],
    ) -> None:
        """
        Insert a single row into *table*.

        Args:
            table: Table name.
            row:   Mapping of column name → value. All values are bound as
                   query parameters. dict/list values are JSON-serialised.
        """

    @abstractmethod
    async def connect(self) -> None:
        """Open / initialise the underlying connection pool."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Close the underlying connection pool."""
