"""
PostgreSQL implementation of DatabaseAdapter.

Uses psycopg (psycopg3) for async access.  Connection pool lifecycle is
managed via connect() / disconnect() — typically called at application
startup and shutdown.

Query safety:
    All filter values, update values, and primary key values are bound
    as %s parameters (psycopg3 positional style).  Table and column names
    are double-quoted and validated against a safe identifier pattern so
    they can never be used for injection.

Supported filter shapes (see DatabaseAdapter docstring):

    1. Simple equality  — matches rows where column IS NOT DISTINCT FROM value
        (NULL-safe equality)

    2. Dot-notation JSONB path — matches a key inside a plain nested object.
       Supports arbitrary depth; intermediate keys use -> and the final key uses ->>.
       {"field": "details.priority", "value": "high"}               # single level
       {"field": "details.address.city", "value": "Boston"}         # multi-level

       Translated to:
           ("details"->>'priority') IS NOT DISTINCT FROM %s
           ("details"->'address'->>'city') IS NOT DISTINCT FROM %s

    3. JSON array element match — matches rows where any element of a JSONB array
       contains an object whose key equals the value. "field" is either a plain
       column name (top-level array) or a dot-path to a nested array.
       {"field": "details", "json_array_key": "reason_code", "value": "WAIVER_OVERRIDE"}
       {"field": "payload.denial_reasons", "json_array_key": "code", "value": "CROSS_REGION"}

       Translated to (nested example):
           EXISTS (
               SELECT 1
               FROM jsonb_array_elements("payload"->'denial_reasons') AS _elem
               WHERE (_elem->>'code') IS NOT DISTINCT FROM %s
           )
"""
import logging
import re
from typing import Any

import psycopg
import psycopg.errors
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from data.databaseAdapter import AdapterError, DatabaseAdapter

logger = logging.getLogger(__name__)

# Allowed characters in identifiers (table / column names).
# This is intentionally strict: only letters, digits, and underscores.
_SAFE_IDENTIFIER = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

# Maximum rows returnable in a single find() call.
_LIMIT_MAX = 10_000


def _quote(identifier: str) -> str:
    """Double-quote a PostgreSQL identifier after validating it is safe."""
    if not _SAFE_IDENTIFIER.match(identifier):
        raise ValueError(
            f"Unsafe identifier '{identifier}': must start with a letter or underscore and "
            "contain only letters, digits, and underscores."
        )
    return f'"{identifier}"'


def _build_search_path_options(schema: str) -> str:
    """
    Build a safe libpq ``options`` string for setting search_path.

    Accepts a single schema name or a comma-separated list of schema names.
    Each part is validated against _SAFE_IDENTIFIER so that spaces, quotes,
    and extra ``-c`` flags cannot be injected via a crafted schema value.
    """
    parts = [part.strip() for part in schema.split(",")]
    safe_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        if not _SAFE_IDENTIFIER.match(part):
            raise ValueError(
                f"Unsafe schema name '{part}': must start with a letter or underscore and "
                "contain only letters, digits, and underscores."
            )
        safe_parts.append(part)
    if not safe_parts:
        raise ValueError("schema must contain at least one valid identifier.")
    # Double-quote each validated schema identifier so PostgreSQL preserves case
    # and interprets them as identifiers, preventing injection.
    quoted_parts = [_quote(part) for part in safe_parts]
    return f"-c search_path={','.join(quoted_parts)}"


