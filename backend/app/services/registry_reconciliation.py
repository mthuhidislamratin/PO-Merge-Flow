from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.config import REGISTRY_BACKUP_DIR
from app.services.registry_backup import create_registry_backup, inspect_registry_database

EXPECTED_SCHEMA_VERSION = 4
EXPECTED_IMPORTED_EVENTS_PER_PROFILE = 4
SUPPLIER_COLUMNS = (
    "id",
    "supplier_id",
    "supplier_name",
    "parser_version",
    "parser_id",
    "parser_metadata",
    "column_mappings",
    "fingerprint",
    "lifecycle_status",
    "success_count",
    "total_matches",
    "total_pdfs_processed",
    "success_rate",
    "first_seen",
    "last_seen",
    "created_at",
    "last_updated",
    "generalization_warning",
    "generalization_flagged_at",
)
VERSION_COLUMNS = ("supplier_id", "version", "created_at", "action", "snapshot")
EVENT_COLUMNS = (
    "supplier_id",
    "supplier_name",
    "matched_version",
    "confidence",
    "result",
    "occurred_at",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _logical_digest(path: Path) -> str:
    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        dump = "\n".join(connection.iterdump()).encode("utf-8")
    finally:
        connection.close()
    return hashlib.sha256(dump).hexdigest()


def _readonly_connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _verify_snapshot(path: Path, expected_sha256: str, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"{label} snapshot does not exist: {path}")
    actual_sha256 = _sha256_file(path)
    if actual_sha256 != expected_sha256:
        raise ValueError(f"{label} snapshot hash changed: expected {expected_sha256}, got {actual_sha256}.")
    inspection = inspect_registry_database(path)
    if inspection["schemaVersion"] != EXPECTED_SCHEMA_VERSION:
        raise ValueError(f"{label} snapshot does not use Python registry schema {EXPECTED_SCHEMA_VERSION}.")
    if inspection["migrationStatus"] != "current":
        raise ValueError(f"{label} snapshot has an incompatible migration state.")
    if inspection["integrityCheck"] != ["ok"] or inspection["foreignKeyViolations"]:
        raise ValueError(f"{label} snapshot failed SQLite integrity verification.")
    return {
        "path": str(path.resolve()),
        "sha256": actual_sha256,
        "inspection": inspection,
        "logicalDigest": _logical_digest(path),
    }


def _require_live_match(live_path: Path, snapshot: dict[str, Any], label: str) -> None:
    if not live_path.is_file():
        raise FileNotFoundError(f"Live {label} database does not exist: {live_path}")
    if _logical_digest(live_path) != snapshot["logicalDigest"]:
        raise ValueError(f"Live {label} database changed after the approved preview.")


def _load_profile_plan(
    source_snapshot: Path,
    profile_snapshot: Path,
    supplier_ids: list[str],
) -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    profiles_db = _readonly_connection(profile_snapshot)
    source_db = _readonly_connection(source_snapshot)
    try:
        for supplier_id in supplier_ids:
            profile = profiles_db.execute(
                "SELECT * FROM suppliers WHERE supplier_id = ?",
                (supplier_id,),
            ).fetchone()
            if profile is None:
                raise ValueError(f"Selected supplier profile was not found: {supplier_id}")
            if profile["lifecycle_status"] != "Approved":
                raise ValueError(f"Selected supplier {supplier_id} is not active and Approved.")

            fingerprint = json.loads(profile["fingerprint"])
            columns = fingerprint.get("columnNames") if isinstance(fingerprint, dict) else None
            if not isinstance(columns, list) or not columns:
                raise ValueError(f"Selected supplier {supplier_id} has no usable fingerprint columns.")

            candidate_matches = []
            for candidate in source_db.execute(
                "SELECT id, fingerprint_id, fingerprint FROM fingerprint_candidates"
            ):
                candidate_fingerprint = json.loads(candidate["fingerprint"])
                if (
                    isinstance(candidate_fingerprint, dict)
                    and candidate_fingerprint.get("columnNames") == columns
                ):
                    candidate_matches.append(candidate)
            if len(candidate_matches) != 1:
                raise ValueError(
                    f"Supplier {supplier_id} must match exactly one canonical candidate fingerprint."
                )
            candidate = candidate_matches[0]
            approved_source_queue = profiles_db.execute(
                """
                SELECT COUNT(*) FROM training_queue
                WHERE fingerprint_id = ? AND status = 'approved'
                """,
                (candidate["fingerprint_id"],),
            ).fetchone()[0]
            if approved_source_queue != 1:
                raise ValueError(
                    f"Supplier {supplier_id} does not have exactly one approved source queue record."
                )
            pending_target_queue = source_db.execute(
                """
                SELECT COUNT(*) FROM training_queue
                WHERE fingerprint_id = ? AND status = 'pending'
                """,
                (candidate["fingerprint_id"],),
            ).fetchone()[0]
            if pending_target_queue != 1:
                raise ValueError(
                    f"Candidate {candidate['fingerprint_id']} does not have exactly one pending canonical queue record."
                )
            if source_db.execute(
                "SELECT 1 FROM suppliers WHERE id = ? OR supplier_id = ?",
                (profile["id"], supplier_id),
            ).fetchone():
                raise ValueError(f"Supplier identity already exists in the canonical registry: {supplier_id}")

            versions = profiles_db.execute(
                "SELECT COUNT(*) FROM supplier_versions WHERE supplier_id = ?",
                (profile["id"],),
            ).fetchone()[0]
            if versions == 0:
                raise ValueError(f"Selected supplier {supplier_id} has no version snapshot.")
            event_count = profiles_db.execute(
                "SELECT COUNT(*) FROM recognition_events WHERE supplier_id = ?",
                (supplier_id,),
            ).fetchone()[0]
            if event_count != EXPECTED_IMPORTED_EVENTS_PER_PROFILE:
                raise ValueError(
                    f"Selected supplier {supplier_id} has {event_count} linked events; "
                    f"the approved preview expected {EXPECTED_IMPORTED_EVENTS_PER_PROFILE}."
                )

            profiles.append({
                "id": profile["id"],
                "supplierId": supplier_id,
                "supplierName": profile["supplier_name"],
                "parserVersion": profile["parser_version"],
                "lifecycleStatus": profile["lifecycle_status"],
                "columnNames": columns,
                "fingerprintId": candidate["fingerprint_id"],
                "candidateId": candidate["id"],
                "sourceQueueStatus": "approved",
                "canonicalQueueStatus": "pending",
                "versionSnapshots": versions,
                "linkedRecognitionEvents": event_count,
            })
    finally:
        profiles_db.close()
        source_db.close()
    return profiles


def preview_registry_reconciliation(
    *,
    source_live: Path,
    source_snapshot: Path,
    source_sha256: str,
    profiles_live: Path,
    profiles_snapshot: Path,
    profiles_sha256: str,
    target_live: Path,
    target_snapshot: Path,
    target_sha256: str,
    supplier_ids: list[str],
) -> dict[str, Any]:
    if len(supplier_ids) != 2 or len(set(supplier_ids)) != 2:
        raise ValueError("The approved reconciliation requires exactly two distinct supplier IDs.")

    source = _verify_snapshot(source_snapshot, source_sha256, "Canonical source")
    profiles = _verify_snapshot(profiles_snapshot, profiles_sha256, "Supplier profile source")
    target = _verify_snapshot(target_snapshot, target_sha256, "Current target")
    _require_live_match(source_live, source, "canonical source")
    _require_live_match(profiles_live, profiles, "supplier profile source")
    _require_live_match(target_live, target, "current target")

    imported_profiles = _load_profile_plan(source_snapshot, profiles_snapshot, supplier_ids)
    source_counts = source["inspection"]["tableCounts"]
    target_counts = target["inspection"]["tableCounts"]
    source_statistics = {}
    with _readonly_connection(source_snapshot) as connection:
        counters = connection.execute(
            "SELECT counters FROM registry_statistics WHERE id = 1"
        ).fetchone()
        if counters:
            source_statistics = json.loads(counters["counters"])
    predicted_event_count = source_counts["recognition_events"] + sum(
        profile["linkedRecognitionEvents"] for profile in imported_profiles
    )
    statistics_total = int(source_statistics.get("totalPdfsProcessed", 0))
    return {
        "plan": "import-selected-profiles-and-share-windows-registry",
        "sourceSnapshot": source,
        "profileSnapshot": profiles,
        "targetSnapshot": target,
        "targetPath": str(target_live.resolve()),
        "profiles": imported_profiles,
        "candidateResolution": {
            "fingerprintsToRegister": [profile["fingerprintId"] for profile in imported_profiles],
            "action": "mark matching canonical queue rows approved and remove their pending candidates",
        },
        "otherHistory": "not imported; retained in the original verified database snapshots",
        "android": "unchanged; remains device-local",
        "predictedCanonicalCounts": {
            **source_counts,
            "suppliers": source_counts["suppliers"] + len(imported_profiles),
            "supplier_versions": source_counts["supplier_versions"] + sum(
                profile["versionSnapshots"] for profile in imported_profiles
            ),
            "fingerprint_candidates": source_counts["fingerprint_candidates"] - len(imported_profiles),
            "recognition_events": predicted_event_count,
        },
        "statistics": {
            "totalPdfsProcessed": statistics_total,
            "predictedRecognitionEventRows": predicted_event_count,
            "predictedCounterEventDelta": statistics_total - predicted_event_count,
            "policy": "keep source counters unchanged; report the discrepancy",
        },
        "targetDatabaseWillBeReplaced": True,
        "targetDatabaseIsPreservedByVerifiedBackup": target_counts,
    }


def _copy_database(source: Path, destination: Path) -> None:
    if destination.exists():
        raise FileExistsError(f"Staging database already exists: {destination}")
    destination.touch(exist_ok=False)
    source_connection = _readonly_connection(source)
    destination_connection = sqlite3.connect(destination, timeout=30)
    try:
        source_connection.backup(destination_connection, pages=256, sleep=0.1)
        destination_connection.execute("PRAGMA journal_mode = DELETE")
    finally:
        destination_connection.close()
        source_connection.close()


def _import_selected_profiles(
    staging_path: Path,
    profile_snapshot: Path,
    profiles: list[dict[str, Any]],
) -> None:
    source_connection = _readonly_connection(profile_snapshot)
    target_connection = sqlite3.connect(staging_path, timeout=30)
    target_connection.row_factory = sqlite3.Row
    target_connection.execute("PRAGMA foreign_keys = ON")
    target_connection.execute("PRAGMA journal_mode = DELETE")
    try:
        target_connection.execute("BEGIN IMMEDIATE")
        for profile in profiles:
            supplier_row = source_connection.execute(
                "SELECT * FROM suppliers WHERE id = ?",
                (profile["id"],),
            ).fetchone()
            placeholders = ",".join("?" for _ in SUPPLIER_COLUMNS)
            target_connection.execute(
                f"INSERT INTO suppliers ({','.join(SUPPLIER_COLUMNS)}) VALUES ({placeholders})",
                tuple(supplier_row[column] for column in SUPPLIER_COLUMNS),
            )
            for version in source_connection.execute(
                f"SELECT {','.join(VERSION_COLUMNS)} FROM supplier_versions WHERE supplier_id = ?",
                (profile["id"],),
            ):
                target_connection.execute(
                    f"INSERT INTO supplier_versions ({','.join(VERSION_COLUMNS)}) "
                    f"VALUES ({','.join('?' for _ in VERSION_COLUMNS)})",
                    tuple(version[column] for column in VERSION_COLUMNS),
                )

            for event in source_connection.execute(
                f"SELECT {','.join(EVENT_COLUMNS)} FROM recognition_events WHERE supplier_id = ? ORDER BY id",
                (profile["supplierId"],),
            ):
                target_connection.execute(
                    f"INSERT INTO recognition_events ({','.join(EVENT_COLUMNS)}) "
                    f"VALUES ({','.join('?' for _ in EVENT_COLUMNS)})",
                    tuple(event[column] for column in EVENT_COLUMNS),
                )

            update = target_connection.execute(
                """
                UPDATE training_queue
                SET status = 'approved', supplier_name = ?
                WHERE fingerprint_id = ? AND status = 'pending'
                """,
                (profile["supplierName"], profile["fingerprintId"]),
            )
            if update.rowcount != 1:
                raise RuntimeError(
                    f"Could not resolve pending queue status for fingerprint {profile['fingerprintId']}."
                )
            delete = target_connection.execute(
                "DELETE FROM fingerprint_candidates WHERE id = ? AND fingerprint_id = ?",
                (profile["candidateId"], profile["fingerprintId"]),
            )
            if delete.rowcount != 1:
                raise RuntimeError(
                    f"Could not remove registered fingerprint candidate {profile['fingerprintId']}."
                )

        revision = target_connection.execute(
            "UPDATE registry_metadata SET value = CAST(value AS INTEGER) + 1 WHERE key = 'revision'"
        )
        if revision.rowcount != 1:
            raise RuntimeError("Could not increment the canonical registry revision.")
        target_connection.commit()
    except Exception:
        target_connection.rollback()
        raise
    finally:
        target_connection.close()
        source_connection.close()


def _preserve_sidecars(target: Path, snapshot_directory: Path) -> list[tuple[Path, Path]]:
    preserved: list[tuple[Path, Path]] = []
    for suffix in ("-wal", "-shm"):
        source = Path(f"{target}{suffix}")
        if not source.is_file():
            continue
        destination = snapshot_directory / f"previous-target{suffix}.sidecar"
        if destination.exists():
            raise FileExistsError(f"Refusing to overwrite preserved sidecar: {destination}")
        shutil.copy2(source, destination)
        if _sha256_file(source) != _sha256_file(destination):
            destination.unlink(missing_ok=True)
            raise RuntimeError(f"Could not verify preserved SQLite sidecar: {source}")
        preserved.append((source, destination))
    return preserved


def _write_json_exclusive(path: Path, document: dict[str, Any]) -> None:
    payload = (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    temporary_path = path.with_name(f"{path.name}.{uuid4().hex}.partial")
    try:
        with temporary_path.open("xb") as target:
            target.write(payload)
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _restore_target_from_backup(target_path: Path, backup_path: Path) -> None:
    restore_path = target_path.with_name(f".{target_path.name}.{uuid4().hex}.restore")
    try:
        shutil.copyfile(backup_path, restore_path)
        os.replace(restore_path, target_path)
    finally:
        restore_path.unlink(missing_ok=True)


def _unlink_preserved_sidecar(path: Path) -> bool:
    for attempt in range(10):
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False
        except PermissionError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) != 32 or attempt == 9:
                raise
            time.sleep(0.1)
    return False


def _install_staged_database(
    staging_path: Path,
    target_path: Path,
    preserved_sidecars: list[tuple[Path, Path]],
    target_backup_path: Path,
    staged_logical_digest: str,
    expected_counts: dict[str, int],
    expected_counter_delta: int,
) -> None:
    moved_sidecars: list[tuple[Path, Path]] = []
    try:
        for source, preserved in preserved_sidecars:
            if not _unlink_preserved_sidecar(source):
                continue
            moved_sidecars.append((source, preserved))
        os.replace(staging_path, target_path)
    except OSError:
        for source, preserved in moved_sidecars:
            if preserved.is_file() and not source.exists():
                shutil.copy2(preserved, source)
        raise

    try:
        inspection = inspect_registry_database(target_path)
        if inspection["integrityCheck"] != ["ok"] or inspection["foreignKeyViolations"]:
            raise RuntimeError("Installed reconciliation database failed SQLite integrity verification.")
        if any(inspection["tableCounts"][table] != count for table, count in expected_counts.items()):
            raise RuntimeError(f"Installed reconciliation database has unexpected counts: {inspection['tableCounts']}")
        if inspection["relationshipChecks"]["statisticsEventCountDelta"] != expected_counter_delta:
            raise RuntimeError("Installed reconciliation database has an unexpected counter/event discrepancy.")
        if staged_logical_digest != _logical_digest(target_path):
            raise RuntimeError("Installed database does not match the verified staging database.")
    except Exception as exc:
        try:
            _restore_target_from_backup(target_path, target_backup_path)
        except OSError as restore_error:
            raise RuntimeError(
                f"Reconciliation verification failed ({exc}); automatic restoration also failed ({restore_error}). "
                f"The verified pre-reconciliation backup is {target_backup_path}."
            ) from restore_error
        raise RuntimeError(
            f"Reconciliation verification failed; the target was restored from its verified backup: {exc}"
        ) from exc


def apply_registry_reconciliation(
    *,
    source_live: Path,
    source_snapshot: Path,
    source_sha256: str,
    profiles_live: Path,
    profiles_snapshot: Path,
    profiles_sha256: str,
    target_live: Path,
    target_snapshot: Path,
    target_sha256: str,
    supplier_ids: list[str],
    backup_directory: Path = REGISTRY_BACKUP_DIR,
) -> dict[str, Any]:
    plan = preview_registry_reconciliation(
        source_live=source_live,
        source_snapshot=source_snapshot,
        source_sha256=source_sha256,
        profiles_live=profiles_live,
        profiles_snapshot=profiles_snapshot,
        profiles_sha256=profiles_sha256,
        target_live=target_live,
        target_snapshot=target_snapshot,
        target_sha256=target_sha256,
        supplier_ids=supplier_ids,
    )

    fresh_backups = [
        create_registry_backup(path, backup_directory)
        for path in (source_live, profiles_live, target_live)
    ]
    for backup, snapshot in zip(fresh_backups, (
        source_snapshot,
        profiles_snapshot,
        target_snapshot,
    )):
        if _logical_digest(Path(backup["backupPath"])) != _logical_digest(snapshot):
            raise ValueError("A live database changed while fresh recovery backups were being created.")

    target_path = Path(target_live).resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_snapshot_directory = Path(fresh_backups[2]["manifestPath"]).parent
    target_backup_path = Path(fresh_backups[2]["backupPath"])
    preserved_sidecars = _preserve_sidecars(target_path, target_snapshot_directory)
    staging_path = target_path.with_name(f".{target_path.name}.{uuid4().hex}.staged")
    plan_path = target_snapshot_directory / "reconciliation-plan.json"
    result_path = target_snapshot_directory / "reconciliation-result.json"

    try:
        _copy_database(Path(source_snapshot), staging_path)
        _import_selected_profiles(staging_path, Path(profiles_snapshot), plan["profiles"])
        staged_inspection = inspect_registry_database(staging_path)
        staged_counts = staged_inspection["tableCounts"]
        if staged_inspection["integrityCheck"] != ["ok"] or staged_inspection["foreignKeyViolations"]:
            raise RuntimeError("Staged reconciliation database failed SQLite integrity verification.")
        expected_counts = {
            "suppliers": plan["predictedCanonicalCounts"]["suppliers"],
            "supplier_versions": plan["predictedCanonicalCounts"]["supplier_versions"],
            "fingerprint_candidates": plan["predictedCanonicalCounts"]["fingerprint_candidates"],
            "training_queue": plan["predictedCanonicalCounts"]["training_queue"],
            "recognition_events": plan["predictedCanonicalCounts"]["recognition_events"],
        }
        if any(staged_counts[table] != count for table, count in expected_counts.items()):
            raise RuntimeError(f"Staged reconciliation database has unexpected counts: {staged_counts}")
        expected_counter_delta = plan["statistics"]["predictedCounterEventDelta"]
        if staged_inspection["relationshipChecks"]["statisticsEventCountDelta"] != expected_counter_delta:
            raise RuntimeError("Staged reconciliation database has an unexpected counter/event discrepancy.")

        plan["freshRecoveryBackups"] = fresh_backups
        plan["stagedDatabaseSha256"] = _sha256_file(staging_path)
        plan["stagedDatabaseLogicalDigest"] = _logical_digest(staging_path)
        plan["stagedInspection"] = staged_inspection
        plan["preparedAtUtc"] = datetime.now(timezone.utc).isoformat()
        _write_json_exclusive(plan_path, plan)

        _install_staged_database(
            staging_path,
            target_path,
            preserved_sidecars,
            target_backup_path,
            _logical_digest(staging_path),
            expected_counts,
            expected_counter_delta,
        )
        result = {
            "status": "applied",
            "targetPath": str(target_path),
            "targetSha256": _sha256_file(target_path),
            "targetLogicalDigest": _logical_digest(target_path),
            "targetBackupPath": str(target_backup_path),
            "planPath": str(plan_path),
            "freshRecoveryBackups": fresh_backups,
            "profilesImported": plan["profiles"],
            "preservedSidecars": [
                {"path": str(path), "sha256": _sha256_file(path)}
                for _, path in preserved_sidecars
            ],
            "verification": inspect_registry_database(target_path),
            "appliedAtUtc": datetime.now(timezone.utc).isoformat(),
        }
        try:
            _write_json_exclusive(result_path, result)
        except OSError as manifest_error:
            try:
                _restore_target_from_backup(target_path, target_backup_path)
            except OSError as restore_error:
                raise RuntimeError(
                    f"Could not record the migration result ({manifest_error}) or restore the target "
                    f"({restore_error}); the verified backup is {target_backup_path}."
                ) from restore_error
            raise RuntimeError(
                f"Could not record the migration result; restored the target from {target_backup_path}."
            ) from manifest_error
        return result
    except Exception:
        staging_path.unlink(missing_ok=True)
        Path(f"{staging_path}-wal").unlink(missing_ok=True)
        Path(f"{staging_path}-shm").unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preview or apply the approved, hash-bound supplier registry reconciliation."
    )
    parser.add_argument("--source-live", type=Path, required=True)
    parser.add_argument("--source-snapshot", type=Path, required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--profiles-live", type=Path, required=True)
    parser.add_argument("--profiles-snapshot", type=Path, required=True)
    parser.add_argument("--profiles-sha256", required=True)
    parser.add_argument("--target-live", type=Path, required=True)
    parser.add_argument("--target-snapshot", type=Path, required=True)
    parser.add_argument("--target-sha256", required=True)
    parser.add_argument("--backup-directory", type=Path, default=REGISTRY_BACKUP_DIR)
    parser.add_argument("--supplier-id", action="append", required=True)
    parser.add_argument("--apply", action="store_true", help="Apply after verifying every approved snapshot hash.")
    arguments = parser.parse_args()
    try:
        action = apply_registry_reconciliation if arguments.apply else preview_registry_reconciliation
        result = action(
            source_live=arguments.source_live,
            source_snapshot=arguments.source_snapshot,
            source_sha256=arguments.source_sha256,
            profiles_live=arguments.profiles_live,
            profiles_snapshot=arguments.profiles_snapshot,
            profiles_sha256=arguments.profiles_sha256,
            target_live=arguments.target_live,
            target_snapshot=arguments.target_snapshot,
            target_sha256=arguments.target_sha256,
            supplier_ids=arguments.supplier_id,
            **(
                {"backup_directory": arguments.backup_directory}
                if arguments.apply
                else {}
            ),
        )
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        parser.exit(1, f"Registry reconciliation failed: {exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
