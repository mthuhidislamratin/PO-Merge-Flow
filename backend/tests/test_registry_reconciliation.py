import gc
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services.registry_backup import create_registry_backup, inspect_registry_database
from app.services.registry_reconciliation import (
    _logical_digest,
    _preserve_sidecars,
    apply_registry_reconciliation,
    preview_registry_reconciliation,
)
from app.services.registry_store import SQLiteRegistryRepository

MIGRATION_FILE = Path(__file__).parents[1] / "app" / "migrations" / "001_supplier_registry.sql"
SUPPLIER_V1_ID = "SUP-7d4dc5e8-81fb-430e-a1b8-9405b3fb2eeb"
SUPPLIER_V2_ID = "SUP-5cc3a255-3f18-4512-b57a-21a0dc5d919d"
FINGERPRINT_V1 = ["Article Description", "PO Qty", "UOM", "Price", "VAT Value"]
FINGERPRINT_V2 = ["Article Description", "PO Qty", "UOM", "Price"]


def _create_registry(path: Path, *, candidates=None, statistics=None) -> SQLiteRegistryRepository:
    repository = SQLiteRegistryRepository(path, MIGRATION_FILE)
    repository.save_registry({
        "suppliers": [],
        "candidates": candidates or [],
        "statistics": statistics or {},
    }, imported=True)
    return repository


def _candidate(candidate_id: str, fingerprint_id: str, columns: list[str]) -> dict:
    fingerprint = {"columnNames": columns, "suggestedName": "Sample Product"}
    return {
        "id": candidate_id,
        "fingerprintId": fingerprint_id,
        "fingerprint": fingerprint,
        "suggestedName": "Sample Product",
        "firstSeen": "2026-10-29T00:00:00+00:00",
        "lastSeen": "2026-10-29T00:00:00+00:00",
        "observations": 2,
    }


def _profile(internal_id: str, public_id: str, version: str, columns: list[str]) -> dict:
    fingerprint = {"columnNames": columns}
    mappings = {
        "article_description": "Article Description",
        "quantity": "PO Qty",
        "uom": "UOM",
        "purchase_price": "Price",
    }
    return {
        "id": internal_id,
        "supplierId": public_id,
        "supplierName": "Sample Product",
        "parserVersion": version,
        "parserId": "learned_layout",
        "parserMetadata": {"strategy": "mapped_column_geometry"},
        "columnMappings": mappings,
        "fingerprint": fingerprint,
        "lifecycleStatus": "Approved",
        "successCount": 4,
        "totalMatches": 4,
        "totalPdfsProcessed": 4,
        "successRate": 100.0,
        "firstSeen": "2026-10-29T00:00:00+00:00",
        "lastSeen": "2026-10-29T00:00:00+00:00",
        "createdAt": "2026-10-29T00:00:00+00:00",
        "lastUpdated": None,
        "versionHistory": [{
            "version": version,
            "createdAt": "2026-10-29T00:00:00+00:00",
            "action": "registered",
            "supplierName": "Sample Product",
            "lifecycleStatus": "Approved",
            "fingerprint": fingerprint,
            "columnMappings": mappings,
            "parserMetadata": {"strategy": "mapped_column_geometry"},
        }],
    }


