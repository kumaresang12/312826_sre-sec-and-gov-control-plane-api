"""
Tests for data.databaseAdapter module.

Verifies the DatabaseAdapter ABC enforces its contract: concrete subclasses
must implement all abstract methods, and the interface cannot be instantiated
on its own.
"""
import pytest
from data.databaseAdapter import DatabaseAdapter


# ---------------------------------------------------------------------------
# Helpers — minimal concrete implementations used across tests
# ---------------------------------------------------------------------------

class _FullImpl(DatabaseAdapter):
    """Fully-implemented concrete subclass — used for happy-path tests."""

    async def find(self, table, filters=None, order_by=None,
                   order_dir="ASC", limit=None, offset=None):
        return []

    async def delete(self, table, primary_key):
        return 0

    async def count(self, table, filters=None):
        return 0

    async def update(self, table, primary_key, updates):
        return 0

    async def insert(self, table, row):
        pass

    async def connect(self):
        pass

    async def disconnect(self):
        pass


class _MissingFind(DatabaseAdapter):
    """Subclass that omits find() — used to verify ABC enforcement."""

    async def delete(self, table, primary_key):
        return 0

    async def count(self, table, filters=None):
        return 0

    async def update(self, table, primary_key, updates):
        return 0

    async def insert(self, table, row):
        pass

    async def connect(self):
        pass

    async def disconnect(self):
        pass


class _MissingInsert(DatabaseAdapter):
    """Subclass that omits insert() — used to verify ABC enforcement."""

    async def find(self, table, filters=None, order_by=None,
                   order_dir="ASC", limit=None, offset=None):
        return []

    async def delete(self, table, primary_key):
        return 0

    async def count(self, table, filters=None):
        return 0

    async def update(self, table, primary_key, updates):
        return 0

    async def connect(self):
        pass

    async def disconnect(self):
        pass


class _MissingConnect(DatabaseAdapter):
    """Subclass that omits connect() — used to verify ABC enforcement."""

    async def find(self, table, filters=None, order_by=None,
                   order_dir="ASC", limit=None, offset=None):
        return []

    async def delete(self, table, primary_key):
        return 0

    async def count(self, table, filters=None):
        return 0

    async def update(self, table, primary_key, updates):
        return 0

    async def insert(self, table, row):
        pass

    async def disconnect(self):
        pass


# ---------------------------------------------------------------------------
# DatabaseAdapter (ABC contract)
# ---------------------------------------------------------------------------

class TestDatabaseAdapterABC:
    """Tests verifying the DatabaseAdapter interface contract."""

    def test_should_not_be_instantiable_directly(self):
        """DatabaseAdapter is abstract and must not be instantiated."""
        # Arrange / Act / Assert
        with pytest.raises(TypeError):
            DatabaseAdapter()  # type: ignore[abstract]

    def test_should_allow_instantiation_of_fully_implemented_subclass(self):
        """A subclass that implements all methods can be instantiated."""
        # Arrange / Act
        adapter = _FullImpl()

        # Assert
        assert isinstance(adapter, DatabaseAdapter)

    def test_should_reject_subclass_missing_find(self):
        """Subclass that does not implement find() cannot be instantiated."""
        # Arrange / Act / Assert
        with pytest.raises(TypeError):
            _MissingFind()  # type: ignore[abstract]

    def test_should_reject_subclass_missing_connect(self):
        """Subclass that does not implement connect() cannot be instantiated."""
        # Arrange / Act / Assert
        with pytest.raises(TypeError):
            _MissingConnect()  # type: ignore[abstract]

    async def test_find_signature_accepts_all_params(self):
        """
        find() must accept table, filters, order_by, order_dir, limit, offset.
        Verifies the interface signature is not unexpectedly restricted.
        """
        # Arrange
        adapter = _FullImpl()

        # Act
        result = await adapter.find(
            table="my_table",
            filters=[{"field": "col", "value": "val"}],
            order_by="ts",
            order_dir="DESC",
            limit=10,
            offset=5,
        )

        # Assert
        assert isinstance(result, list)

    async def test_delete_returns_int(self):
        """delete() must return an integer row count."""
        # Arrange
        adapter = _FullImpl()

        # Act
        result = await adapter.delete("my_table", {"id": "1"})

        # Assert
        assert isinstance(result, int)

    async def test_update_returns_int(self):
        """update() must return an integer row count."""
        # Arrange
        adapter = _FullImpl()

        # Act
        result = await adapter.update("my_table", {"id": "1"}, {"col": "val"})

        # Assert
        assert isinstance(result, int)

    async def test_count_returns_int(self):
        """count() must return an integer row count."""
        # Arrange
        adapter = _FullImpl()

        # Act
        result = await adapter.count("my_table", [{"field": "tenant_id", "value": "t-1"}])

        # Assert
        assert isinstance(result, int)

    async def test_insert_is_awaitable(self):
        """insert() must be async (awaitable) and return None."""
        # Arrange
        adapter = _FullImpl()

        # Act
        result = await adapter.insert("my_table", {"col": "val"})

        # Assert
        assert result is None

    def test_should_reject_subclass_missing_insert(self):
        """Subclass that does not implement insert() cannot be instantiated."""
        # Arrange / Act / Assert
        with pytest.raises(TypeError):
            _MissingInsert()  # type: ignore[abstract]

    async def test_connect_and_disconnect_are_awaitable(self):
        """connect() and disconnect() must be async (awaitable)."""
        # Arrange
        adapter = _FullImpl()

        # Act / Assert — no exception means they are valid coroutines
        await adapter.connect()
        await adapter.disconnect()
