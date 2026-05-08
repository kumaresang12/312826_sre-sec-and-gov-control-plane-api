import pytest
import psycopg

from data.databases.postgres.postgresAdapter import _build_search_path_options, PostgresAdapter


def test_build_search_path_options_single_and_comma():
    assert _build_search_path_options("public") == '-c search_path="public"'
    assert _build_search_path_options("one,two") == '-c search_path="one","two"'


def test_build_search_path_options_invalid_parts():
    with pytest.raises(ValueError):
        _build_search_path_options("bad;rm -rf")
    with pytest.raises(ValueError):
        _build_search_path_options(", ,")


@pytest.mark.asyncio
async def test_connect_injects_options_only_when_missing(monkeypatch):
    captured = {}

    def fake_conninfo_to_dict(dsn):
        # Simulate a DSN without explicit options
        return {"dbname": "db", "user": "u"}

    def fake_make_conninfo(**kwargs):
        # Capture kwargs passed to make_conninfo
        captured['make_conninfo_kwargs'] = kwargs.copy()
        return "made-conninfo"

    class FakePool:
        def __init__(self, conninfo, min_size, max_size, open):
            captured['pool_conninfo_arg'] = conninfo

        async def open(self):
            return None

        async def close(self):
            return None

    monkeypatch.setattr(psycopg.conninfo, "conninfo_to_dict", fake_conninfo_to_dict)
    monkeypatch.setattr(psycopg.conninfo, "make_conninfo", fake_make_conninfo)

    import data.databases.postgres.postgresAdapter as pa

    monkeypatch.setattr(pa, "AsyncConnectionPool", FakePool)

    adapter = PostgresAdapter(dsn="postgresql://x", schema="s1,s2")
    await adapter.connect()

    # ensure options was added to make_conninfo kwargs
    assert 'make_conninfo_kwargs' in captured
    assert 'options' in captured['make_conninfo_kwargs']
    assert captured['make_conninfo_kwargs']['options'] == '-c search_path="s1","s2"'

    await adapter.disconnect()


@pytest.mark.asyncio
async def test_connect_respects_existing_dsn_options(monkeypatch):
    captured = {}

    def fake_conninfo_to_dict(dsn):
        # Simulate a DSN that already has options set
        return {"dbname": "db", "options": "existing"}

    def fake_make_conninfo(**kwargs):
        captured['make_conninfo_kwargs'] = kwargs.copy()
        return "made-conninfo"

    class FakePool:
        def __init__(self, conninfo, min_size, max_size, open):
            pass

        async def open(self):
            return None

        async def close(self):
            return None

    monkeypatch.setattr(psycopg.conninfo, "conninfo_to_dict", fake_conninfo_to_dict)
    monkeypatch.setattr(psycopg.conninfo, "make_conninfo", fake_make_conninfo)

    import data.databases.postgres.postgresAdapter as pa

    monkeypatch.setattr(pa, "AsyncConnectionPool", FakePool)

    adapter = PostgresAdapter(dsn="postgresql://x", schema="s1")
    await adapter.connect()

    # options should be left as the existing value from the DSN
    assert captured['make_conninfo_kwargs']['options'] == 'existing'

    await adapter.disconnect()
