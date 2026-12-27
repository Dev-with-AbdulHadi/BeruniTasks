from pathlib import Path

import psycopg
import pytest

from migrate import (
    Migration,
    MigrationChecksumError,
    MigrationLockError,
    MigrationHistoryError,
    MissingMigrationError,
    MIGRATION_LOCK_ID,
    ReorderedMigrationError,
    _validate_history_table_columns,
    apply_migrations,
    load_migrations,
    plan_migrations,
)


def make_migration(version, checksum=None):
    return Migration(
        version=version,
        path=Path(f"{version}_migration.sql"),
        checksum=checksum or f"checksum-{version}",
        sql="SELECT 1;",
    )


def test_history_separates_applied_and_pending():
    migrations = (make_migration("0001"), make_migration("0002"))

    plan = plan_migrations(migrations, [("0001", "checksum-0001")])

    assert [migration.version for migration in plan.applied] == ["0001"]
    assert [migration.version for migration in plan.pending] == ["0002"]


def test_history_rejects_applied_version_without_local_file():
    with pytest.raises(MissingMigrationError, match="missing locally"):
        plan_migrations((make_migration("0001"),), [("0002", "checksum-0002")])


def test_history_rejects_reordered_applied_versions():
    migrations = (
        make_migration("0001"),
        make_migration("0002"),
        make_migration("0003"),
    )

    with pytest.raises(ReorderedMigrationError, match="ordered prefix"):
        plan_migrations(
            migrations,
            [("0001", "checksum-0001"), ("0003", "checksum-0003")],
        )


def test_history_rejects_checksum_mismatch():
    with pytest.raises(MigrationChecksumError, match="Checksum mismatch"):
        plan_migrations(
            (make_migration("0001"),),
            [("0001", "changed-checksum")],
        )


def test_migration_files_must_be_contiguous(tmp_path):
    (tmp_path / "0001_initial.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "0003_final.sql").write_text("SELECT 3;", encoding="utf-8")

    with pytest.raises(MissingMigrationError, match="consecutively numbered"):
        load_migrations(tmp_path)


def test_task_number_constraint_is_deferred_until_transaction_end():
    sql = load_migrations()[0].sql

    assert 'UNIQUE (user_id, "UserTaskNumber")' in sql
    assert "DEFERRABLE INITIALLY DEFERRED" in sql


@pytest.mark.parametrize(
    ("is_identity", "identity_generation"),
    [("NO", None), ("YES", "BY DEFAULT")],
)
def test_history_table_requires_applied_order_identity_column(
    is_identity,
    identity_generation,
):
    valid_columns = [
        ("version", "text", "NO", "NO", None),
        ("checksum", "text", "NO", "NO", None),
        ("applied_at", "timestamp with time zone", "NO", "NO", None),
        ("applied_order", "bigint", "NO", "YES", "ALWAYS"),
    ]
    _validate_history_table_columns(valid_columns)

    invalid_identity_columns = valid_columns[:-1] + [
        ("applied_order", "bigint", "NO", is_identity, identity_generation)
    ]
    with pytest.raises(MigrationHistoryError, match="unexpected definition"):
        _validate_history_table_columns(invalid_identity_columns)


def test_failed_migration_rolls_back_ddl_and_history(
    migrated_test_database,
    tmp_path,
):
    source = load_migrations()[0]
    (tmp_path / source.path.name).write_bytes(source.path.read_bytes())
    (tmp_path / "0002_failure.sql").write_text(
        "CREATE TABLE public.migration_should_rollback (id INTEGER); "
        "SELECT 1 / 0;",
        encoding="utf-8",
    )

    with psycopg.connect(migrated_test_database, autocommit=True) as connection:
        with pytest.raises(psycopg.Error):
            apply_migrations(connection, tmp_path)
        assert connection.execute(
            "SELECT to_regclass('public.migration_should_rollback')"
        ).fetchone()[0] is None
        assert connection.execute(
            "SELECT COUNT(*) FROM public.schema_migrations WHERE version = '0002'"
        ).fetchone()[0] == 0


def test_concurrent_migration_runner_fails_fast(
    migrated_test_database,
):
    with psycopg.connect(migrated_test_database, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_ID,))
        try:
            with psycopg.connect(migrated_test_database, autocommit=True) as runner:
                with pytest.raises(MigrationLockError):
                    apply_migrations(runner, Path(__file__).parents[1] / "migrations")
        finally:
            holder.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_ID,))
