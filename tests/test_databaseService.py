"""
Tests for service.databaseService module.

Covers:
  - _build_adapter() : factory that reads postgres config and builds PostgresAdapter
  - DatabaseService.__init__ : adapter injection vs auto-build
  - connect() / disconnect() : lifecycle delegation to adapter
  - find()   : pass-through with all parameters forwarded correctly
  - delete() : pass-through with correct delegation and return value
  - update() : pass-through with correct delegation and return value

All DatabaseAdapter interactions are mocked — no real database is needed.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# ---------------------------------------------------------------------------
# _build_adapter
# ---------------------------------------------------------------------------

class TestBuildAdapter:
    """Tests for the _build_adapter() factory function."""

    def test_should_create_postgres_adapter_from_config_values(self):
        """
        _build_adapter() reads the 'postgres' config block and creates a
        PostgresAdapter with the corresponding constructor arguments.
        """
        # Arrange
        mock_config = {
            "postgres": {
                "dsn": None,
                "host": "db-host",
                "port": "5433",
                "database": "my_db",
                "user": "my_user",
                "password": "secret",
                "pool_min_size": "3",
                "pool_max_size": "15",
            }
        }

        with patch("service.databaseService.get_config", return_value=mock_config):
            from service.databaseService import _build_adapter
            from data.databases.postgres.postgresAdapter import PostgresAdapter

            # Act
            adapter = _build_adapter()

        # Assert
        assert isinstance(adapter, PostgresAdapter)
        assert adapter._host == "db-host"
        assert adapter._port == 5433
        assert adapter._database == "my_db"
        assert adapter._user == "my_user"
        assert adapter._password == "secret"
        assert adapter._min_size == 3
        assert adapter._max_size == 15

    def test_should_forward_dsn_to_adapter_when_configured(self):
        """
        When POSTGRES_DSN is set, _build_adapter passes it directly to the
        adapter so the DSN takes precedence over individual params.
        """
        # Arrange
        dsn = "postgresql://user:pw@host:5432/db"
        mock_config = {
            "postgres": {
                "dsn": dsn,
                "host": "localhost",
                "port": "5432",
                "database": "postgres",
                "user": "postgres",
                "password": "",
                "pool_min_size": "2",
                "pool_max_size": "10",
            }
        }

        with patch("service.databaseService.get_config", return_value=mock_config):
            from service.databaseService import _build_adapter

            # Act
            adapter = _build_adapter()

        # Assert
        assert adapter._dsn == dsn

    def test_should_use_default_values_when_postgres_key_missing_from_config(self):
        """
        If the 'postgres' key is absent (e.g. partial mock), _build_adapter
        falls back to adapter defaults gracefully via .get() with empty dict.
        """
        # Arrange
        mock_config = {}  # no 'postgres' key

        with patch("service.databaseService.get_config", return_value=mock_config):
            from service.databaseService import _build_adapter
            from data.databases.postgres.postgresAdapter import PostgresAdapter

            # Act
            adapter = _build_adapter()

        # Assert — adapter was created with defaults; no exception raised
        assert isinstance(adapter, PostgresAdapter)


# ---------------------------------------------------------------------------
# DatabaseService.__init__
# ---------------------------------------------------------------------------

class TestDatabaseServiceInit:
    """Tests for DatabaseService construction."""

    def test_should_use_injected_adapter_without_calling_build(self):
        """When an adapter is supplied, _build_adapter must not be invoked."""
        # Arrange
        mock_adapter = MagicMock()

        with patch("service.databaseService._build_adapter") as mock_build:
            from service.databaseService import DatabaseService

            # Act
            svc = DatabaseService(adapter=mock_adapter)

        # Assert
        mock_build.assert_not_called()
        assert svc._adapter is mock_adapter

    def test_should_call_build_adapter_when_no_adapter_supplied(self):
        """When adapter=None (default), _build_adapter() provides the concrete adapter."""
        # Arrange
        mock_adapter = MagicMock()

        with patch("service.databaseService._build_adapter", return_value=mock_adapter) as mock_build:
            from service.databaseService import DatabaseService

            # Act
            svc = DatabaseService()

        # Assert
        mock_build.assert_called_once()
        assert svc._adapter is mock_adapter


# ---------------------------------------------------------------------------
# DatabaseService — lifecycle
# ---------------------------------------------------------------------------

class TestDatabaseServiceLifecycle:
    """Tests for connect() and disconnect() delegation to the adapter."""

    @pytest.fixture
    def service_with_mock_adapter(self):
        from service.databaseService import DatabaseService
        mock_adapter = AsyncMock()
        return DatabaseService(adapter=mock_adapter), mock_adapter

    async def test_connect_delegates_to_adapter(self, service_with_mock_adapter):
        """connect() calls adapter.connect() exactly once."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter

        # Act
        await svc.connect()

        # Assert
        mock_adapter.connect.assert_called_once_with()

    async def test_disconnect_delegates_to_adapter(self, service_with_mock_adapter):
        """disconnect() calls adapter.disconnect() exactly once."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter

        # Act
        await svc.disconnect()

        # Assert
        mock_adapter.disconnect.assert_called_once_with()

    async def test_connect_then_disconnect_each_called_once(self, service_with_mock_adapter):
        """Full lifecycle: connect() once, disconnect() once."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter

        # Act
        await svc.connect()
        await svc.disconnect()

        # Assert
        mock_adapter.connect.assert_called_once()
        mock_adapter.disconnect.assert_called_once()


