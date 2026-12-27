import os

import pytest


TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
os.environ["SECRET_KEY"] = "pytest-only-secret-key-0123456789abcdef"

if TEST_DATABASE_URL:
    configured_database_url = os.environ.get("DATABASE_URL")
    if configured_database_url and configured_database_url == TEST_DATABASE_URL:
        raise pytest.UsageError(
            "TEST_DATABASE_URL must be different from DATABASE_URL."
        )
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
    os.environ["MIGRATIONS_DATABASE_URL"] = TEST_DATABASE_URL


@pytest.fixture(scope="session")
def test_database_url():
    if not TEST_DATABASE_URL:
        pytest.skip("Set TEST_DATABASE_URL to an isolated PostgreSQL test target.")
    return TEST_DATABASE_URL


@pytest.fixture(scope="session")
def migrated_test_database(test_database_url):
    from migrate import run_migrations

    run_migrations(test_database_url)
    return test_database_url


@pytest.fixture
def client(migrated_test_database):
    from fastapi.testclient import TestClient
    from uuid import uuid4

    from backend import app

    with TestClient(
        app,
        client=(f"testclient-{uuid4().hex}", 50000),
    ) as test_client:
        yield test_client
