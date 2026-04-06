"""
Tests for data.databases.postgres.postgresAdapter module.

Covers:
  - _quote()        : identifier safety helper
  - _build_where()  : parameterised WHERE clause builder (all filter shapes)
  - PostgresAdapter : construction, connect/disconnect lifecycle, pool guard
  - find()          : query building and delegation to psycopg3
  - delete()        : DELETE SQL construction and rowcount
  - update()        : UPDATE SQL construction and rowcount

External dependencies (psycopg, psycopg_pool) are fully mocked — no real
database is needed.
"""
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_cursor_ctx(rows=None, rowcount=0):
    """
    Return (cursor mock, cursor async-context-manager mock).

    Used to simulate:
        async with conn.cursor(...) as cur:
            await cur.execute(sql, params)
            rows = await cur.fetchall()   # or cur.rowcount for DML
    """
    cur = AsyncMock()
    cur.fetchall = AsyncMock(return_value=rows if rows is not None else [])
    first_row = (rows[0] if rows else None)
    cur.fetchone = AsyncMock(return_value=first_row)
    cur.rowcount = rowcount
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=cur)
    ctx.__aexit__ = AsyncMock(return_value=None)
    return cur, ctx


def _make_conn_ctx(cursor_ctx):
    """
    Return (connection mock, connection async-context-manager mock).

    Used to simulate:
        async with pool.connection() as conn:
    """
    conn = MagicMock()
    # Cursor async context manager: async with conn.cursor(...) as cur:
    conn.cursor = MagicMock(return_value=cursor_ctx)
    # Transaction async context manager: async with conn.transaction():
    transaction_ctx = MagicMock()
    transaction_ctx.__aenter__ = AsyncMock(return_value=conn)
    transaction_ctx.__aexit__ = AsyncMock(return_value=None)
    conn.transaction = MagicMock(return_value=transaction_ctx)
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=conn)
    ctx.__aexit__ = AsyncMock(return_value=None)
    return conn, ctx


def _make_pool_with_query(rows=None, rowcount=0):
    """
    Return (pool mock, conn mock, cursor mock) wired for a single query.

    The pool.connection() context yields conn; conn.cursor(...) context
    yields cur — matching the psycopg3 async pool pattern.
    """
    cur, cursor_ctx = _make_cursor_ctx(rows=rows, rowcount=rowcount)
    conn, conn_ctx = _make_conn_ctx(cursor_ctx)
    pool = MagicMock()
    pool.connection = MagicMock(return_value=conn_ctx)
    return pool, conn, cur


# ---------------------------------------------------------------------------
# _quote
# ---------------------------------------------------------------------------

class TestQuoteIdentifier:
    """Tests for the _quote() identifier-safety helper."""

    def test_should_wrap_simple_identifier_in_double_quotes(self):
        from data.databases.postgres.postgresAdapter import _quote
        assert _quote("tenant_id") == '"tenant_id"'

    def test_should_accept_identifier_starting_with_underscore(self):
        from data.databases.postgres.postgresAdapter import _quote
        assert _quote("_internal_col") == '"_internal_col"'

    def test_should_accept_mixed_case_alphanumeric_identifier(self):
        from data.databases.postgres.postgresAdapter import _quote
        assert _quote("MyTable123") == '"MyTable123"'

    def test_should_raise_for_identifier_containing_space(self):
        from data.databases.postgres.postgresAdapter import _quote
        with pytest.raises(ValueError, match="Unsafe identifier"):
            _quote("bad column")

    def test_should_raise_for_identifier_containing_semicolon(self):
        from data.databases.postgres.postgresAdapter import _quote
        with pytest.raises(ValueError, match="Unsafe identifier"):
            _quote("col; DROP TABLE users")

    def test_should_raise_for_identifier_containing_dot(self):
        from data.databases.postgres.postgresAdapter import _quote
        with pytest.raises(ValueError, match="Unsafe identifier"):
            _quote("schema.table")

    def test_should_raise_for_identifier_containing_dash(self):
        from data.databases.postgres.postgresAdapter import _quote
        with pytest.raises(ValueError, match="Unsafe identifier"):
            _quote("bad-col")

    def test_should_raise_for_empty_string(self):
        from data.databases.postgres.postgresAdapter import _quote
        with pytest.raises(ValueError, match="Unsafe identifier"):
            _quote("")