# ---------------------------------------------------------------------------
# DatabaseService.find()
# ---------------------------------------------------------------------------

class TestDatabaseServiceFind:
    """Tests for the find() pass-through method."""

    @pytest.fixture
    def service_with_mock_adapter(self):
        from service.databaseService import DatabaseService
        mock_adapter = AsyncMock()
        return DatabaseService(adapter=mock_adapter), mock_adapter

    async def test_should_delegate_all_params_to_adapter(self, service_with_mock_adapter):
        """
        find() forwards every argument to adapter.find() unchanged
        and returns whatever the adapter returns.
        """
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        expected = [{"id": "1", "tenant": "t-1"}]
        mock_adapter.find.return_value = expected

        # Act
        result = await svc.find(
            table="events",
            filters=[{"field": "tenant_id", "value": "t-1"}],
            order_by="ts",
            order_dir="DESC",
            limit=10,
            offset=5,
        )

        # Assert
        mock_adapter.find.assert_called_once_with(
            table="events",
            filters=[{"field": "tenant_id", "value": "t-1"}],
            order_by="ts",
            order_dir="DESC",
            limit=10,
            offset=5,
        )
        assert result == expected

    async def test_should_default_optional_params_as_none(self, service_with_mock_adapter):
        """Calling find() with only table passes defaults (None) to adapter."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.find.return_value = []

        # Act
        await svc.find("events")

        # Assert
        call_kwargs = mock_adapter.find.call_args.kwargs
        assert call_kwargs["table"] == "events"
        assert call_kwargs["filters"] is None
        assert call_kwargs["order_by"] is None
        assert call_kwargs["limit"] is None
        assert call_kwargs["offset"] is None

    async def test_should_return_empty_list_when_adapter_returns_empty_results(
        self, service_with_mock_adapter
    ):
        """find() propagates [] from adapter when no rows match."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.find.return_value = []

        # Act
        result = await svc.find("events")

        # Assert
        assert result == []

    async def test_should_propagate_adapter_exceptions(self, service_with_mock_adapter):
        """Exceptions raised by the adapter bubble up to the caller unchanged."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.find.side_effect = RuntimeError("connection lost")

        # Act / Assert
        with pytest.raises(RuntimeError, match="connection lost"):
            await svc.find("events")


# ---------------------------------------------------------------------------
# DatabaseService.delete()
# ---------------------------------------------------------------------------

class TestDatabaseServiceDelete:
    """Tests for the delete() pass-through method."""

    @pytest.fixture
    def service_with_mock_adapter(self):
        from service.databaseService import DatabaseService
        mock_adapter = AsyncMock()
        return DatabaseService(adapter=mock_adapter), mock_adapter

    async def test_should_delegate_to_adapter_and_return_count(
        self, service_with_mock_adapter
    ):
        """delete() passes table and primary_key to adapter and returns its result."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.delete.return_value = 1

        # Act
        result = await svc.delete("events", {"audit_id": "uuid-abc"})

        # Assert
        mock_adapter.delete.assert_called_once_with(
            table="events",
            primary_key={"audit_id": "uuid-abc"},
        )
        assert result == 1

    async def test_should_return_0_when_adapter_reports_no_deletion(
        self, service_with_mock_adapter
    ):
        """delete() propagates 0 from adapter when no row was deleted."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.delete.return_value = 0

        # Act
        result = await svc.delete("events", {"audit_id": "missing-id"})

        # Assert
        assert result == 0

    async def test_should_propagate_adapter_exceptions(self, service_with_mock_adapter):
        """Errors from the adapter (e.g. pool not connected) propagate upward."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.delete.side_effect = RuntimeError("pool closed")

        # Act / Assert
        with pytest.raises(RuntimeError, match="pool closed"):
            await svc.delete("events", {"id": "1"})


# ---------------------------------------------------------------------------
# DatabaseService.count()
# ---------------------------------------------------------------------------