def _seed_plan_databases(tmp_path: Path):
    source_path = tmp_path / "source.sqlite3"
    profiles_path = tmp_path / "profiles.sqlite3"
    target_path = tmp_path / "target.sqlite3"

    _create_registry(
        source_path,
        candidates=[
            _candidate("candidate-v1", "fingerprint-v1", FINGERPRINT_V1),
            _candidate("candidate-v2", "fingerprint-v2", FINGERPRINT_V2),
            _candidate("candidate-empty", "fingerprint-empty", []),
        ],
        statistics={"totalPdfsProcessed": 105},
    )
    profiles_repository = _create_registry(profiles_path)
    profiles_repository.save_registry({
        "suppliers": [
            _profile("7d4dc5e8-81fb-430e-a1b8-9405b3fb2eeb", SUPPLIER_V1_ID, "1.0", FINGERPRINT_V1),
            _profile("5cc3a255-3f18-4512-b57a-21a0dc5d919d", SUPPLIER_V2_ID, "2.0", FINGERPRINT_V2),
        ],
        "candidates": [],
        "statistics": {"totalPdfsProcessed": 8, "recognizedPdfs": 8},
    }, imported=True)
    _create_registry(target_path)

    with closing(sqlite3.connect(source_path)) as connection, connection:
        connection.executemany(
            """
            INSERT INTO recognition_events
                (supplier_id, supplier_name, matched_version, confidence, result, occurred_at)
            VALUES (NULL, NULL, NULL, 0.0, 'unknown', ?)
            """,
            [(f"2026-10-28T00:{index // 60:02}:{index % 60:02}+00:00",) for index in range(64)],
        )

    with closing(sqlite3.connect(profiles_path)) as connection, connection:
        for fingerprint_id, columns in (
            ("fingerprint-v1", FINGERPRINT_V1),
            ("fingerprint-v2", FINGERPRINT_V2),
        ):
            connection.execute(
                """
                INSERT INTO training_queue
                    (id, candidate_id, fingerprint_id, fingerprint, status, submitted_at)
                VALUES (?, NULL, ?, ?, 'approved', '2026-10-29T00:00:00+00:00')
                """,
                (
                    f"root-queue-{fingerprint_id}",
                    fingerprint_id,
                    json.dumps({"columnNames": columns}),
                ),
            )
        for supplier_id in (SUPPLIER_V1_ID, SUPPLIER_V2_ID):
            for index in range(4):
                connection.execute(
                    """
                    INSERT INTO recognition_events
                        (supplier_id, supplier_name, matched_version, confidence, result, occurred_at)
                    VALUES (?, 'Sample Product', NULL, 0.9, 'recognized', ?)
                    """,
                    (supplier_id, f"2026-10-29T00:00:0{index}+00:00"),
                )
        connection.execute(
            """
            INSERT INTO recognition_events
                (supplier_id, supplier_name, matched_version, confidence, result, occurred_at)
            VALUES (NULL, NULL, NULL, 0.0, 'unknown', '2026-10-29T00:00:10+00:00')
            """
        )

    with closing(sqlite3.connect(target_path)) as connection, connection:
        connection.execute(
            """
            INSERT INTO training_queue
                (id, candidate_id, fingerprint_id, fingerprint, status, submitted_at)
            VALUES ('old-target-queue', NULL, 'old', '{}', 'rejected', '2026-10-29T00:00:00+00:00')
            """
        )
        connection.execute(
            """
            INSERT INTO recognition_events
                (supplier_id, supplier_name, matched_version, confidence, result, occurred_at)
            VALUES (NULL, NULL, NULL, 0.0, 'unknown', '2026-10-29T00:00:00+00:00')
            """
        )

    gc.collect()
    with closing(sqlite3.connect(target_path)) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.execute("PRAGMA journal_mode = DELETE")

    backup_directory = tmp_path / "approved-snapshots"
    snapshots = [
        create_registry_backup(path, backup_directory)
        for path in (source_path, profiles_path, target_path)
    ]
    return {
        "source": source_path,
        "profiles": profiles_path,
        "target": target_path,
        "sourceSnapshot": Path(snapshots[0]["backupPath"]),
        "profilesSnapshot": Path(snapshots[1]["backupPath"]),
        "targetSnapshot": Path(snapshots[2]["backupPath"]),
        "sourceHash": snapshots[0]["sha256"],
        "profilesHash": snapshots[1]["sha256"],
        "targetHash": snapshots[2]["sha256"],
        "supplierIds": [SUPPLIER_V1_ID, SUPPLIER_V2_ID],
        "backupDirectory": tmp_path / "fresh-backups",
    }


def _preview_kwargs(databases: dict) -> dict:
    return {
        "source_live": databases["source"],
        "source_snapshot": databases["sourceSnapshot"],
        "source_sha256": databases["sourceHash"],
        "profiles_live": databases["profiles"],
        "profiles_snapshot": databases["profilesSnapshot"],
        "profiles_sha256": databases["profilesHash"],
        "target_live": databases["target"],
        "target_snapshot": databases["targetSnapshot"],
        "target_sha256": databases["targetHash"],
        "supplier_ids": databases["supplierIds"],
    }


