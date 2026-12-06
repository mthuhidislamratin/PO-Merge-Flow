import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from app.services.registry_backup import (
    create_registry_backup,
    get_registry_database_diagnostics,
    inspect_registry_database,
)
from app.services.registry_store import SQLiteRegistryRepository

MIGRATION_FILE = Path(__file__).parents[1] / "app" / "migrations" / "001_supplier_registry.sql"
ANDROID_MIGRATION_FILE = (
    Path(__file__).parents[2]
    / "frontend"
    / "src-tauri"
    / "migrations"
    / "001_supplier_registry.sql"
)


def _create_registry(database_path: Path) -> SQLiteRegistryRepository:
    repository = SQLiteRegistryRepository(database_path, MIGRATION_FILE)
    repository.save_registry(
        {"suppliers": [], "candidates": [], "statistics": {}},
        imported=True,
    )
    return repository


def test_backup_includes_committed_wal_data_and_is_detected_as_recoverable(tmp_path):
    database_path = tmp_path / "supplier_registry.sqlite3"
    _create_registry(database_path)
    writer = sqlite3.connect(database_path)
    try:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.execute(
            """
            INSERT INTO recognition_events
                (supplier_id, supplier_name, matched_version, confidence, result, occurred_at)
            VALUES (NULL, 'Local test supplier', NULL, 0.0, 'unknown', '2026-12-02T00:00:00+00:00')
            """
        )
        writer.commit()

        backup_directory = tmp_path / "backups"
        result = create_registry_backup(database_path, backup_directory)

        backup_path = Path(result["backupPath"])
        manifest_path = Path(result["manifestPath"])
        assert backup_path.is_file()
        assert result["verification"]["integrityCheck"] == ["ok"]
        assert result["verification"]["foreignKeyViolations"] == []
        assert result["verification"]["tableCounts"]["recognition_events"] == 1
        assert json.loads(manifest_path.read_text(encoding="utf-8"))["sourceDatabase"]["path"] == str(database_path.resolve())

        diagnostics = get_registry_database_diagnostics(database_path, backup_directory)
        assert diagnostics["connectionStatus"] == "connected"
        assert diagnostics["schema"]["status"] == "current"
        assert diagnostics["recoveryAvailable"] is True
        assert diagnostics["lastSuccessfulBackup"]["sha256"] == result["sha256"]
        restored_path = tmp_path / "restored.sqlite3"
        shutil.copyfile(backup_path, restored_path)
        assert inspect_registry_database(restored_path)["tableCounts"]["recognition_events"] == 1
    finally:
        writer.close()


def test_backup_does_not_overwrite_prior_snapshots(tmp_path):
    database_path = tmp_path / "supplier_registry.sqlite3"
    _create_registry(database_path)
    backup_directory = tmp_path / "backups"

    first = create_registry_backup(database_path, backup_directory)
    first_hash = first["sha256"]
    first_path = Path(first["backupPath"])
    first_hash_after_creation = hashlib.sha256(first_path.read_bytes()).hexdigest()
    second = create_registry_backup(database_path, backup_directory)

    assert first["backupPath"] != second["backupPath"]
    assert first_path.is_file()
    assert first_hash_after_creation == first_hash
    assert len(list(backup_directory.glob("snapshot-*/manifest.json"))) == 2


def test_backup_and_diagnostics_do_not_initialize_missing_database(tmp_path):
    database_path = tmp_path / "missing.sqlite3"

    with pytest.raises(FileNotFoundError, match="does not exist"):
        create_registry_backup(database_path, tmp_path / "backups")

    diagnostics = get_registry_database_diagnostics(database_path, tmp_path / "backups")

    assert diagnostics["connectionStatus"] == "missing"
    assert diagnostics["recoveryAvailable"] is False
    assert not database_path.exists()


def test_diagnostics_reports_relationship_warnings_without_repairing_them(tmp_path):
    database_path = tmp_path / "supplier_registry.sqlite3"
    _create_registry(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE registry_statistics SET counters = ? WHERE id = 1",
            (json.dumps({"totalPdfsProcessed": 2}),),
        )
        connection.execute(
            """
            INSERT INTO recognition_events
                (supplier_id, supplier_name, matched_version, confidence, result, occurred_at)
            VALUES ('SUP-missing', 'Deleted supplier', NULL, 0.0, 'unknown', '2026-12-02T00:00:00+00:00')
            """
        )
        connection.execute(
            """
            INSERT INTO training_queue
                (id, candidate_id, fingerprint_id, fingerprint, status, submitted_at)
            VALUES ('queue-orphan', 'candidate-missing', 'fingerprint-missing', '{}', 'pending', '2026-12-02T00:00:00+00:00')
            """
        )

    diagnostics = get_registry_database_diagnostics(database_path, tmp_path / "backups")
    codes = {item["code"]: item["count"] for item in diagnostics["inconsistencies"]}

    assert diagnostics["status"] == "needs_attention"
    assert diagnostics["integrity"]["status"] == "ok"
    assert codes["recognition_events_without_current_supplier"] == 1
    assert codes["statistics_event_count_mismatch"] == 1
    assert codes["pending_queue_items_without_candidates"] == 1
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM recognition_events").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM training_queue").fetchone()[0] == 1


def test_diagnostics_reports_android_schema_without_crashing_or_mutating_it(tmp_path):
    database_path = tmp_path / "android-registry.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(ANDROID_MIGRATION_FILE.read_text(encoding="utf-8"))
        connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (1, '2026-12-02T00:00:00Z')"
        )

    diagnostics = get_registry_database_diagnostics(database_path, tmp_path / "backups")

    assert diagnostics["status"] == "needs_attention"
    assert diagnostics["integrity"]["status"] == "ok"
    assert diagnostics["schema"]["status"] == "pending"
    assert any("supplier_name" in missing for missing in diagnostics["schema"]["missingRequiredColumns"].get("suppliers", []))
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 1
