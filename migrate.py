import argparse
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import psycopg

from database import get_database_settings, get_migrations_database_url


MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
MIGRATION_LOCK_ID = 0x544D4752
MIGRATION_FILENAME = re.compile(r"^(?P<version>\d{4})_[a-z0-9_]+\.sql$")


class MigrationHistoryError(RuntimeError):
    pass


class MigrationLockError(RuntimeError):
    pass


class MissingMigrationError(MigrationHistoryError):
    pass


class ReorderedMigrationError(MigrationHistoryError):
    pass


class MigrationChecksumError(MigrationHistoryError):
    pass


@dataclass(frozen=True)
class Migration:
    version: str
    path: Path
    checksum: str
    sql: str


@dataclass(frozen=True)
class MigrationPlan:
    applied: tuple[Migration, ...]
    pending: tuple[Migration, ...]


def load_migrations(directory: Path = MIGRATIONS_DIR) -> tuple[Migration, ...]:
    if not directory.is_dir():
        raise MissingMigrationError("The migrations directory does not exist.")

    migrations = []
    seen_versions = set()
    for path in sorted(directory.glob("*.sql")):
        match = MIGRATION_FILENAME.fullmatch(path.name)
        if not match:
            raise ReorderedMigrationError(
                f"Invalid migration filename: {path.name}"
            )
        version = match.group("version")
        if version in seen_versions:
            raise ReorderedMigrationError(
                f"Duplicate migration version: {version}"
            )
        seen_versions.add(version)
        content = path.read_bytes()
        migrations.append(
            Migration(
                version=version,
                path=path,
                checksum=hashlib.sha256(content).hexdigest(),
                sql=content.decode("utf-8"),
            )
        )

    if not migrations:
        raise MissingMigrationError("No migration files were found.")

    versions = [migration.version for migration in migrations]
    expected_versions = [f"{number:04d}" for number in range(1, len(versions) + 1)]
    if versions != expected_versions:
        raise MissingMigrationError(
            "Migration files must be consecutively numbered starting at 0001."
        )
    return tuple(migrations)


def plan_migrations(
    migrations: Sequence[Migration],
    applied_rows: Sequence[tuple[str, str]],
) -> MigrationPlan:
    versions = [migration.version for migration in migrations]
    if len(set(versions)) != len(versions):
        raise ReorderedMigrationError("Migration versions are not unique.")
    if versions != sorted(versions):
        raise ReorderedMigrationError("Migration files are not in version order.")

    migration_by_version = {migration.version: migration for migration in migrations}
    applied_versions = [version for version, _ in applied_rows]
    missing = sorted(set(applied_versions) - set(migration_by_version))
    if missing:
        raise MissingMigrationError(
            "Applied migration files are missing locally: " + ", ".join(missing)
        )
    if len(set(applied_versions)) != len(applied_versions):
        raise ReorderedMigrationError("Migration history contains duplicate versions.")
    if applied_versions != versions[: len(applied_versions)]:
        raise ReorderedMigrationError(
            "Applied migration history is not an ordered prefix of local migrations."
        )

    for version, recorded_checksum in applied_rows:
        migration = migration_by_version[version]
        if recorded_checksum != migration.checksum:
            raise MigrationChecksumError(
                f"Checksum mismatch for applied migration {version}."
            )

    applied_count = len(applied_versions)
    return MigrationPlan(
        applied=tuple(migrations[:applied_count]),
        pending=tuple(migrations[applied_count:]),
    )


def _validate_history_table_columns(columns: Sequence[tuple]) -> None:
    expected = [
        ("version", "text", "NO", "NO", None),
        ("checksum", "text", "NO", "NO", None),
        ("applied_at", "timestamp with time zone", "NO", "NO", None),
        ("applied_order", "bigint", "NO", "YES", "ALWAYS"),
    ]
    if columns != expected:
        raise MigrationHistoryError(
            "The schema_migrations table has an unexpected definition."
        )


def _ensure_history_table(connection: psycopg.Connection) -> None:
    exists = connection.execute(
        "SELECT to_regclass('public.schema_migrations')"
    ).fetchone()[0]
    if exists is None:
        existing_relations = connection.execute(
            """
            SELECT c.relname
            FROM pg_catalog.pg_class AS c
            JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
            ORDER BY c.relname
            """
        ).fetchall()
        if existing_relations:
            names = ", ".join(row[0] for row in existing_relations)
            raise MigrationHistoryError(
                "Migration history is absent but the public schema is not empty: "
                + names
            )
        with connection.transaction():
            connection.execute(
                """
                CREATE TABLE public.schema_migrations (
                    version TEXT PRIMARY KEY,
                    checksum TEXT NOT NULL,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    applied_order BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE
                )
                """
            )

    columns = connection.execute(
        """
        SELECT column_name, data_type, is_nullable, is_identity, identity_generation
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'schema_migrations'
        ORDER BY ordinal_position
        """
    ).fetchall()
    _validate_history_table_columns(columns)

    constraints = {
        row[0]
        for row in connection.execute(
            """
            SELECT pg_get_constraintdef(oid)
            FROM pg_catalog.pg_constraint
            WHERE conrelid = 'public.schema_migrations'::regclass
            """
        ).fetchall()
    }
    if "PRIMARY KEY (version)" not in constraints or "UNIQUE (applied_order)" not in constraints:
        raise MigrationHistoryError(
            "The schema_migrations table has unexpected constraints."
        )


def apply_migrations(
    connection: psycopg.Connection,
    directory: Path = MIGRATIONS_DIR,
) -> tuple[str, ...]:
    if not connection.autocommit:
        raise ValueError("Migration connections must use autocommit mode.")

    migrations = load_migrations(directory)
    acquired = connection.execute(
        "SELECT pg_try_advisory_lock(%s)",
        (MIGRATION_LOCK_ID,),
    ).fetchone()[0]
    if not acquired:
        raise MigrationLockError(
            "Another migration process currently holds the migration lock."
        )

    try:
        _ensure_history_table(connection)
        applied_rows = connection.execute(
            """
            SELECT version, checksum
            FROM public.schema_migrations
            ORDER BY applied_order
            """
        ).fetchall()
        plan = plan_migrations(migrations, applied_rows)

        for migration in plan.pending:
            with connection.transaction():
                connection.execute(migration.sql, prepare=False)
                connection.execute(
                    """
                    INSERT INTO public.schema_migrations (version, checksum)
                    VALUES (%s, %s)
                    """,
                    (migration.version, migration.checksum),
                )
        return tuple(migration.version for migration in plan.pending)
    finally:
        released = connection.execute(
            "SELECT pg_advisory_unlock(%s)",
            (MIGRATION_LOCK_ID,),
        ).fetchone()[0]
        if not released:
            raise MigrationLockError("The migration lock could not be released.")


def run_migrations(
    database_url: str,
    directory: Path = MIGRATIONS_DIR,
) -> tuple[str, ...]:
    from database import validate_migrations_database_url

    connection_url = validate_migrations_database_url(database_url)
    with psycopg.connect(
        connection_url,
        autocommit=True,
        connect_timeout=5,
        application_name="task-manager-migrations",
    ) as connection:
        return apply_migrations(connection, directory)


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply versioned PostgreSQL migrations.")
    parser.parse_args()
    database_url = get_migrations_database_url(get_database_settings())
    applied = run_migrations(database_url)
    if applied:
        for version in applied:
            print(f"Applied migration {version}.")
    else:
        print("No pending migrations.")


if __name__ == "__main__":
    main()