class PostgresAdapter(DatabaseAdapter):
    """
    Async PostgreSQL adapter backed by a psycopg_pool.AsyncConnectionPool.

    Args:
        dsn: PostgreSQL DSN string, e.g.
             "postgresql://user:password@host:5432/dbname"
             Overrides individual keyword arguments when provided.
        host, port, database, user, password: Individual connection params.
        min_size, max_size: Connection pool sizing.
    """

    def __init__(
        self,
        dsn: str | None = None,
        *,
        host: str = "localhost",
        port: int = 5432,
        database: str = "audit_events",
        user: str = "postgres",
        password: str = "",
        schema: str | None = None,
        min_size: int = 2,
        max_size: int = 10,
    ) -> None:
        self._dsn = dsn
        self._host = host
        self._port = port
        self._database = database
        self._user = user
        self._password = password
        self._schema = schema
        self._min_size = min_size
        self._max_size = max_size
        self._pool: AsyncConnectionPool | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Create the psycopg connection pool."""
        if self._pool is not None:
            return
        logger.info("Creating PostgreSQL connection pool")
        if self._dsn:
            if self._schema:
                # Merge DSN with schema-derived search_path, unless the DSN
                # already carries its own `options` (respect explicit overrides).
                conninfo_params = psycopg.conninfo.conninfo_to_dict(self._dsn)
                if not conninfo_params.get("options"):
                    conninfo_params["options"] = _build_search_path_options(self._schema)
                conninfo = psycopg.conninfo.make_conninfo(**conninfo_params)
            else:
                conninfo = self._dsn
        else:
            kwargs: dict[str, Any] = dict(
                host=self._host,
                port=self._port,
                dbname=self._database,
                user=self._user,
                password=self._password,
            )
            if self._schema:
                kwargs["options"] = _build_search_path_options(self._schema)
            conninfo = psycopg.conninfo.make_conninfo(**kwargs)
        pool = AsyncConnectionPool(
            conninfo,
            min_size=self._min_size,
            max_size=self._max_size,
            open=False,
        )
        try:
            await pool.open()
        except Exception:
            try:
                await pool.close()
            except Exception:
                # Ignore close errors to avoid masking the original exception.
                pass
            raise
        self._pool = pool
        logger.info("PostgreSQL connection pool ready")

    async def disconnect(self) -> None:
        """Close the psycopg connection pool."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
            logger.info("PostgreSQL connection pool closed")

    def _require_pool(self) -> AsyncConnectionPool:
        if self._pool is None:
            raise RuntimeError("PostgresAdapter: connect() has not been called.")
        return self._pool

    # ------------------------------------------------------------------
    # Internal helpers — query builders
    # ------------------------------------------------------------------

    @staticmethod
    def _build_where(
        filters: list[dict[str, Any]],
    ) -> tuple[str, list[Any]]:
        """
        Convert a list of filter dicts to a parameterised WHERE clause.

        Returns:
            (sql_fragment, bound_values)
            sql_fragment is "" (empty string) when filters is empty.
            Uses %s placeholders (psycopg3 positional parameter style).

        NULL handling: equality clauses use ``IS NOT DISTINCT FROM %s`` so
        that passing ``value=None`` correctly matches NULL rows.  Plain
        ``= %s`` would silently return zero rows for NULL values in PostgreSQL.

        Supported filter shapes: see module docstring and DatabaseAdapter class docstring.

        """
        if not filters:
            return "", []

        clauses: list[str] = []
        values: list[Any] = []

        for f in filters:
            field = f.get("field")
            if "value" not in f:
                raise ValueError(f"Filter is missing required 'value' key: {f!r}")
            value = f["value"]
            json_array_key = f.get("json_array_key")

            if not field:
                raise ValueError(f"Filter is missing required 'field' key: {f!r}")

            # Parse optional dot-notation (e.g. "details.address.city") upfront.
            # All parts after the first are the JSONB traversal path; may be empty.
            _parts = field.split(".")
            col, jsonb_path = _parts[0], _parts[1:]

            if json_array_key:
                # EXISTS (SELECT 1 FROM jsonb_array_elements(<source>) AS _elem
                #         WHERE (_elem->>'key') IS NOT DISTINCT FROM %s)
                #
                # When field uses dot-notation (e.g. "payload.denial_reasons"), the
                # dot-path builds the JSONB expression for the nested array source:
                #   field="payload.denial_reasons"  →  "payload"->'denial_reasons'
                # When field has no dot, the column itself is the array (existing behaviour).
                if not _SAFE_IDENTIFIER.match(json_array_key):
                    raise ValueError(
                        f"Unsafe json_array_key '{json_array_key}': "
                        f"must start with a letter or underscore and contain only letters, digits, or underscores."
                    )
                if jsonb_path:
                    for key in jsonb_path:
                        if not _SAFE_IDENTIFIER.match(key):
                            raise ValueError(
                                f"Unsafe JSONB key '{key}' in field '{field}': "
                                f"must start with a letter or underscore and contain only letters, digits, or underscores."
                            )
                    # All keys use -> because the result must be the array itself (JSONB, not text).
                    array_source = _quote(col)
                    for key in jsonb_path:
                        array_source += f"->'{key}'"
                else:
                    array_source = _quote(col)
                clauses.append(
                    f"EXISTS ("
                    f"SELECT 1 FROM jsonb_array_elements({array_source}) AS _elem "
                    f"WHERE (_elem->>'{json_array_key}') IS NOT DISTINCT FROM %s"
                    f")"
                )
            elif jsonb_path:
                # Multi-level JSONB path: ("col"->'k1'->...->>'kN') IS NOT DISTINCT FROM %s
                # Intermediate keys use -> (returns JSONB); final key uses ->> (returns text).
                for key in jsonb_path:
                    if not _SAFE_IDENTIFIER.match(key):
                        raise ValueError(
                            f"Unsafe JSONB key '{key}' in field '{field}': "
                            f"must start with a letter or underscore and contain only letters, digits, or underscores."
                        )
                path_expr = _quote(col)
                for key in jsonb_path[:-1]:
                    path_expr += f"->'{key}'"
                path_expr += f"->>'{jsonb_path[-1]}'"
                clauses.append(f"({path_expr}) IS NOT DISTINCT FROM %s")
            else:
                # IS NOT DISTINCT FROM handles NULL correctly (= %s would not).
                clauses.append(f"{_quote(col)} IS NOT DISTINCT FROM %s")

            values.append(value)

        return " AND ".join(clauses), values

    # ------------------------------------------------------------------
    # Public interface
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
        Query rows matching all filters (AND semantics).

        Example — retrieve audit trails for a tenant filtered by reason_code
        stored inside a JSONB array of objects (details column):

            rows = await adapter.find(
                table="evidence_audit_trail",
                filters=[
                    {"field": "tenant_id", "value": "tenant-123"},
                    {
                        "field": "details",
                        "json_array_key": "reason_code",
                        "value": "WAIVER_OVERRIDE",
                    },
                ],
                order_by="timestamp",
                order_dir="DESC",
                limit=100,
            )
        """
        pool = self._require_pool()
        filters = filters or []

        if limit is not None and not (0 <= limit <= _LIMIT_MAX):
            raise ValueError(f"limit must be between 0 and {_LIMIT_MAX}, got {limit}.")

        where_sql, values = self._build_where(filters)

        sql_parts = [f"SELECT * FROM {_quote(table)}"]
        if where_sql:
            sql_parts.append(f"WHERE {where_sql}")

        if order_by:
            order_dir_safe = "DESC" if order_dir.upper() == "DESC" else "ASC"
            sql_parts.append(f"ORDER BY {_quote(order_by)} {order_dir_safe}")

        if limit is not None:
            sql_parts.append("LIMIT %s")
            values.append(limit)

        if offset is not None:
            sql_parts.append("OFFSET %s")
            values.append(offset)

        sql = " ".join(sql_parts)
        logger.debug("find SQL: %s | param_count: %d", sql, len(values))

        try:
            async with pool.connection() as conn:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(sql, values)
                    rows = await cur.fetchall()
        except psycopg.errors.UndefinedColumn as exc:
            raise ValueError(f"Unknown column referenced in query: {exc}") from exc
        except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
            logger.error("PostgreSQL connectivity failure in find: %s", exc)
            raise AdapterError("Database is unavailable.") from exc
        except psycopg.DatabaseError as exc:
            logger.error("PostgreSQL error in find: %s", exc)
            raise AdapterError("Database query failed.") from exc

        return list(rows)

    async def delete(
        self,
        table: str,
        primary_key: dict[str, Any],
    ) -> int:
        """
        Delete the row identified by *primary_key*.

        All PK values are bound as parameters; no string interpolation of values.
        """
        if not primary_key:
            raise ValueError("primary_key must not be empty.")

        pool = self._require_pool()

        where_sql, values = self._build_where(
            [{"field": k, "value": v} for k, v in primary_key.items()]
        )

        sql = f"DELETE FROM {_quote(table)} WHERE {where_sql}"
        logger.debug("delete SQL: %s | param_count: %d", sql, len(values))

        try:
            async with pool.connection() as conn:
                async with conn.transaction():
                    async with conn.cursor() as cur:
                        await cur.execute(sql, values)
                        rowcount = cur.rowcount
        except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
            logger.error("PostgreSQL connectivity failure in delete: %s", exc)
            raise AdapterError("Database is unavailable.") from exc
        except psycopg.DatabaseError as exc:
            logger.error("PostgreSQL error in delete: %s", exc)
            raise AdapterError("Database query failed.") from exc
        return rowcount

    async def update(
        self,
        table: str,
        primary_key: dict[str, Any],
        updates: dict[str, Any],
    ) -> int:
        """
        Update columns on the row identified by *primary_key*.

        All update values and PK values are bound as parameters.
        """
        if not primary_key:
            raise ValueError("primary_key must not be empty.")
        if not updates:
            raise ValueError("updates must not be empty.")

        pool = self._require_pool()

        values: list[Any] = []
        set_clauses: list[str] = []
        for col, val in updates.items():
            values.append(val)
            set_clauses.append(f"{_quote(col)} = %s")

        where_sql, where_values = self._build_where(
            [{"field": k, "value": v} for k, v in primary_key.items()]
        )
        values.extend(where_values)

        sql = (
            f"UPDATE {_quote(table)} "
            f"SET {', '.join(set_clauses)} "
            f"WHERE {where_sql}"
        )
        logger.debug("update SQL: %s | param_count: %d", sql, len(values))

        try:
            async with pool.connection() as conn:
                async with conn.transaction():
                    async with conn.cursor() as cur:
                        await cur.execute(sql, values)
                        rowcount = cur.rowcount
        except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
            logger.error("PostgreSQL connectivity failure in update: %s", exc)
            raise AdapterError("Database is unavailable.") from exc
        except psycopg.DatabaseError as exc:
            logger.error("PostgreSQL error in update: %s", exc)
            raise AdapterError("Database query failed.") from exc
        return rowcount