# ---------------------------------------------------------------------------
# _build_where
# ---------------------------------------------------------------------------

class TestBuildWhere:
    """Tests for the _build_where() static helper (all filter shapes)."""

    @pytest.fixture
    def build_where(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        return PostgresAdapter._build_where

    def test_should_return_empty_sql_and_values_for_empty_list(self, build_where):
        sql, values = build_where([])
        assert sql == ""
        assert values == []

    def test_should_build_simple_equality_clause(self, build_where):
        sql, values = build_where([{"field": "tenant_id", "value": "t-123"}])
        assert sql == '("tenant_id") IS NOT DISTINCT FROM %s'
        assert values == ["t-123"]

    def test_should_accept_none_as_value_in_simple_filter(self, build_where):
        """None is passed as a bound parameter with IS NOT DISTINCT FROM so NULL rows match."""
        sql, values = build_where([{"field": "deleted_at", "value": None}])
        assert '("deleted_at") IS NOT DISTINCT FROM %s' in sql
        assert values == [None]

    def test_should_build_jsonb_dot_notation_clause(self, build_where):
        sql, values = build_where([{"field": "details.priority", "value": "high"}])
        assert sql == "(\"details\"->>'priority') IS NOT DISTINCT FROM %s"
        assert values == ["high"]

    def test_should_build_two_level_jsonb_dot_notation_clause(self, build_where):
        sql, values = build_where([{"field": "details.address.city", "value": "Boston"}])
        assert sql == "(\"details\"->'address'->>'city') IS NOT DISTINCT FROM %s"
        assert values == ["Boston"]

    def test_should_build_three_level_jsonb_dot_notation_clause(self, build_where):
        sql, values = build_where([
            {"field": "metadata.location.address.country", "value": "IE"}
        ])
        assert sql == "(\"metadata\"->'location'->'address'->>'country') IS NOT DISTINCT FROM %s"
        assert values == ["IE"]

    def test_should_raise_for_unsafe_jsonb_key_in_dot_notation(self, build_where):
        with pytest.raises(ValueError, match="Unsafe JSONB key"):
            build_where([{"field": "details.bad-key!", "value": "x"}])

    def test_should_build_json_array_exists_clause(self, build_where):
        sql, values = build_where([
            {"field": "details", "json_array_key": "code", "value": "API_ACCESS_DENIED"}
        ])
        assert "EXISTS" in sql
        assert "jsonb_array_elements" in sql
        assert '"details"' in sql
        assert "'code'" in sql
        assert "%s" in sql
        assert values == ["API_ACCESS_DENIED"]

    def test_should_raise_for_unsafe_json_array_key(self, build_where):
        with pytest.raises(ValueError, match="Unsafe json_array_key"):
            build_where([
                {"field": "col", "json_array_key": "key'; DROP TABLE--", "value": "x"}
            ])

    def test_should_join_multiple_filters_with_and(self, build_where):
        sql, values = build_where([
            {"field": "tenant_id", "value": "t-1"},
            {"field": "status", "value": "active"},
        ])
        assert " AND " in sql
        assert '("tenant_id") IS NOT DISTINCT FROM %s' in sql
        assert '("status") IS NOT DISTINCT FROM %s' in sql
        assert values == ["t-1", "active"]

    def test_should_mix_filter_types_in_same_where_clause(self, build_where):
        sql, values = build_where([
            {"field": "tenant_id", "value": "t-1"},
            {"field": "details.reason", "value": "WAIVER"},
            {"field": "tags", "json_array_key": "name", "value": "urgent"},
        ])
        assert sql.count(" AND ") == 2
        assert len(values) == 3

    def test_should_use_positional_placeholder_for_all_clauses(self, build_where):
        """All placeholders use %s style (IS NOT DISTINCT FROM %s) — no numbered $N params."""
        sql, values = build_where([
            {"field": "col_a", "value": "x"},
            {"field": "col_b", "value": "y"},
        ])
        assert sql.count("%s") == 2
        assert "$" not in sql

    def test_should_raise_when_filter_is_missing_field_key(self, build_where):
        with pytest.raises(ValueError, match="missing required 'field' key"):
            build_where([{"value": "something_without_field"}])

    def test_should_support_neq_operator(self, build_where):
        sql, values = build_where([{"field": "status", "operator": "neq", "value": "archived"}])
        assert sql == '("status") IS DISTINCT FROM %s'
        assert values == ["archived"]

    def test_should_support_gt_operator(self, build_where):
        sql, values = build_where([{"field": "created_at", "operator": "gt", "value": "2026-01-01"}])
        assert sql == '("created_at") > %s'
        assert values == ["2026-01-01"]

    def test_should_support_gte_operator(self, build_where):
        sql, values = build_where([{"field": "created_at", "operator": "gte", "value": "2026-01-01"}])
        assert sql == '("created_at") >= %s'
        assert values == ["2026-01-01"]

    def test_should_support_lt_operator(self, build_where):
        sql, values = build_where([{"field": "created_at", "operator": "lt", "value": "2026-12-31"}])
        assert sql == '("created_at") < %s'
        assert values == ["2026-12-31"]

    def test_should_support_lte_operator(self, build_where):
        sql, values = build_where([{"field": "created_at", "operator": "lte", "value": "2026-12-31"}])
        assert sql == '("created_at") <= %s'
        assert values == ["2026-12-31"]

    def test_should_support_in_operator_with_value_list(self, build_where):
        sql, values = build_where([{"field": "control_id", "operator": "in", "value": ["c-1", "c-2"]}])
        assert sql == '("control_id") IN (%s, %s)'
        assert values == ["c-1", "c-2"]

    def test_should_raise_for_empty_in_values(self, build_where):
        with pytest.raises(ValueError, match="in operator must be a non-empty list or tuple"):
            build_where([{"field": "control_id", "operator": "in", "value": []}])

    def test_should_raise_for_unrecognised_operator(self, build_where):
        with pytest.raises(ValueError, match="Unrecognised operator"):
            build_where([{"field": "status", "operator": "between", "value": "x"}])

    def test_should_support_dot_notation_with_non_equality_operator(self, build_where):
        sql, values = build_where([{"field": "details.priority", "operator": "gte", "value": "2"}])
        assert sql == "(\"details\"->>'priority') >= %s"
        assert values == ["2"]


# ---------------------------------------------------------------------------
# PostgresAdapter — construction
# ---------------------------------------------------------------------------

class TestPostgresAdapterConstruction:

    def test_should_store_dsn_when_provided(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        adapter = PostgresAdapter(dsn="postgresql://user:pw@host:5432/db")
        assert adapter._dsn == "postgresql://user:pw@host:5432/db"

    def test_should_store_individual_connection_params(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        adapter = PostgresAdapter(
            host="myhost", port=5433, database="mydb", user="myuser",
            password="secret", min_size=1, max_size=5,
        )
        assert adapter._host == "myhost"
        assert adapter._port == 5433
        assert adapter._database == "mydb"
        assert adapter._user == "myuser"
        assert adapter._password == "secret"
        assert adapter._min_size == 1
        assert adapter._max_size == 5

    def test_should_default_pool_to_none(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        assert PostgresAdapter()._pool is None


# ---------------------------------------------------------------------------
# PostgresAdapter — lifecycle (connect / disconnect / _require_pool)
# ---------------------------------------------------------------------------

class TestPostgresAdapterLifecycle:

    async def test_should_create_pool_via_dsn_when_dsn_is_set(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        adapter = PostgresAdapter(dsn="postgresql://user:pw@host:5432/db")
        mock_pool = AsyncMock()
        with patch(
            "data.databases.postgres.postgresAdapter.AsyncConnectionPool",
            return_value=mock_pool,
        ) as mock_cls:
            await adapter.connect()
        assert mock_cls.call_args.args[0] == "postgresql://user:pw@host:5432/db"
        mock_pool.open.assert_called_once()

    async def test_should_create_pool_via_kwargs_when_no_dsn(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        adapter = PostgresAdapter(
            host="myhost", port=5433, database="mydb", user="myuser", schema="myschema",
            password="secret", min_size=1, max_size=5,
        )
        mock_pool = AsyncMock()
        with patch(
            "data.databases.postgres.postgresAdapter.AsyncConnectionPool",
            return_value=mock_pool,
        ) as mock_cls:
            await adapter.connect()
        kw = mock_cls.call_args.kwargs
        assert kw["min_size"] == 1
        assert kw["max_size"] == 5
        mock_pool.open.assert_called_once()

    async def test_connect_is_idempotent(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        adapter = PostgresAdapter(host="localhost", port=5432, database="db", user="user", schema="public")
        mock_pool = AsyncMock()
        with patch(
            "data.databases.postgres.postgresAdapter.AsyncConnectionPool",
            return_value=mock_pool,
        ) as mock_cls:
            await adapter.connect()
            await adapter.connect()
        mock_cls.assert_called_once()

    async def test_should_close_pool_on_disconnect(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        adapter = PostgresAdapter(host="localhost", port=5432, database="db", user="user", schema="public")
        mock_pool = AsyncMock()
        with patch(
            "data.databases.postgres.postgresAdapter.AsyncConnectionPool",
            return_value=mock_pool,
        ):
            await adapter.connect()
        await adapter.disconnect()
        mock_pool.close.assert_called_once()
        assert adapter._pool is None

    async def test_disconnect_before_connect_is_safe(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        await PostgresAdapter().disconnect()

    def test_require_pool_raises_runtime_error_when_not_connected(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        with pytest.raises(RuntimeError, match="connect\\(\\) has not been called"):
            PostgresAdapter()._require_pool()

    def test_require_pool_returns_pool_when_connected(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        adapter = PostgresAdapter()
        mock_pool = MagicMock()
        adapter._pool = mock_pool
        assert adapter._require_pool() is mock_pool


# ---------------------------------------------------------------------------
# PostgresAdapter.find()
# ---------------------------------------------------------------------------

class TestPostgresAdapterFind:

    @pytest.fixture
    def adapter(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        a = PostgresAdapter()
        a._pool = MagicMock()
        return a

    async def test_should_return_list_of_dicts_on_success(self, adapter):
        rows = [{"audit_id": "abc-123", "tenant_id": "t-1"}]
        pool, _, _ = _make_pool_with_query(rows=rows)
        adapter._pool = pool
        result = await adapter.find("audit_events")
        assert result == [{"audit_id": "abc-123", "tenant_id": "t-1"}]

    async def test_should_return_empty_list_when_no_rows_match(self, adapter):
        pool, _, _ = _make_pool_with_query(rows=[])
        adapter._pool = pool
        assert await adapter.find("audit_events") == []

    async def test_should_include_where_clause_for_filters(self, adapter):
        pool, _, cur = _make_pool_with_query(rows=[])
        adapter._pool = pool
        await adapter.find("events", filters=[{"field": "tenant_id", "value": "t-1"}])
        sql = cur.execute.call_args.args[0]
        params = cur.execute.call_args.args[1]
        assert "WHERE" in sql
        assert '("tenant_id") IS NOT DISTINCT FROM %s' in sql
        assert params == ["t-1"]

    async def test_should_omit_where_clause_when_no_filters(self, adapter):
        pool, _, cur = _make_pool_with_query(rows=[])
        adapter._pool = pool
        await adapter.find("events")
        sql = cur.execute.call_args.args[0]
        assert "WHERE" not in sql

    async def test_should_add_order_by_asc_clause(self, adapter):
        pool, _, cur = _make_pool_with_query(rows=[])
        adapter._pool = pool
        await adapter.find("events", order_by="created_at", order_dir="ASC")
        sql = cur.execute.call_args.args[0]
        assert 'ORDER BY "created_at" ASC' in sql

    async def test_should_add_order_by_desc_clause(self, adapter):
        pool, _, cur = _make_pool_with_query(rows=[])
        adapter._pool = pool
        await adapter.find("events", order_by="created_at", order_dir="DESC")
        sql = cur.execute.call_args.args[0]
        assert 'ORDER BY "created_at" DESC' in sql

    async def test_should_normalise_invalid_order_dir_to_asc(self, adapter):
        """An attacker-controlled order_dir with SQL is normalised to ASC."""
        pool, _, cur = _make_pool_with_query(rows=[])
        adapter._pool = pool
        await adapter.find("events", order_by="ts", order_dir="INVALID; DROP TABLE--")
        sql = cur.execute.call_args.args[0]
        assert "DROP" not in sql
        assert "ASC" in sql

    async def test_should_add_limit_as_bound_parameter(self, adapter):
        pool, _, cur = _make_pool_with_query(rows=[])
        adapter._pool = pool
        await adapter.find("events", limit=50)
        sql = cur.execute.call_args.args[0]
        params = cur.execute.call_args.args[1]
        assert "LIMIT %s" in sql
        assert 50 in params

    async def test_should_add_offset_as_bound_parameter(self, adapter):
        pool, _, cur = _make_pool_with_query(rows=[])
        adapter._pool = pool
        await adapter.find("events", limit=10, offset=20)
        sql = cur.execute.call_args.args[0]
        params = cur.execute.call_args.args[1]
        assert "LIMIT %s" in sql
        assert "OFFSET %s" in sql
        assert params == [10, 20]

    async def test_should_raise_runtime_error_when_not_connected(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        with pytest.raises(RuntimeError, match="connect\\(\\) has not been called"):
            await PostgresAdapter().find("events")

    async def test_should_handle_multiple_rows(self, adapter):
        rows = [{"id": str(i)} for i in range(5)]
        pool, _, _ = _make_pool_with_query(rows=rows)
        adapter._pool = pool
        result = await adapter.find("events")
        assert len(result) == 5

    async def test_should_raise_for_negative_limit(self, adapter):
        with pytest.raises(ValueError, match="limit must be between"):
            await adapter.find("events", limit=-1)

    async def test_should_raise_for_limit_exceeding_maximum(self, adapter):
        from data.databases.postgres.postgresAdapter import _LIMIT_MAX
        with pytest.raises(ValueError, match="limit must be between"):
            await adapter.find("events", limit=_LIMIT_MAX + 1)

    async def test_should_accept_limit_at_maximum(self, adapter):
        from data.databases.postgres.postgresAdapter import _LIMIT_MAX
        pool, _, _ = _make_pool_with_query(rows=[])
        adapter._pool = pool
        await adapter.find("events", limit=_LIMIT_MAX)  # should not raise


# ---------------------------------------------------------------------------
# PostgresAdapter.count()
# ---------------------------------------------------------------------------

class TestPostgresAdapterCount:

    @pytest.fixture
    def adapter(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        a = PostgresAdapter()
        a._pool = MagicMock()
        return a

    async def test_should_return_integer_count_on_success(self, adapter):
        pool, _, _ = _make_pool_with_query(rows=[{"count": 7}])
        adapter._pool = pool
        result = await adapter.count("audit_events")
        assert result == 7

    async def test_should_include_where_clause_for_filters(self, adapter):
        pool, _, cur = _make_pool_with_query(rows=[{"count": 3}])
        adapter._pool = pool
        await adapter.count("events", filters=[{"field": "tenant_id", "value": "t-1"}])
        sql = cur.execute.call_args.args[0]
        params = cur.execute.call_args.args[1]
        assert "SELECT COUNT(*) AS count" in sql
        assert "WHERE" in sql
        assert '"tenant_id"' in sql
        assert params == ["t-1"]

    async def test_should_omit_where_clause_when_no_filters(self, adapter):
        pool, _, cur = _make_pool_with_query(rows=[{"count": 11}])
        adapter._pool = pool
        await adapter.count("events")
        sql = cur.execute.call_args.args[0]
        assert "WHERE" not in sql

    async def test_should_raise_runtime_error_when_not_connected(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        with pytest.raises(RuntimeError, match="connect\\(\\) has not been called"):
            await PostgresAdapter().count("events")


# ---------------------------------------------------------------------------
# PostgresAdapter.delete()
# ---------------------------------------------------------------------------

class TestPostgresAdapterDelete:

    @pytest.fixture
    def adapter(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        a = PostgresAdapter()
        a._pool = MagicMock()
        return a

    async def test_should_return_1_when_row_deleted(self, adapter):
        pool, _, _ = _make_pool_with_query(rowcount=1)
        adapter._pool = pool
        assert await adapter.delete("audit_events", {"audit_id": "uuid-abc"}) == 1

    async def test_should_return_0_when_row_not_found(self, adapter):
        pool, _, _ = _make_pool_with_query(rowcount=0)
        adapter._pool = pool
        assert await adapter.delete("audit_events", {"audit_id": "no-such-row"}) == 0

    async def test_should_bind_pk_value_as_parameter(self, adapter):
        pool, _, cur = _make_pool_with_query(rowcount=1)
        adapter._pool = pool
        await adapter.delete("events", {"audit_id": "uuid-xyz"})
        sql = cur.execute.call_args.args[0]
        params = cur.execute.call_args.args[1]
        assert "DELETE FROM" in sql
        assert '("audit_id") IS NOT DISTINCT FROM %s' in sql
        assert "uuid-xyz" in params

    async def test_should_raise_when_primary_key_is_empty_dict(self, adapter):
        with pytest.raises(ValueError, match="primary_key must not be empty"):
            await adapter.delete("events", {})

    async def test_should_raise_when_not_connected(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        with pytest.raises(RuntimeError):
            await PostgresAdapter().delete("events", {"id": "1"})

    async def test_should_support_composite_primary_key(self, adapter):
        pool, _, cur = _make_pool_with_query(rowcount=1)
        adapter._pool = pool
        result = await adapter.delete("events", {"tenant_id": "t-1", "seq": "42"})
        sql = cur.execute.call_args.args[0]
        params = cur.execute.call_args.args[1]
        assert '("tenant_id") IS NOT DISTINCT FROM %s' in sql
        assert '("seq") IS NOT DISTINCT FROM %s' in sql
        assert result == 1
        assert "t-1" in params
        assert "42" in params


# ---------------------------------------------------------------------------
# PostgresAdapter.update()
# ---------------------------------------------------------------------------

class TestPostgresAdapterUpdate:

    @pytest.fixture
    def adapter(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        a = PostgresAdapter()
        a._pool = MagicMock()
        return a

    async def test_should_return_1_when_row_updated(self, adapter):
        pool, _, _ = _make_pool_with_query(rowcount=1)
        adapter._pool = pool
        result = await adapter.update(
            "events", {"audit_id": "uuid-abc"}, {"status": "archived"}
        )
        assert result == 1

    async def test_should_return_0_when_row_not_found(self, adapter):
        pool, _, _ = _make_pool_with_query(rowcount=0)
        adapter._pool = pool
        result = await adapter.update(
            "events", {"audit_id": "missing"}, {"status": "archived"}
        )
        assert result == 0

    async def test_should_build_set_clause_with_bound_parameters(self, adapter):
        pool, _, cur = _make_pool_with_query(rowcount=1)
        adapter._pool = pool
        await adapter.update("events", {"audit_id": "uuid-abc"}, {"status": "active"})
        sql = cur.execute.call_args.args[0]
        assert "UPDATE" in sql
        assert "SET" in sql
        assert '"status" = %s' in sql
        assert "WHERE" in sql

    async def test_should_include_where_clause_for_primary_key(self, adapter):
        """SET values come before WHERE values in the params list."""
        pool, _, cur = _make_pool_with_query(rowcount=1)
        adapter._pool = pool
        await adapter.update("events", {"audit_id": "uuid-abc"}, {"col": "val"})
        sql = cur.execute.call_args.args[0]
        params = cur.execute.call_args.args[1]
        assert '("audit_id") IS NOT DISTINCT FROM %s' in sql
        assert params[-1] == "uuid-abc"  # PK value is last

    async def test_should_raise_when_primary_key_is_empty(self, adapter):
        with pytest.raises(ValueError, match="primary_key must not be empty"):
            await adapter.update("events", {}, {"col": "val"})

    async def test_should_raise_when_updates_is_empty(self, adapter):
        with pytest.raises(ValueError, match="updates must not be empty"):
            await adapter.update("events", {"id": "1"}, {})

    async def test_should_raise_when_not_connected(self):
        from data.databases.postgres.postgresAdapter import PostgresAdapter
        with pytest.raises(RuntimeError):
            await PostgresAdapter().update("events", {"id": "1"}, {"col": "val"})

    async def test_should_support_multiple_update_columns(self, adapter):
        pool, _, cur = _make_pool_with_query(rowcount=1)
        adapter._pool = pool
        result = await adapter.update(
            "events",
            {"audit_id": "uuid-abc"},
            {"status": "archived", "reason": "expired", "updated_by": "admin"},
        )
        sql = cur.execute.call_args.args[0]
        params = cur.execute.call_args.args[1]
        assert sql.count("%s") >= 4   # 3 SET params + 1 WHERE param
        assert result == 1
        assert "uuid-abc" in params

    async def test_update_when_updates_contain_dict_and_list_should_serialize_to_json_strings(self, adapter):
        pool, _, cur = _make_pool_with_query(rowcount=1)
        adapter._pool = pool
        await adapter.update(
            "events",
            {"audit_id": "uuid-abc"},
            {"metadata": {"reason": "ok"}, "tags": ["a", "b"]},
        )
        params = cur.execute.call_args.args[1]
        assert json.loads(params[0]) == {"reason": "ok"}
        assert json.loads(params[1]) == ["a", "b"]
        assert params[-1] == "uuid-abc"


# ---------------------------------------------------------------------------
# PostgresAdapter — psycopg error branches
# ---------------------------------------------------------------------------

def _make_conn_ctx_raising(exc):
    """Connection context whose cursor.execute raises *exc*."""
    cur = AsyncMock()
    cur.execute = AsyncMock(side_effect=exc)
    cur.fetchall = AsyncMock(return_value=[])
    cur.rowcount = 0
    cursor_ctx = MagicMock()
    cursor_ctx.__aenter__ = AsyncMock(return_value=cur)
    cursor_ctx.__aexit__ = AsyncMock(return_value=None)
    conn = MagicMock()
    conn.cursor = MagicMock(return_value=cursor_ctx)
    transaction_ctx = MagicMock()
    transaction_ctx.__aenter__ = AsyncMock(return_value=conn)
    transaction_ctx.__aexit__ = AsyncMock(return_value=None)
    conn.transaction = MagicMock(return_value=transaction_ctx)
    conn_ctx = MagicMock()
    conn_ctx.__aenter__ = AsyncMock(return_value=conn)
    conn_ctx.__aexit__ = AsyncMock(return_value=None)
    return conn_ctx


def _adapter_with_raising_pool(exc):
    from data.databases.postgres.postgresAdapter import PostgresAdapter
    pool = MagicMock()
    pool.connection = MagicMock(return_value=_make_conn_ctx_raising(exc))
    adapter = PostgresAdapter(host="localhost", database="test")
    adapter._pool = pool
    return adapter


class TestPostgresAdapterFindErrors:
    """psycopg error branches in PostgresAdapter.find()."""

    @pytest.mark.asyncio
    async def test_undefined_column_raises_value_error(self):
        import psycopg.errors
        adapter = _adapter_with_raising_pool(
            psycopg.errors.UndefinedColumn("column x does not exist")
        )
        with pytest.raises(ValueError, match="Unknown column referenced"):
            await adapter.find(table="audit_events")

    @pytest.mark.asyncio
    async def test_operational_error_raises_adapter_error(self):
        import psycopg
        from data.databaseAdapter import AdapterError
        adapter = _adapter_with_raising_pool(psycopg.OperationalError("connection refused"))
        with pytest.raises(AdapterError, match="unavailable"):
            await adapter.find(table="audit_events")

    @pytest.mark.asyncio
    async def test_database_error_raises_adapter_error(self):
        import psycopg
        from data.databaseAdapter import AdapterError
        adapter = _adapter_with_raising_pool(psycopg.DatabaseError("syntax error"))
        with pytest.raises(AdapterError, match="query failed"):
            await adapter.find(table="audit_events")


class TestPostgresAdapterCountErrors:
    """psycopg error branches in PostgresAdapter.count()."""

    @pytest.mark.asyncio
    async def test_undefined_column_raises_value_error(self):
        import psycopg.errors
        adapter = _adapter_with_raising_pool(
            psycopg.errors.UndefinedColumn("column x does not exist")
        )
        with pytest.raises(ValueError, match="Unknown column referenced"):
            await adapter.count(table="audit_events")

    @pytest.mark.asyncio
    async def test_operational_error_raises_adapter_error(self):
        import psycopg
        from data.databaseAdapter import AdapterError
        adapter = _adapter_with_raising_pool(psycopg.OperationalError("connection refused"))
        with pytest.raises(AdapterError, match="unavailable"):
            await adapter.count(table="audit_events")

    @pytest.mark.asyncio
    async def test_database_error_raises_adapter_error(self):
        import psycopg
        from data.databaseAdapter import AdapterError
        adapter = _adapter_with_raising_pool(psycopg.DatabaseError("syntax error"))
        with pytest.raises(AdapterError, match="query failed"):
            await adapter.count(table="audit_events")


class TestPostgresAdapterDeleteErrors:
    """psycopg error branches in PostgresAdapter.delete()."""

    @pytest.mark.asyncio
    async def test_operational_error_raises_adapter_error(self):
        import psycopg
        from data.databaseAdapter import AdapterError
        adapter = _adapter_with_raising_pool(psycopg.OperationalError("connection refused"))
        with pytest.raises(AdapterError, match="unavailable"):
            await adapter.delete(table="audit_events", primary_key={"id": "1"})

    @pytest.mark.asyncio
    async def test_database_error_raises_adapter_error(self):
        import psycopg
        from data.databaseAdapter import AdapterError
        adapter = _adapter_with_raising_pool(psycopg.DatabaseError("constraint violation"))
        with pytest.raises(AdapterError, match="query failed"):
            await adapter.delete(table="audit_events", primary_key={"id": "1"})


class TestPostgresAdapterUpdateErrors:
    """psycopg error branches in PostgresAdapter.update()."""

    @pytest.mark.asyncio
    async def test_operational_error_raises_adapter_error(self):
        import psycopg
        from data.databaseAdapter import AdapterError
        adapter = _adapter_with_raising_pool(psycopg.OperationalError("connection refused"))
        with pytest.raises(AdapterError, match="unavailable"):
            await adapter.update(
                table="audit_events",
                primary_key={"id": "1"},
                updates={"status": "reviewed"},
            )

    @pytest.mark.asyncio
    async def test_database_error_raises_adapter_error(self):
        import psycopg
        from data.databaseAdapter import AdapterError
        adapter = _adapter_with_raising_pool(psycopg.DatabaseError("constraint violation"))
        with pytest.raises(AdapterError, match="query failed"):
            await adapter.update(
                table="audit_events",
                primary_key={"id": "1"},
                updates={"status": "reviewed"},
            )