def test_preview_is_read_only_and_resolves_profiles_by_exact_column_fingerprint(tmp_path):
    databases = _seed_plan_databases(tmp_path)
    before = {
        label: _logical_digest(databases[label])
        for label in ("source", "profiles", "target")
    }

    plan = preview_registry_reconciliation(**_preview_kwargs(databases))

    assert [profile["supplierId"] for profile in plan["profiles"]] == databases["supplierIds"]
    assert {profile["fingerprintId"] for profile in plan["profiles"]} == {
        "fingerprint-v1",
        "fingerprint-v2",
    }
    assert plan["predictedCanonicalCounts"]["suppliers"] == 2
    assert plan["predictedCanonicalCounts"]["supplier_versions"] == 2
    assert plan["predictedCanonicalCounts"]["fingerprint_candidates"] == 1
    assert plan["predictedCanonicalCounts"]["recognition_events"] == 72
    assert plan["statistics"]["predictedCounterEventDelta"] == 33
    assert {
        label: _logical_digest(databases[label])
        for label in ("source", "profiles", "target")
    } == before


def test_apply_stages_imports_verifies_and_preserves_every_original_database(tmp_path):
    databases = _seed_plan_databases(tmp_path)
    before = {
        label: _logical_digest(databases[label])
        for label in ("source", "profiles", "target")
    }

    result = apply_registry_reconciliation(
        **_preview_kwargs(databases),
        backup_directory=databases["backupDirectory"],
    )

    assert result["status"] == "applied"
    assert result["verification"]["integrityCheck"] == ["ok"]
    assert result["verification"]["tableCounts"]["suppliers"] == 2
    assert result["verification"]["tableCounts"]["supplier_versions"] == 2
    assert result["verification"]["tableCounts"]["fingerprint_candidates"] == 1
    assert result["verification"]["tableCounts"]["recognition_events"] == 72
    assert result["verification"]["relationshipChecks"]["statisticsEventCountDelta"] == 33
    assert Path(result["planPath"]).is_file()
    assert {
        label: _logical_digest(databases[label])
        for label in ("source", "profiles")
    } == {label: before[label] for label in ("source", "profiles")}

    with closing(sqlite3.connect(databases["target"])) as connection, connection:
        suppliers = connection.execute(
            "SELECT supplier_id, parser_version FROM suppliers ORDER BY supplier_id"
        ).fetchall()
        queue_statuses = dict(connection.execute(
            "SELECT fingerprint_id, status FROM training_queue"
        ))
        candidate_fingerprints = {
            row[0] for row in connection.execute("SELECT fingerprint_id FROM fingerprint_candidates")
        }
        event_count = connection.execute("SELECT COUNT(*) FROM recognition_events").fetchone()[0]
    assert {supplier_id for supplier_id, _ in suppliers} == set(databases["supplierIds"])
    assert queue_statuses["fingerprint-v1"] == "approved"
    assert queue_statuses["fingerprint-v2"] == "approved"
    assert queue_statuses["fingerprint-empty"] == "pending"
    assert candidate_fingerprints == {"fingerprint-empty"}
    assert event_count == 72

    target_backup = next(
        Path(result["targetBackupPath"]).parent.glob("supplier_registry.sqlite3")
    )
    assert inspect_registry_database(target_backup)["tableCounts"]["recognition_events"] == 1
    with closing(sqlite3.connect(target_backup)) as connection, connection:
        assert connection.execute("SELECT status FROM training_queue").fetchone()[0] == "rejected"


def test_preview_refuses_live_database_drift_without_mutating_target(tmp_path):
    databases = _seed_plan_databases(tmp_path)
    original_target_digest = _logical_digest(databases["target"])
    with closing(sqlite3.connect(databases["source"])) as connection, connection:
        connection.execute(
            "UPDATE registry_statistics SET counters = ? WHERE id = 1",
            (json.dumps({"totalPdfsProcessed": 11}),),
        )

    with pytest.raises(ValueError, match="changed after the approved preview"):
        preview_registry_reconciliation(**_preview_kwargs(databases))

    assert _logical_digest(databases["target"]) == original_target_digest


def test_existing_target_sidecars_are_copied_and_hash_verified(tmp_path):
    target_path = tmp_path / "target.sqlite3"
    target_path.write_bytes(b"registry")
    wal_path = Path(f"{target_path}-wal")
    shm_path = Path(f"{target_path}-shm")
    wal_path.write_bytes(b"wal contents")
    shm_path.write_bytes(b"shm contents")
    backup_directory = tmp_path / "backups"
    backup_directory.mkdir()

    preserved = _preserve_sidecars(target_path, backup_directory)

    assert [source for source, _ in preserved] == [wal_path, shm_path]
    assert [copy.read_bytes() for _, copy in preserved] == [b"wal contents", b"shm contents"]
