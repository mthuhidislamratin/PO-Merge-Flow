from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5


def stable_supplier_id(internal_id: str, current_supplier_id: str | None = None) -> str:
    value = current_supplier_id or ""
    if value.startswith("SUP-"):
        value = value[4:]
    try:
        supplier_uuid = UUID(value)
    except (ValueError, AttributeError):
        try:
            supplier_uuid = UUID(internal_id)
        except (ValueError, AttributeError):
            supplier_uuid = uuid5(NAMESPACE_URL, f"po-mergeflow:supplier:{internal_id}")
    return f"SUP-{supplier_uuid}"


class RegistryRepository(Protocol):
    def load_registry(self) -> dict[str, Any]: ...

    def save_registry(
        self,
        registry: dict[str, Any],
        *,
        imported: bool = False,
        expected_revision: int | None = None,
        queue_status_updates: list[dict[str, Any]] | None = None,
        recognition_event: dict[str, Any] | None = None,
    ) -> None: ...

    def legacy_imported(self) -> bool: ...

    def record_recognition(
        self,
        supplier_id: str | None,
        supplier_name: str | None,
        version: str | None,
        confidence: float,
        result: str,
        occurred_at: str,
    ) -> None: ...

    def set_queue_status(
        self,
        candidate_id: str,
        status: str,
        *,
        supplier_name: str | None = None,
        fingerprint: dict[str, Any] | None = None,
        note: str | None = None,
    ) -> None: ...

    def list_training_queue(self, status: str | None = None) -> list[dict[str, Any]]: ...

    def list_analytics(self, limit: int = 100) -> list[dict[str, Any]]: ...

    def analytics_summary(self) -> dict[str, Any]: ...

    def version_analytics(self, supplier_id: str) -> dict[str, dict[str, Any]]: ...

    def delete_supplier(self, supplier_id: str) -> None: ...


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class RegistryWriteConflict(RuntimeError):
    pass


