# Task Manager

## PostgreSQL configuration

Copy `.env.example` to `.env` and replace its placeholders. Keep `.env` out of version control.

- `DATABASE_URL` is used by the application connection pool. For Neon, use the pooled connection string.
- `MIGRATIONS_DATABASE_URL` is used only by the migration runner and must be a direct, non-pooled PostgreSQL connection.
- `SECRET_KEY` signs JWTs and must be a strong private value.

The application pool defaults to 1–10 connections per worker. `POOL_MAX_WAITING=50` limits how many callers can wait in the queue for a connection; if all 50 waiting slots are occupied, the pool rejects another checkout with `TooManyRequests`. A caller already waiting can receive `PoolTimeout` when `POOL_TIMEOUT_SECONDS` (10 seconds by default) expires. The pool also defaults to a 5-second connection timeout, a 30-minute maximum connection lifetime, and a 5-minute maximum idle time.

Account for all application workers when choosing the maximum pool size.

## Migrations

Install runtime dependencies, then run migrations explicitly:

```powershell
python -m pip install -r requirements.txt
python migrate.py
```

Migrations are versioned SQL files in `migrations/`. The runner applies each file and its history record in one transaction, serializes concurrent runners with a PostgreSQL advisory lock, and refuses missing, reordered, or checksum-changed migration history. It does not import SQLite data.

## Tests

Install test dependencies and set `TEST_DATABASE_URL` to a direct, isolated, disposable PostgreSQL database or a dedicated Neon development branch before running database tests:

```powershell
python -m pip install -r requirements-dev.txt
$env:TEST_DATABASE_URL = "postgresql://..."
python -m pytest
```

Tests do not fall back to `DATABASE_URL`. Do not point `TEST_DATABASE_URL` at production. Migration and integration tests create and modify objects and rows only in the explicitly configured test target.