class TestDatabaseServiceCount:
    """Tests for the count() pass-through method."""

    @pytest.fixture
    def service_with_mock_adapter(self):
        from service.databaseService import DatabaseService
        mock_adapter = AsyncMock()
        return DatabaseService(adapter=mock_adapter), mock_adapter

    async def test_should_delegate_to_adapter_and_return_count(
        self, service_with_mock_adapter
    ):
        """count() passes table and filters to adapter and returns its result."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.count.return_value = 42

        # Act
        result = await svc.count(
            "events",
            [{"field": "tenant_id", "value": "t-1"}],
        )

        # Assert
        mock_adapter.count.assert_called_once_with(
            table="events",
            filters=[{"field": "tenant_id", "value": "t-1"}],
        )
        assert result == 42

    async def test_should_default_optional_filters_as_none(self, service_with_mock_adapter):
        """Calling count() with only table passes filters=None to adapter."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.count.return_value = 0

        # Act
        await svc.count("events")

        # Assert
        call_kwargs = mock_adapter.count.call_args.kwargs
        assert call_kwargs["table"] == "events"
        assert call_kwargs["filters"] is None

    async def test_should_wrap_value_error_as_database_service_error(
        self, service_with_mock_adapter
    ):
        """ValueError from adapter.count() is wrapped in DatabaseServiceError."""
        # Arrange
        from service.databaseService import DatabaseServiceError
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.count.side_effect = ValueError("bad filter")

        # Act / Assert
        with pytest.raises(DatabaseServiceError, match="Database count operation failed"):
            await svc.count("events")


# ---------------------------------------------------------------------------
# DatabaseService.update()
# ---------------------------------------------------------------------------

class TestDatabaseServiceUpdate:
    """Tests for the update() pass-through method."""

    @pytest.fixture
    def service_with_mock_adapter(self):
        from service.databaseService import DatabaseService
        mock_adapter = AsyncMock()
        return DatabaseService(adapter=mock_adapter), mock_adapter

    async def test_should_delegate_to_adapter_and_return_count(
        self, service_with_mock_adapter
    ):
        """update() passes table, primary_key, and updates to adapter."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.update.return_value = 1

        # Act
        result = await svc.update(
            "events",
            {"audit_id": "uuid-abc"},
            {"status": "archived"},
        )

        # Assert
        mock_adapter.update.assert_called_once_with(
            table="events",
            primary_key={"audit_id": "uuid-abc"},
            updates={"status": "archived"},
        )
        assert result == 1

    async def test_should_return_0_when_adapter_reports_no_update(
        self, service_with_mock_adapter
    ):
        """update() propagates 0 when no matching row was found."""
        # Arrange
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.update.return_value = 0

        # Act
        result = await svc.update(
            "events", {"audit_id": "missing"}, {"status": "active"}
        )

        # Assert
        assert result == 0

    async def test_should_propagate_adapter_exceptions(self, service_with_mock_adapter):
        """ValueError from the adapter is wrapped in DatabaseServiceError."""
        # Arrange
        from service.databaseService import DatabaseServiceError
        svc, mock_adapter = service_with_mock_adapter
        mock_adapter.update.side_effect = ValueError("updates must not be empty")

        # Act / Assert
        with pytest.raises(DatabaseServiceError, match="Database update operation failed"):
            await svc.update("events", {"id": "1"}, {})


# ---------------------------------------------------------------------------
# DatabaseService — AdapterError wrapping
# ---------------------------------------------------------------------------

class TestDatabaseServiceAdapterErrors:
    """AdapterError from the adapter is wrapped in DatabaseServiceError."""

    def _make_svc(self, adapter):
        from service.databaseService import DatabaseService
        return DatabaseService(adapter=adapter)

    @pytest.mark.asyncio
    async def test_find_adapter_error_raises_service_error(self):
        from service.databaseService import DatabaseServiceError
        from data.databaseAdapter import AdapterError
        adapter = MagicMock()
        adapter.find = AsyncMock(side_effect=AdapterError("pool down"))
        svc = self._make_svc(adapter)
        with pytest.raises(DatabaseServiceError, match="Database query failed"):
            await svc.find(table="audit_events")

    @pytest.mark.asyncio
    async def test_delete_adapter_error_raises_service_error(self):
        from service.databaseService import DatabaseServiceError
        from data.databaseAdapter import AdapterError
        adapter = MagicMock()
        adapter.delete = AsyncMock(side_effect=AdapterError("pool down"))
        svc = self._make_svc(adapter)
        with pytest.raises(DatabaseServiceError, match="Database delete operation failed"):
            await svc.delete(table="audit_events", primary_key={"id": "1"})

    @pytest.mark.asyncio
    async def test_update_adapter_error_raises_service_error(self):
        from service.databaseService import DatabaseServiceError
        from data.databaseAdapter import AdapterError
        adapter = MagicMock()
        adapter.update = AsyncMock(side_effect=AdapterError("pool down"))
        svc = self._make_svc(adapter)
        with pytest.raises(DatabaseServiceError, match="Database update operation failed"):
            await svc.update(
                table="audit_events",
                primary_key={"id": "1"},
                updates={"status": "reviewed"},
            )

    @pytest.mark.asyncio
    async def test_count_adapter_error_raises_service_error(self):
        from service.databaseService import DatabaseServiceError
        from data.databaseAdapter import AdapterError
        adapter = MagicMock()
        adapter.count = AsyncMock(side_effect=AdapterError("pool down"))
        svc = self._make_svc(adapter)
        with pytest.raises(DatabaseServiceError, match="Database count operation failed"):
            await svc.count(
                table="audit_events",
                filters=[{"field": "tenant_id", "value": "t-1"}],
            )