class SQLiteRegistryRepository:
    def __init__(self, path: Path, migration_path: Path):
        self.path = path
        self.migration_path = migration_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _migrate(self) -> None:
        migrations = sorted(self.migration_path.parent.glob("[0-9][0-9][0-9]_*.sql"))
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                )
                """
            )
            for migration_path in migrations:
                version = int(migration_path.name.split("_", 1)[0])
                exists = connection.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = ?",
                    (version,),
                ).fetchone()
                if exists:
                    continue
                if version == 4:
                    self._migrate_supplier_ids(connection)
                connection.executescript(migration_path.read_text(encoding="utf-8"))
                connection.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (version, datetime.now(timezone.utc).isoformat()),
                )

    @staticmethod
    def _migrate_supplier_ids(connection: sqlite3.Connection) -> None:
        suppliers = connection.execute(
            "SELECT id, supplier_id FROM suppliers"
        ).fetchall()
        identity_map: dict[str, str] = {}
        for supplier in suppliers:
            public_id = stable_supplier_id(supplier["id"], supplier["supplier_id"])
            identity_map[supplier["id"]] = public_id
            connection.execute(
                "UPDATE suppliers SET supplier_id = ? WHERE id = ?",
                (public_id, supplier["id"]),
            )
        for internal_id, public_id in identity_map.items():
            connection.execute(
                "UPDATE recognition_events SET supplier_id = ? WHERE supplier_id = ?",
                (public_id, internal_id),
            )

    def legacy_imported(self) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM registry_metadata WHERE key = 'legacy_imported'"
            ).fetchone()
        return bool(row and row["value"] == "1")

    def load_registry(self) -> dict[str, Any]:
        with self._connect() as connection:
            suppliers = connection.execute(
                "SELECT * FROM suppliers ORDER BY supplier_name COLLATE NOCASE"
            ).fetchall()
            candidates = connection.execute(
                "SELECT * FROM fingerprint_candidates ORDER BY last_seen DESC"
            ).fetchall()
            versions = connection.execute(
                "SELECT supplier_id, snapshot FROM supplier_versions ORDER BY created_at, version"
            ).fetchall()
            statistics = connection.execute(
                "SELECT counters FROM registry_statistics WHERE id = 1"
            ).fetchone()
            revision = connection.execute(
                "SELECT value FROM registry_metadata WHERE key = 'revision'"
            ).fetchone()

        versions_by_supplier: dict[str, list[dict[str, Any]]] = {}
        for row in versions:
            versions_by_supplier.setdefault(row["supplier_id"], []).append(json.loads(row["snapshot"]))

        supplier_records = []
        for row in suppliers:
            supplier_records.append({
                "id": row["id"],
                "supplierId": row["supplier_id"],
                "supplier_id": row["supplier_id"],
                "supplierName": row["supplier_name"],
                "parserVersion": row["parser_version"],
                "parserId": row["parser_id"],
                "parserMetadata": json.loads(row["parser_metadata"]),
                "columnMappings": json.loads(row["column_mappings"]),
                "fingerprint": json.loads(row["fingerprint"]),
                "lifecycleStatus": row["lifecycle_status"],
                "enabled": row["lifecycle_status"] == "Approved",
                "successCount": row["success_count"],
                "totalMatches": row["total_matches"],
                "totalPdfsProcessed": row["total_pdfs_processed"],
                "successRate": row["success_rate"],
                "firstSeen": row["first_seen"],
                "lastSeen": row["last_seen"],
                "createdAt": row["created_at"],
                "lastUpdated": row["last_updated"],
                "generalizationWarning": row["generalization_warning"],
                "generalizationFlaggedAt": row["generalization_flagged_at"],
                "versionHistory": versions_by_supplier.get(row["id"], []),
            })

        return {
            "schema_version": 3,
            "suppliers": supplier_records,
            "candidates": [{
                "id": row["id"],
                "fingerprintId": row["fingerprint_id"],
                "fingerprint": json.loads(row["fingerprint"]),
                "suggestedName": row["suggested_name"],
                "firstSeen": row["first_seen"],
                "lastSeen": row["last_seen"],
                "observations": row["observations"],
            } for row in candidates],
            "statistics": json.loads(statistics["counters"]) if statistics else {},
            "revision": int(revision["value"]) if revision else 0,
        }

    def save_registry(
        self,
        registry: dict[str, Any],
        *,
        imported: bool = False,
        expected_revision: int | None = None,
        queue_status_updates: list[dict[str, Any]] | None = None,
        recognition_event: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        supplier_ids: list[str] = []
        candidate_ids: list[str] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if expected_revision is not None:
                revision_row = connection.execute(
                    "SELECT value FROM registry_metadata WHERE key = 'revision'"
                ).fetchone()
                current_revision = int(revision_row["value"]) if revision_row else 0
                if current_revision != expected_revision:
                    raise RegistryWriteConflict(
                        "The supplier registry changed during this operation. Refresh and retry."
                    )

            for supplier in registry["suppliers"]:
                supplier_id = supplier["id"]
                supplier_ids.append(supplier_id)
                status = supplier.get("lifecycleStatus")
                if status not in {"Draft", "Candidate", "Approved", "Disabled", "Archived"}:
                    status = "Approved" if supplier.get("enabled", True) else "Disabled"
                connection.execute(
                    """
                    INSERT INTO suppliers (
                        id, supplier_id, supplier_name, parser_version, parser_id,
                        parser_metadata, column_mappings, fingerprint, lifecycle_status,
                        success_count, total_matches, total_pdfs_processed, success_rate,
                        first_seen, last_seen, created_at, last_updated
                        , generalization_warning, generalization_flagged_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        supplier_id=excluded.supplier_id,
                        supplier_name=excluded.supplier_name,
                        parser_version=excluded.parser_version,
                        parser_id=excluded.parser_id,
                        parser_metadata=excluded.parser_metadata,
                        column_mappings=excluded.column_mappings,
                        fingerprint=excluded.fingerprint,
                        lifecycle_status=excluded.lifecycle_status,
                        success_count=excluded.success_count,
                        total_matches=excluded.total_matches,
                        total_pdfs_processed=excluded.total_pdfs_processed,
                        success_rate=excluded.success_rate,
                        first_seen=excluded.first_seen,
                        last_seen=excluded.last_seen,
                        created_at=excluded.created_at,
                        last_updated=excluded.last_updated,
                        generalization_warning=excluded.generalization_warning,
                        generalization_flagged_at=excluded.generalization_flagged_at
                    """,
                    (
                        supplier_id,
                        supplier.get("supplierId", ""),
                        supplier.get("supplierName", ""),
                        supplier.get("parserVersion", "1.0"),
                        supplier.get("parserId", "learned_layout"),
                        _json(supplier.get("parserMetadata", {})),
                        _json(supplier.get("columnMappings", {})),
                        _json(supplier.get("fingerprint", {})),
                        status,
                        int(supplier.get("successCount", 0)),
                        int(supplier.get("totalMatches", 0)),
                        int(supplier.get("totalPdfsProcessed", 0)),
                        supplier.get("successRate"),
                        supplier.get("firstSeen", now),
                        supplier.get("lastSeen", now),
                        supplier.get("createdAt", now),
                        supplier.get("lastUpdated"),
                        supplier.get("generalizationWarning"),
                        supplier.get("generalizationFlaggedAt"),
                    ),
                )
                connection.execute("DELETE FROM supplier_versions WHERE supplier_id = ?", (supplier_id,))
                for version in supplier.get("versionHistory", []):
                    connection.execute(
                        """
                        INSERT INTO supplier_versions (supplier_id, version, created_at, action, snapshot)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            supplier_id,
                            str(version["version"]),
                            version.get("createdAt", now),
                            version.get("action", "updated"),
                            _json(version),
                        ),
                    )

            if supplier_ids:
                placeholders = ",".join("?" for _ in supplier_ids)
                connection.execute(f"DELETE FROM suppliers WHERE id NOT IN ({placeholders})", supplier_ids)
            else:
                connection.execute("DELETE FROM suppliers")

            for candidate in registry["candidates"]:
                candidate_ids.append(candidate["id"])
                connection.execute(
                    """
                    INSERT INTO fingerprint_candidates
                        (id, fingerprint_id, fingerprint, suggested_name, first_seen, last_seen, observations)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        fingerprint_id=excluded.fingerprint_id,
                        fingerprint=excluded.fingerprint,
                        suggested_name=excluded.suggested_name,
                        first_seen=excluded.first_seen,
                        last_seen=excluded.last_seen,
                        observations=excluded.observations
                    """,
                    (
                        candidate["id"],
                        candidate["fingerprintId"],
                        _json(candidate["fingerprint"]),
                        candidate.get("suggestedName"),
                        candidate.get("firstSeen", now),
                        candidate.get("lastSeen", now),
                        int(candidate.get("observations", 1)),
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO training_queue
                        (id, candidate_id, fingerprint_id, supplier_name, fingerprint, status, submitted_at)
                    VALUES (?, ?, ?, ?, ?, 'pending', ?)
                    ON CONFLICT(id) DO UPDATE SET
                        supplier_name=excluded.supplier_name,
                        fingerprint=excluded.fingerprint
                    """,
                    (
                        candidate["id"],
                        candidate["id"],
                        candidate["fingerprintId"],
                        candidate.get("suggestedName"),
                        _json(candidate["fingerprint"]),
                        candidate.get("firstSeen", now),
                    ),
                )

            if candidate_ids:
                placeholders = ",".join("?" for _ in candidate_ids)
                connection.execute(
                    f"DELETE FROM fingerprint_candidates WHERE id NOT IN ({placeholders})",
                    candidate_ids,
                )
            else:
                connection.execute("DELETE FROM fingerprint_candidates")

            for update in queue_status_updates or []:
                status = update["status"]
                if status not in {"pending", "approved", "rejected"}:
                    raise ValueError(f"Unsupported training queue status: {status}.")
                cursor = connection.execute(
                    """
                    UPDATE training_queue
                    SET status=?, supplier_name=COALESCE(?, supplier_name),
                        fingerprint=COALESCE(?, fingerprint), reviewed_at=?, review_note=?
                    WHERE id=?
                    """,
                    (
                        status,
                        update.get("supplier_name"),
                        _json(update["fingerprint"]) if update.get("fingerprint") is not None else None,
                        now,
                        update.get("note"),
                        update["candidate_id"],
                    ),
                )
                if cursor.rowcount != 1:
                    raise ValueError("Training queue item was not found.")

            if recognition_event is not None:
                connection.execute(
                    """
                    INSERT INTO recognition_events
                        (supplier_id, supplier_name, matched_version, confidence, result, occurred_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        recognition_event.get("supplier_id"),
                        recognition_event.get("supplier_name"),
                        recognition_event.get("version"),
                        recognition_event.get("confidence", 0),
                        recognition_event["result"],
                        recognition_event["occurred_at"],
                    ),
                )

            connection.execute(
                """
                INSERT INTO registry_statistics (id, counters) VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET counters=excluded.counters
                """,
                (_json(registry.get("statistics", {})),),
            )
            connection.execute(
                "UPDATE registry_metadata SET value = '1' WHERE key = 'legacy_imported'"
            )
            connection.execute(
                "UPDATE registry_metadata SET value = CAST(value AS INTEGER) + 1 WHERE key = 'revision'"
            )
            connection.commit()

    def record_recognition(
        self,
        supplier_id: str | None,
        supplier_name: str | None,
        version: str | None,
        confidence: float,
        result: str,
        occurred_at: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO recognition_events
                    (supplier_id, supplier_name, matched_version, confidence, result, occurred_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (supplier_id, supplier_name, version, confidence, result, occurred_at),
            )

    def set_queue_status(
        self,
        candidate_id: str,
        status: str,
        *,
        supplier_name: str | None = None,
        fingerprint: dict[str, Any] | None = None,
        note: str | None = None,
    ) -> None:
        if status not in {"pending", "approved", "rejected"}:
            raise ValueError(f"Unsupported training queue status: {status}.")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id FROM training_queue WHERE id = ?",
                (candidate_id,),
            ).fetchone()
            if row is None:
                raise ValueError("Training queue item was not found.")
            connection.execute(
                """
                UPDATE training_queue
                SET status=?, supplier_name=COALESCE(?, supplier_name),
                    fingerprint=COALESCE(?, fingerprint), reviewed_at=?, review_note=?
                WHERE id=?
                """,
                (
                    status,
                    supplier_name,
                    _json(fingerprint) if fingerprint is not None else None,
                    datetime.now(timezone.utc).isoformat(),
                    note,
                    candidate_id,
                ),
            )

    def list_training_queue(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as connection:
            if status:
                rows = connection.execute(
                    "SELECT * FROM training_queue WHERE status = ? ORDER BY submitted_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM training_queue ORDER BY submitted_at DESC"
                ).fetchall()
        return [{
            "id": row["id"],
            "candidateId": row["candidate_id"],
            "fingerprintId": row["fingerprint_id"],
            "supplierName": row["supplier_name"],
            "fingerprint": json.loads(row["fingerprint"]),
            "status": row["status"],
            "submittedAt": row["submitted_at"],
            "reviewedAt": row["reviewed_at"],
            "reviewNote": row["review_note"],
        } for row in rows]

    def list_analytics(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT supplier_id, supplier_name, matched_version, confidence, result, occurred_at
                FROM recognition_events ORDER BY id DESC LIMIT ?
                """,
                (max(1, min(limit, 1000)),),
            ).fetchall()
        return [{
            "supplierId": row["supplier_id"],
            "supplier": row["supplier_name"],
            "matchedVersion": row["matched_version"],
            "confidence": row["confidence"],
            "result": row["result"],
            "timestamp": row["occurred_at"],
        } for row in rows]

    def analytics_summary(self) -> dict[str, Any]:
        with self._connect() as connection:
            totals = connection.execute(
                """
                SELECT COUNT(*) AS uploads,
                    SUM(CASE WHEN result IN ('recognized_success', 'recognized_failed') THEN 1 ELSE 0 END) AS recognized,
                    SUM(CASE WHEN result IN ('unknown', 'unknown_success') THEN 1 ELSE 0 END) AS unknown,
                    SUM(CASE WHEN result IN ('recognized_success', 'unknown_success') THEN 1 ELSE 0 END) AS successful,
                    SUM(CASE WHEN result IN ('recognized_failed', 'unknown', 'analysis_failed') THEN 1 ELSE 0 END) AS failed,
                    AVG(confidence) AS average_confidence
                FROM recognition_events
                """
            ).fetchone()
            suppliers = connection.execute(
                """
                SELECT supplier_id, supplier_name,
                    COUNT(*) AS total_uploads,
                    SUM(CASE WHEN result IN ('recognized_success', 'recognized_failed') THEN 1 ELSE 0 END) AS recognized_uploads,
                    SUM(CASE WHEN result IN ('unknown', 'unknown_success') THEN 1 ELSE 0 END) AS unknown_uploads,
                    SUM(CASE WHEN result IN ('recognized_success', 'unknown_success') THEN 1 ELSE 0 END) AS successful_extractions,
                    SUM(CASE WHEN result IN ('recognized_failed', 'unknown', 'analysis_failed') THEN 1 ELSE 0 END) AS failed_extractions,
                    AVG(confidence) AS average_confidence
                FROM recognition_events
                WHERE supplier_name IS NOT NULL
                GROUP BY supplier_id, supplier_name
                """
            ).fetchall()
        return {
            "totalUploads": int(totals["uploads"] or 0),
            "recognizedUploads": int(totals["recognized"] or 0),
            "unknownUploads": int(totals["unknown"] or 0),
            "successfulExtractions": int(totals["successful"] or 0),
            "failedExtractions": int(totals["failed"] or 0),
            "averageConfidence": round(float(totals["average_confidence"] or 0), 1),
            "suppliers": [{
                "supplierId": row["supplier_id"],
                "supplierName": row["supplier_name"],
                "totalUploads": int(row["total_uploads"] or 0),
                "recognizedUploads": int(row["recognized_uploads"] or 0),
                "unknownUploads": int(row["unknown_uploads"] or 0),
                "successfulExtractions": int(row["successful_extractions"] or 0),
                "failedExtractions": int(row["failed_extractions"] or 0),
                "averageConfidence": round(float(row["average_confidence"] or 0), 1),
            } for row in suppliers],
        }

    def version_analytics(self, supplier_id: str) -> dict[str, dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT matched_version, COUNT(*) AS matches,
                    SUM(CASE WHEN result IN ('recognized_success', 'unknown_success') THEN 1 ELSE 0 END) AS successes,
                    MAX(occurred_at) AS last_seen
                FROM recognition_events
                WHERE supplier_id = ?
                GROUP BY matched_version
                """,
                (supplier_id,),
            ).fetchall()
        return {
            str(row["matched_version"]): {
                "matchCount": int(row["matches"] or 0),
                "successCount": int(row["successes"] or 0),
                "successRate": round(100 * int(row["successes"] or 0) / int(row["matches"]), 1)
                if row["matches"] else None,
                "lastSeen": row["last_seen"],
            }
            for row in rows
        }

    def delete_supplier(self, supplier_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM suppliers WHERE id = ?", (supplier_id,))
