from functools import lru_cache
from typing import Generator
from urllib.parse import urlsplit

from fastapi import Request
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class DatabaseSettings(BaseSettings):
    DATABASE_URL: SecretStr
    MIGRATIONS_DATABASE_URL: SecretStr | None = None
    POOL_MIN_SIZE: int = Field(default=1, ge=1)
    POOL_MAX_SIZE: int = Field(default=10, ge=1)
    POOL_MAX_WAITING: int = Field(default=50, ge=1)
    POOL_TIMEOUT_SECONDS: float = Field(default=10, gt=0)
    CONNECT_TIMEOUT_SECONDS: int = Field(default=5, ge=1)
    POOL_MAX_LIFETIME_SECONDS: float = Field(default=1800, gt=0)
    POOL_MAX_IDLE_SECONDS: float = Field(default=300, gt=0)
    POOL_STARTUP_TIMEOUT_SECONDS: float = Field(default=10, gt=0)
    POOL_CLOSE_TIMEOUT_SECONDS: float = Field(default=10, gt=0)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @model_validator(mode="after")
    def validate_pool_sizes(self):
        if self.POOL_MIN_SIZE > self.POOL_MAX_SIZE:
            raise ValueError("POOL_MIN_SIZE cannot exceed POOL_MAX_SIZE.")
        return self


@lru_cache
def get_database_settings() -> DatabaseSettings:
    return DatabaseSettings()


def _validated_postgres_url(value: SecretStr, name: str) -> str:
    url = value.get_secret_value()
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise ValueError(f"{name} must be a valid PostgreSQL URL.") from None
    if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname:
        raise ValueError(f"{name} must be a valid PostgreSQL URL.")
    return url


def validate_migrations_database_url(url: str) -> str:
    validated = _validated_postgres_url(SecretStr(url), "MIGRATIONS_DATABASE_URL")
    hostname = urlsplit(validated).hostname or ""
    if "-pooler" in hostname.lower():
        raise ValueError("MIGRATIONS_DATABASE_URL must use a direct PostgreSQL connection.")
    return validated


def get_migrations_database_url(settings: DatabaseSettings | None = None) -> str:
    settings = settings or get_database_settings()
    if settings.MIGRATIONS_DATABASE_URL is None:
        raise ValueError("MIGRATIONS_DATABASE_URL is required to run migrations.")
    return validate_migrations_database_url(
        _validated_postgres_url(
            settings.MIGRATIONS_DATABASE_URL,
            "MIGRATIONS_DATABASE_URL",
        )
    )


def create_pool(settings: DatabaseSettings | None = None) -> ConnectionPool:
    settings = settings or get_database_settings()
    url = _validated_postgres_url(settings.DATABASE_URL, "DATABASE_URL")
    return ConnectionPool(
        conninfo=url,
        min_size=settings.POOL_MIN_SIZE,
        max_size=settings.POOL_MAX_SIZE,
        max_waiting=settings.POOL_MAX_WAITING,
        timeout=settings.POOL_TIMEOUT_SECONDS,
        kwargs={
            "connect_timeout": settings.CONNECT_TIMEOUT_SECONDS,
            "row_factory": dict_row,
        },
        max_lifetime=settings.POOL_MAX_LIFETIME_SECONDS,
        max_idle=settings.POOL_MAX_IDLE_SECONDS,
        check=ConnectionPool.check_connection,
        open=False,
        name="task-manager",
    )


def get_db(request: Request) -> Generator[Connection, None, None]:
    pool: ConnectionPool = request.app.state.db_pool
    with pool.connection() as connection:
        with connection.transaction():
            yield connection
