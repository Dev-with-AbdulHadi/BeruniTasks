import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import backend
import database
from fastapi import FastAPI
from pydantic import SecretStr


def test_pool_is_bounded_and_created_closed(monkeypatch):
    captured = {}
    fake_pool = Mock()
    real_check = database.ConnectionPool.check_connection

    class PoolFactory:
        check_connection = real_check

        def __new__(cls, **kwargs):
            captured.update(kwargs)
            return fake_pool

    monkeypatch.setattr(database, "ConnectionPool", PoolFactory)
    settings = database.DatabaseSettings(
        DATABASE_URL=SecretStr("postgresql://user:password@localhost/tasks"),
        MIGRATIONS_DATABASE_URL=SecretStr(
            "postgresql://user:password@localhost/tasks"
        ),
    )

    assert database.create_pool(settings) is fake_pool
    assert captured["min_size"] == 1
    assert captured["max_size"] == 10
    assert captured["timeout"] == 10
    assert captured["kwargs"]["connect_timeout"] == 5
    assert captured["max_lifetime"] == 1800
    assert captured["max_idle"] == 300
    assert captured["check"] is real_check
    assert captured["open"] is False


def test_migration_url_rejects_neon_pooler_host():
    settings = database.DatabaseSettings(
        DATABASE_URL=SecretStr("postgresql://user:password@localhost/tasks"),
        MIGRATIONS_DATABASE_URL=SecretStr(
            "postgresql://user:password@host-pooler.region.aws.neon.tech/tasks"
        ),
    )

    try:
        database.get_migrations_database_url(settings)
    except ValueError as error:
        assert "direct PostgreSQL connection" in str(error)
    else:
        raise AssertionError("Migrations must reject pooled connection URLs.")


def test_lifespan_closes_pool_on_normal_shutdown(monkeypatch):
    pool = Mock()
    monkeypatch.setattr(backend, "create_pool", lambda settings: pool)
    settings = Mock(
        POOL_STARTUP_TIMEOUT_SECONDS=7,
        POOL_CLOSE_TIMEOUT_SECONDS=8,
    )
    monkeypatch.setattr(backend, "get_database_settings", lambda: settings)
    app = FastAPI()

    async def run_lifespan():
        async with backend.lifespan(app):
            assert app.state.db_pool is pool

    asyncio.run(run_lifespan())

    pool.open.assert_called_once_with(wait=True, timeout=7)
    pool.close.assert_called_once_with(timeout=8)
    assert app.state.db_pool is None


def test_lifespan_closes_pool_after_startup_failure(monkeypatch):
    pool = Mock()
    pool.open.side_effect = RuntimeError("startup failure")
    monkeypatch.setattr(backend, "create_pool", lambda settings: pool)
    settings = Mock(
        POOL_STARTUP_TIMEOUT_SECONDS=7,
        POOL_CLOSE_TIMEOUT_SECONDS=8,
    )
    monkeypatch.setattr(backend, "get_database_settings", lambda: settings)
    app = FastAPI()

    async def run_lifespan():
        async with backend.lifespan(app):
            pass

    try:
        asyncio.run(run_lifespan())
    except RuntimeError as error:
        assert str(error) == "startup failure"
    else:
        raise AssertionError("Lifespan startup failure must propagate.")

    pool.close.assert_called_once_with(timeout=8)


class RecordingContext:
    def __init__(self, events, name):
        self.events = events
        self.name = name

    def __enter__(self):
        self.events.append((self.name, "enter"))
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.events.append((self.name, "exit", exc_type))
        return False


class RecordingPoolContext:
    def __init__(self, events):
        self.events = events
        self.connection = RecordingConnection(events)

    def __enter__(self):
        self.events.append(("pool", "enter"))
        return self.connection

    def __exit__(self, exc_type, exc_value, traceback):
        self.events.append(("pool", "exit", exc_type))
        return False


class RecordingConnection:
    def __init__(self, events):
        self.events = events

    def transaction(self):
        return RecordingContext(self.events, "transaction")


class RecordingPool:
    def __init__(self, events):
        self.events = events

    def connection(self):
        return RecordingPoolContext(self.events)


def test_request_transaction_commits_context_and_returns_connection():
    events = []
    pool = RecordingPool(events)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_pool=pool)))
    dependency = database.get_db(request)

    next(dependency)
    try:
        next(dependency)
    except StopIteration:
        pass

    assert events == [
        ("pool", "enter"),
        ("transaction", "enter"),
        ("transaction", "exit", None),
        ("pool", "exit", None),
    ]


def test_request_transaction_rolls_back_and_returns_connection():
    events = []
    pool = RecordingPool(events)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_pool=pool)))
    dependency = database.get_db(request)
    error = RuntimeError("request failed")

    next(dependency)
    try:
        dependency.throw(error)
    except RuntimeError as raised:
        assert raised is error
    else:
        raise AssertionError("Request failures must propagate.")

    assert events == [
        ("pool", "enter"),
        ("transaction", "enter"),
        ("transaction", "exit", RuntimeError),
        ("pool", "exit", RuntimeError),
    ]
