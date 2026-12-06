from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.config import REGISTRY_BACKUP_DIR, REGISTRY_DB_PATH

EXPECTED_TABLES = (
    "suppliers",
    "supplier_versions",
    "fingerprint_candidates",
    "training_queue",
    "recognition_events",
    "registry_statistics",
    "registry_metadata",
    "schema_migrations",
)
RESTORE_INSTRUCTIONS = [
    "Close PO Merge Flow and stop the backend before restoring a database.",
    "Copy the current target database and any -wal/-shm sidecars to a separate safe location.",
    "Copy the selected standalone backup database to the exact active database path; do not overwrite until the current copy is preserved.",
    "Do not restore while SQLite is open or reuse old -wal/-shm files with the restored snapshot.",
    "Start the application and verify suppliers, versions, candidates, queue records, migrations and diagnostics before discarding the preserved copy.",
]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_metadata(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    stat = path.stat()
    return {
        "exists": True,
        "sizeBytes": stat.st_size,
        "modifiedAtUtc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        "sha256": _sha256_file(path),
    }


def _open_readonly(database_path: Path) -> sqlite3.Connection:
    if not database_path.is_file():
        raise FileNotFoundError(f"Supplier registry database does not exist: {database_path}")
    connection = sqlite3.connect(
        database_path.resolve().as_uri() + "?mode=ro",
        uri=True,
        timeout=10,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection


def _migration_versions(connection: sqlite3.Connection, tables: set[str]) -> list[int]:
    if "schema_migrations" not in tables or "version" not in _table_columns(connection, "schema_migrations"):
        return []
    return [
        int(row["version"])
        for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
    ]


def _table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {
        row["name"]
        for row in connection.execute(f'PRAGMA table_info("{table}")')
    }


def _inspect_connection(connection: sqlite3.Connection) -> dict[str, Any]:
    tables = {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    integrity = [row[0] for row in connection.execute("PRAGMA integrity_check")]
    foreign_key_violations = [
        {
            "table": row["table"],
            "rowId": row["rowid"],
            "parent": row["parent"],
            "foreignKeyIndex": row["fkid"],
        }
        for row in connection.execute("PRAGMA foreign_key_check")
    ]
    counts = {
        table: (
            int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            if table in tables
            else None
        )
        for table in EXPECTED_TABLES
    }
    columns = {table: _table_columns(connection, table) for table in tables}
    required_columns = {
        "schema_migrations": {"version"},
        "suppliers": {"id", "supplier_id", "supplier_name", "lifecycle_status"},
        "supplier_versions": {"supplier_id"},
        "fingerprint_candidates": {"id", "fingerprint_id"},
        "training_queue": {"candidate_id", "fingerprint_id", "status"},
        "recognition_events": {"supplier_id"},
        "registry_statistics": {"counters"},
    }
    missing_columns = {
        table: sorted(required - columns.get(table, set()))
        for table, required in required_columns.items()
        if table in tables and required - columns.get(table, set())
    }
    migrations = _migration_versions(connection, tables)
    migration_directory = Path(__file__).parent.parent / "migrations"
    expected_migrations = sorted(
        int(path.name.split("_", 1)[0])
        for path in migration_directory.glob("[0-9][0-9][0-9]_*.sql")
    )

    inconsistencies: list[dict[str, Any]] = []
    missing_tables = sorted(set(EXPECTED_TABLES) - tables)
    if missing_tables:
        inconsistencies.append({
            "code": "missing_registry_tables",
            "severity": "error",
            "count": len(missing_tables),
        })
    if missing_columns:
        inconsistencies.append({
            "code": "registry_table_columns_mismatch",
            "severity": "error",
            "count": sum(len(names) for names in missing_columns.values()),
        })
    if integrity != ["ok"]:
        inconsistencies.append({
            "code": "sqlite_integrity_failure",
            "severity": "error",
            "count": len(integrity),
        })
    if foreign_key_violations:
        inconsistencies.append({
            "code": "foreign_key_violations",
            "severity": "error",
            "count": len(foreign_key_violations),
        })
    missing_migrations = sorted(set(expected_migrations) - set(migrations))
    future_migrations = sorted(set(migrations) - set(expected_migrations))
    if missing_migrations:
        inconsistencies.append({
            "code": "pending_migrations",
            "severity": "error",
            "count": len(missing_migrations),
        })
    if future_migrations:
        inconsistencies.append({
            "code": "database_has_newer_migrations",
            "severity": "error",
            "count": len(future_migrations),
        })

    if (
        "suppliers" in tables
        and "supplier_versions" in tables
        and {"id"}.issubset(columns["suppliers"])
        and {"supplier_id"}.issubset(columns["supplier_versions"])
    ):
        suppliers_without_versions = int(connection.execute(
            """
            SELECT COUNT(*) FROM suppliers s
            WHERE NOT EXISTS (
                SELECT 1 FROM supplier_versions v WHERE v.supplier_id = s.id
            )
            """
        ).fetchone()[0])
        if suppliers_without_versions:
            inconsistencies.append({
                "code": "suppliers_without_version_snapshots",
                "severity": "error",
                "count": suppliers_without_versions,
            })
    else:
        suppliers_without_versions = None

    if (
        "recognition_events" in tables
        and "suppliers" in tables
        and {"supplier_id"}.issubset(columns["recognition_events"])
        and {"supplier_id"}.issubset(columns["suppliers"])
    ):
        orphan_recognition_events = int(connection.execute(
            """
            SELECT COUNT(*) FROM recognition_events e
            WHERE e.supplier_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM suppliers s WHERE s.supplier_id = e.supplier_id)
            """
        ).fetchone()[0])
        if orphan_recognition_events:
            inconsistencies.append({
                "code": "recognition_events_without_current_supplier",
                "severity": "warning",
                "count": orphan_recognition_events,
            })
    else:
        orphan_recognition_events = None

    if (
        "recognition_events" in tables
        and "registry_statistics" in tables
        and {"supplier_id"}.issubset(columns["recognition_events"])
        and {"counters"}.issubset(columns["registry_statistics"])
    ):
        statistics_row = connection.execute(
            "SELECT counters FROM registry_statistics WHERE id = 1"
        ).fetchone()
        event_count = int(connection.execute("SELECT COUNT(*) FROM recognition_events").fetchone()[0])
        try:
            counters = json.loads(statistics_row["counters"]) if statistics_row else {}
            statistics_total = int(counters.get("totalPdfsProcessed", 0))
        except (AttributeError, json.JSONDecodeError, TypeError, ValueError):
            statistics_total = None
            inconsistencies.append({
                "code": "invalid_registry_statistics",
                "severity": "error",
                "count": 1,
            })
        statistics_event_count_delta = (
            statistics_total - event_count
            if statistics_total is not None
            else None
        )
        if statistics_event_count_delta:
            inconsistencies.append({
                "code": "statistics_event_count_mismatch",
                "severity": "warning",
                "count": abs(statistics_event_count_delta),
            })
    else:
        statistics_total = None
        event_count = None
        statistics_event_count_delta = None

    if (
        "training_queue" in tables
        and "fingerprint_candidates" in tables
        and {"candidate_id", "fingerprint_id", "status"}.issubset(columns["training_queue"])
        and {"id", "fingerprint_id"}.issubset(columns["fingerprint_candidates"])
    ):
        pending_queue_without_candidate = int(connection.execute(
            """
            SELECT COUNT(*) FROM training_queue q
            WHERE q.status = 'pending'
              AND q.candidate_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM fingerprint_candidates c
                  WHERE c.id = q.candidate_id AND c.fingerprint_id = q.fingerprint_id
              )
            """
        ).fetchone()[0])
        candidates_without_queue = int(connection.execute(
            """
            SELECT COUNT(*) FROM fingerprint_candidates c
            WHERE NOT EXISTS (
                SELECT 1 FROM training_queue q
                WHERE q.candidate_id = c.id AND q.fingerprint_id = c.fingerprint_id
            )
            """
        ).fetchone()[0])
        for code, count in (
            ("pending_queue_items_without_candidates", pending_queue_without_candidate),
            ("candidates_without_queue_items", candidates_without_queue),
        ):
            if count:
                inconsistencies.append({
                    "code": code,
                    "severity": "warning",
                    "count": count,
                })
    else:
        pending_queue_without_candidate = None
        candidates_without_queue = None

    if (
        "suppliers" in tables
        and {"supplier_name", "lifecycle_status"}.issubset(columns["suppliers"])
    ):
        duplicate_names = int(connection.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT LOWER(TRIM(supplier_name))
                FROM suppliers
                GROUP BY LOWER(TRIM(supplier_name))
                HAVING COUNT(*) > 1
            )
            """
        ).fetchone()[0])
        invalid_lifecycle_statuses = int(connection.execute(
            """
            SELECT COUNT(*) FROM suppliers
            WHERE lifecycle_status NOT IN ('Draft', 'Candidate', 'Approved', 'Disabled', 'Archived')
            """
        ).fetchone()[0])
        if duplicate_names:
            inconsistencies.append({
                "code": "duplicate_supplier_names",
                "severity": "warning",
                "count": duplicate_names,
            })
        if invalid_lifecycle_statuses:
            inconsistencies.append({
                "code": "invalid_supplier_lifecycle_statuses",
                "severity": "error",
                "count": invalid_lifecycle_statuses,
            })
    else:
        duplicate_names = None
        invalid_lifecycle_statuses = None

    migration_status = (
        "uninitialized"
        if not tables
        else "newer_than_application"
        if future_migrations
        else "pending"
        if missing_migrations
        else "current"
    )
    return {
        "sqliteVersion": sqlite3.sqlite_version,
        "integrityCheck": integrity,
        "foreignKeyViolations": foreign_key_violations,
        "tableCounts": counts,
        "schemaVersion": max(migrations, default=0),
        "expectedSchemaVersion": max(expected_migrations, default=0),
        "appliedMigrations": migrations,
        "missingMigrations": missing_migrations,
        "missingRequiredColumns": missing_columns,
        "futureMigrations": future_migrations,
        "migrationStatus": migration_status,
        "relationshipChecks": {
            "suppliersWithoutVersionSnapshots": suppliers_without_versions,
            "recognitionEventsWithoutCurrentSupplier": orphan_recognition_events,
            "statisticsTotalPdfsProcessed": statistics_total,
            "recognitionEventRows": event_count,
            "statisticsEventCountDelta": statistics_event_count_delta,
            "pendingQueueItemsWithoutCandidates": pending_queue_without_candidate,
            "candidatesWithoutQueueItems": candidates_without_queue,
            "duplicateSupplierNames": duplicate_names,
            "invalidSupplierLifecycleStatuses": invalid_lifecycle_statuses,
        },
        "inconsistencies": inconsistencies,
    }


def inspect_registry_database(database_path: Path) -> dict[str, Any]:
    path = Path(database_path).expanduser().resolve()
    connection = _open_readonly(path)
    try:
        return _inspect_connection(connection)
    finally:
        connection.close()


def _normal_path(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).expanduser().resolve()))


def _backup_candidates(database_path: Path, backup_directory: Path) -> list[dict[str, Any]]:
    source_path = _normal_path(database_path)
    manifest_paths = set(backup_directory.rglob("manifest.json"))
    manifest_paths.update(backup_directory.rglob("*.manifest.json"))
    candidates: list[dict[str, Any]] = []
    for manifest_path in manifest_paths:
        try:
            document = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            candidates.append({"manifestPath": str(manifest_path), "error": str(exc)})
            continue
        if not isinstance(document, dict):
            candidates.append({
                "manifestPath": str(manifest_path),
                "error": "Backup manifest must contain a JSON object.",
            })
            continue
        entries = document.get("databases", [])
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict) or not entry.get("original_path"):
                    continue
                try:
                    same_source = _normal_path(entry["original_path"]) == source_path
                except (OSError, TypeError, ValueError):
                    continue
                if same_source:
                    backup_file = entry.get("backup_file")
                    candidates.append({
                        "manifestPath": str(manifest_path),
                        "createdAt": document.get("created_at_utc"),
                        "backupPath": entry.get("backup_path"),
                        "sha256": backup_file.get("sha256") if isinstance(backup_file, dict) else None,
                    })
        source = document.get("sourceDatabase")
        backup = document.get("backupDatabase")
        if (
            isinstance(source, dict)
            and isinstance(backup, dict)
            and source.get("path")
        ):
            try:
                same_source = _normal_path(source["path"]) == source_path
            except (OSError, TypeError, ValueError):
                same_source = False
            if same_source:
                candidates.append({
                    "manifestPath": str(manifest_path),
                    "createdAt": document.get("createdAtUtc"),
                    "backupPath": str(manifest_path.parent / str(backup.get("fileName", ""))),
                    "sha256": backup.get("sha256"),
                })
    return sorted(
        candidates,
        key=lambda item: (item.get("createdAt") or "", item.get("manifestPath") or ""),
        reverse=True,
    )


def _latest_verified_backup(database_path: Path, backup_directory: Path) -> dict[str, Any]:
    if not backup_directory.is_dir():
        return {"lastSuccessfulBackup": None, "recoveryAvailable": False, "backupWarnings": []}

    warnings: list[str] = []
    for candidate in _backup_candidates(database_path, backup_directory):
        if candidate.get("error"):
            warnings.append(f"Could not read backup manifest {candidate['manifestPath']}: {candidate['error']}")
            continue
        backup_path = Path(candidate.get("backupPath") or "")
        manifest_path = Path(candidate["manifestPath"]).resolve()
        if not backup_path.is_absolute():
            backup_path = manifest_path.parent / backup_path
        backup_path = backup_path.resolve()
        if backup_path.parent != manifest_path.parent:
            warnings.append(f"Backup path in {manifest_path} is outside its snapshot directory.")
            continue
        if not backup_path.is_file():
            warnings.append(f"Backup file listed in {manifest_path} is missing.")
            continue
        try:
            actual_hash = _sha256_file(backup_path)
            expected_hash = candidate.get("sha256")
            if not expected_hash or actual_hash != expected_hash:
                warnings.append(f"Backup hash verification failed for {backup_path}.")
                continue
            verification = inspect_registry_database(backup_path)
        except (OSError, sqlite3.Error, ValueError) as exc:
            warnings.append(f"Could not verify backup {backup_path}: {exc}")
            continue
        if verification["integrityCheck"] != ["ok"] or verification["foreignKeyViolations"]:
            warnings.append(f"SQLite integrity verification failed for backup {backup_path}.")
            continue
        return {
            "lastSuccessfulBackup": {
                "createdAtUtc": candidate.get("createdAt"),
                "path": str(backup_path),
                "sha256": actual_hash,
                "verified": True,
            },
            "recoveryAvailable": True,
            "backupWarnings": warnings,
        }
    return {
        "lastSuccessfulBackup": None,
        "recoveryAvailable": False,
        "backupWarnings": warnings,
    }


def get_registry_database_diagnostics(
    database_path: Path = REGISTRY_DB_PATH,
    backup_directory: Path = REGISTRY_BACKUP_DIR,
) -> dict[str, Any]:
    path = Path(database_path).expanduser().resolve()
    result: dict[str, Any] = {
        "databasePath": str(path),
        "connectionStatus": "missing",
        "sqliteVersion": sqlite3.sqlite_version,
        "schema": None,
        "integrity": None,
        "tableCounts": None,
        "relationshipChecks": None,
        "inconsistencies": [],
        "error": None,
    }
    if path.is_file():
        try:
            inspection = inspect_registry_database(path)
        except (OSError, sqlite3.Error) as exc:
            result.update({
                "connectionStatus": "error",
                "error": str(exc),
                "inconsistencies": [{
                    "code": "database_unavailable",
                    "severity": "error",
                    "count": 1,
                }],
            })
        else:
            result.update({
                "connectionStatus": "connected",
                "schema": {
                    "version": inspection["schemaVersion"],
                    "expectedVersion": inspection["expectedSchemaVersion"],
                    "status": inspection["migrationStatus"],
                    "appliedMigrations": inspection["appliedMigrations"],
                    "missingMigrations": inspection["missingMigrations"],
                    "futureMigrations": inspection["futureMigrations"],
                    "missingRequiredColumns": inspection["missingRequiredColumns"],
                },
                "integrity": {
                    "status": "ok" if inspection["integrityCheck"] == ["ok"] else "failed",
                    "messages": inspection["integrityCheck"],
                    "foreignKeyViolations": inspection["foreignKeyViolations"],
                },
                "tableCounts": inspection["tableCounts"],
                "relationshipChecks": inspection["relationshipChecks"],
                "inconsistencies": inspection["inconsistencies"],
            })
    backup_status = _latest_verified_backup(path, Path(backup_directory).expanduser().resolve())
    result.update(backup_status)
    if result["connectionStatus"] == "connected":
        result["status"] = "needs_attention" if result["inconsistencies"] else "healthy"
    else:
        result["status"] = "unavailable"
    return result


def create_registry_backup(
    database_path: Path = REGISTRY_DB_PATH,
    backup_directory: Path = REGISTRY_BACKUP_DIR,
) -> dict[str, Any]:
    source_path = Path(database_path).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(f"Supplier registry database does not exist: {source_path}")

    backup_root = Path(backup_directory).expanduser().resolve()
    source_files = {
        "database": _file_metadata(source_path),
        "wal": _file_metadata(Path(f"{source_path}-wal")),
        "shm": _file_metadata(Path(f"{source_path}-shm")),
    }
    source_inspection = inspect_registry_database(source_path)
    backup_root.mkdir(parents=True, exist_ok=True)
    backup_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')}-{uuid4().hex[:8]}"
    snapshot_directory = backup_root / f"snapshot-{backup_id}"
    snapshot_directory.mkdir(exist_ok=False)

    temporary_database = snapshot_directory / "supplier_registry.sqlite3.partial"
    backup_path = snapshot_directory / "supplier_registry.sqlite3"
    temporary_manifest = snapshot_directory / "manifest.json.partial"
    manifest_path = snapshot_directory / "manifest.json"
    temporary_database.open("xb").close()
    try:
        source_connection = _open_readonly(source_path)
        try:
            destination_connection = sqlite3.connect(temporary_database, timeout=30)
            try:
                source_connection.backup(destination_connection, pages=256, sleep=0.1)
            finally:
                destination_connection.close()
        finally:
            source_connection.close()

        backup_inspection = inspect_registry_database(temporary_database)
        if backup_inspection["integrityCheck"] != ["ok"] or backup_inspection["foreignKeyViolations"]:
            raise RuntimeError(f"Created backup failed SQLite verification: {backup_inspection}")

        backup_hash = _sha256_file(temporary_database)
        os.link(temporary_database, backup_path)
        temporary_database.unlink()
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        temporary_database.unlink(missing_ok=True)
        if not any(snapshot_directory.iterdir()):
            snapshot_directory.rmdir()
        raise

    manifest = {
        "createdAtUtc": datetime.now(timezone.utc).isoformat(),
        "backupMethod": "sqlite3.Connection.backup; consistent logical snapshot including committed WAL content",
        "sourceDatabase": {
            "path": str(source_path),
            "filesAtSnapshotStart": source_files,
            "inspection": source_inspection,
        },
        "backupDatabase": {
            "fileName": backup_path.name,
            "sizeBytes": backup_path.stat().st_size,
            "sha256": backup_hash,
            "verification": backup_inspection,
        },
        "restorationInstructions": RESTORE_INSTRUCTIONS,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        with temporary_manifest.open("xb") as target:
            target.write(manifest_bytes)
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary_manifest, manifest_path)
        temporary_manifest.unlink()
    except OSError:
        temporary_manifest.unlink(missing_ok=True)
        raise
    return {
        "backupPath": str(backup_path),
        "manifestPath": str(manifest_path),
        "sha256": backup_hash,
        "verification": backup_inspection,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Create and verify a local supplier registry backup.")
    parser.add_argument("--database", type=Path, default=REGISTRY_DB_PATH)
    parser.add_argument("--backup-directory", type=Path, default=REGISTRY_BACKUP_DIR)
    arguments = parser.parse_args()
    try:
        result = create_registry_backup(arguments.database, arguments.backup_directory)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        parser.exit(1, f"Registry backup failed: {exc}\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
