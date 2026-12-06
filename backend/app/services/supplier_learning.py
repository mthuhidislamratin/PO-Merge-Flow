from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.config import (
    LEARNED_REGISTRY_PATH,
    REGISTRY_BACKUP_DIR,
    REGISTRY_DB_PATH,
)
from app.services.registry_backup import get_registry_database_diagnostics
from app.services.registry_store import (
    RegistryRepository,
    SQLiteRegistryRepository,
    stable_supplier_id,
)

HIGH_CONFIDENCE_THRESHOLD = 0.84
MEDIUM_CONFIDENCE_THRESHOLD = 0.56
ALLOWED_COLUMNS = {
    "article_code",
    "article_description",
    "quantity",
    "uom",
    "purchase_price",
    "unit_vat",
    "net_price",
    "mrp",
    "total_vat",
    "total_amount",
}
_registry_lock = threading.RLock()
logger = logging.getLogger(__name__)
_repository_instances: dict[tuple[str, Path], RegistryRepository] = {}
_default_learned_registry_path = Path(LEARNED_REGISTRY_PATH)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _empty_registry() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "suppliers": [],
        "candidates": [],
        "statistics": {
            "totalPdfsProcessed": 0,
            "unknownPdfsEncountered": 0,
            "recognizedPdfs": 0,
            "failedRecognitions": 0,
            "suppliersLearned": 0,
        },
    }


def _version_number(supplier: dict[str, Any]) -> int:
    try:
        return int(str(supplier.get("parserVersion", "0")).split(".", 1)[0])
    except ValueError:
        return 0


def _version_snapshot(supplier: dict[str, Any], action: str, created_at: str) -> dict[str, Any]:
    return {
        "supplierId": supplier["supplierId"],
        "version": supplier["parserVersion"],
        "createdAt": created_at,
        "action": action,
        "supplierName": supplier["supplierName"],
        "lifecycleStatus": supplier.get("lifecycleStatus", "Approved"),
        "fingerprint": supplier["fingerprint"],
        "columnMappings": supplier["columnMappings"],
        "parserMetadata": supplier["parserMetadata"],
    }


def _upgrade_registry(registry: dict[str, Any]) -> dict[str, Any]:
    schema_version = registry.get("schema_version")
    if schema_version not in {1, 2, 3}:
        raise RuntimeError("The local supplier-learning registry has an unsupported schema.")
    if not isinstance(registry.get("suppliers"), list) or not isinstance(registry.get("candidates"), list):
        raise RuntimeError("The local supplier-learning registry has an unsupported schema.")

    registry["schema_version"] = 2
    stats = registry.setdefault("statistics", {})
    defaults = _empty_registry()["statistics"]
    for key, default in defaults.items():
        if key not in stats:
            if schema_version == 1 and key == "suppliersLearned":
                stats[key] = len(registry["suppliers"])
            elif schema_version == 1 and key == "unknownPdfsEncountered":
                stats[key] = sum(int(item.get("observations", 0)) for item in registry["candidates"])
            elif schema_version == 1 and key == "totalPdfsProcessed":
                stats[key] = (
                    sum(int(item.get("totalMatches", 0)) for item in registry["suppliers"])
                    + sum(int(item.get("observations", 0)) for item in registry["candidates"])
                )
            elif schema_version == 1 and key == "recognizedPdfs":
                stats[key] = sum(int(item.get("successCount", 0)) for item in registry["suppliers"])
            elif schema_version == 1 and key == "failedRecognitions":
                stats[key] = sum(
                    max(0, int(item.get("totalMatches", 0)) - int(item.get("successCount", 0)))
                    for item in registry["suppliers"]
                )
            else:
                stats[key] = default
    for supplier in registry["suppliers"]:
        internal_id = supplier.get("id")
        if not isinstance(internal_id, str) or not internal_id:
            internal_id = f"legacy-{uuid4()}"
            supplier["id"] = internal_id
            supplier["supplierId"] = stable_supplier_id(internal_id)
        else:
            supplier["supplierId"] = stable_supplier_id(
                internal_id,
                supplier.get("supplierId"),
            )
        supplier.setdefault("enabled", True)
        supplier.setdefault(
            "lifecycleStatus",
            "Approved" if supplier.get("enabled", True) else "Disabled",
        )
        supplier["enabled"] = supplier["lifecycleStatus"] == "Approved"
        supplier.setdefault("parserMetadata", {
            "parserId": supplier.get("parserId", "learned_layout"),
            "strategy": "mapped_column_geometry",
            "requiredFields": ["article_description", "quantity"],
        })
        supplier.setdefault("totalPdfsProcessed", supplier.get("totalMatches", 0))
        supplier.setdefault("versionHistory", [])
        if not supplier["versionHistory"]:
            supplier["versionHistory"].append(
                _version_snapshot(
                    supplier,
                    "migrated",
                    supplier.get("createdAt", supplier.get("firstSeen", _now())),
                )
            )
    return registry


def _registry_database_path() -> Path:
    legacy_path = Path(LEARNED_REGISTRY_PATH)
    if legacy_path == _default_learned_registry_path:
        return Path(REGISTRY_DB_PATH)
    return legacy_path.with_name("supplier_registry.sqlite3")


def _repository() -> RegistryRepository:
    database_path = _registry_database_path()
    provider = os.environ.get("PO_MERGEFLOW_REGISTRY_PROVIDER", "sqlite").casefold()
    if provider != "sqlite":
        raise RuntimeError(f"Supplier registry storage provider {provider!r} is not configured.")
    repository_key = (provider, database_path)
    repository = _repository_instances.get(repository_key)
    if repository is None:
        repository = SQLiteRegistryRepository(
            database_path,
            Path(__file__).parent.parent / "migrations" / "001_supplier_registry.sql",
        )
        _repository_instances[repository_key] = repository
    return repository


def _read_registry() -> dict[str, Any]:
    repository = _repository()
    if not repository.legacy_imported():
        path = Path(LEARNED_REGISTRY_PATH)
        if path.exists():
            try:
                registry = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"Could not import the legacy supplier registry: {exc}") from exc
            if not isinstance(registry, dict):
                raise RuntimeError("The local supplier-learning registry has an unsupported schema.")
            registry = _upgrade_registry(registry)
        else:
            registry = _empty_registry()
        repository.save_registry(registry, imported=True)
    return _upgrade_registry(repository.load_registry())


def _write_registry(
    registry: dict[str, Any],
    *,
    queue_status_updates: list[dict[str, Any]] | None = None,
    recognition_event: dict[str, Any] | None = None,
) -> None:
    _repository().save_registry(
        registry,
        expected_revision=registry.get("revision"),
        queue_status_updates=queue_status_updates,
        recognition_event=recognition_event,
    )


def fingerprint_id(fingerprint: dict[str, Any]) -> str:
    layout = fingerprint.get("tableLayout", {})
    stable_fingerprint = {
        key: sorted({str(value).strip().casefold() for value in fingerprint.get(key, []) if str(value).strip()})
        for key in ("headerKeywords", "footerKeywords", "columnNames", "totalsLabels", "supplierIdentityClues")
    }
    stable_fingerprint["tableLayout"] = {
        "columnPositions": [round(float(value), 3) for value in layout.get("columnPositions", [])],
        "columnCount": int(layout.get("columnCount", 0)),
    }
    canonical = json.dumps(stable_fingerprint, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _set_similarity(left: list[str], right: list[str]) -> float | None:
    a = {str(value).casefold() for value in left if str(value).strip()}
    b = {str(value).casefold() for value in right if str(value).strip()}
    if not a and not b:
        return None
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _layout_similarity(left: dict[str, Any], right: dict[str, Any]) -> float | None:
    left_anchors = left.get("columnPositions", [])
    right_anchors = right.get("columnPositions", [])
    if not left_anchors and not right_anchors:
        return None
    if not left_anchors or not right_anchors:
        return 0.0
    count_score = min(len(left_anchors), len(right_anchors)) / max(len(left_anchors), len(right_anchors))
    pairs = zip(left_anchors, right_anchors)
    position_scores = [max(0.0, 1.0 - abs(float(a) - float(b)) * 2.5) for a, b in pairs]
    return count_score * (sum(position_scores) / len(position_scores))


def similarity_score(left: dict[str, Any], right: dict[str, Any]) -> float:
    weights = {
        "headerKeywords": 0.15,
        "footerKeywords": 0.10,
        "columnNames": 0.25,
        "totalsLabels": 0.12,
        "supplierIdentityClues": 0.18,
    }
    components: list[tuple[float, float]] = []
    for key, weight in weights.items():
        similarity = _set_similarity(left.get(key, []), right.get(key, []))
        if similarity is not None:
            components.append((similarity, weight))
    layout_score = _layout_similarity(left.get("tableLayout", {}), right.get("tableLayout", {}))
    if layout_score is not None:
        components.append((layout_score, 0.20))
    if not components:
        return 0.0
    evidence_weight = sum(weight for _, weight in components)
    weighted_similarity = sum(score * weight for score, weight in components) / evidence_weight
    return weighted_similarity * min(1.0, evidence_weight / 0.55)


def _candidate_summary(candidate: dict[str, Any], score: float, registered: bool) -> dict[str, Any]:
    return {
        "id": candidate["id"],
        "supplierId": candidate.get("supplierId"),
        "supplier_id": candidate.get("supplierId"),
        "supplierName": candidate.get("supplierName") or candidate.get("suggestedName") or "Unidentified supplier",
        "parserVersion": candidate.get("parserVersion") if registered else None,
        "similarity": round(score * 100, 1),
        "registered": registered,
        "totalMatches": candidate.get("totalMatches", 0),
        "successRate": candidate.get("successRate"),
    }


def _observe_candidate(registry: dict[str, Any], fingerprint: dict[str, Any], identity_name: str | None) -> str:
    current_id = fingerprint_id(fingerprint)
    candidate = next((item for item in registry["candidates"] if item.get("fingerprintId") == current_id), None)
    now = _now()
    if candidate:
        candidate["observations"] = int(candidate.get("observations", 0)) + 1
        candidate["lastSeen"] = now
        if identity_name and not candidate.get("suggestedName"):
            candidate["suggestedName"] = identity_name
    else:
        registry["candidates"].append({
            "id": str(uuid4()),
            "fingerprintId": current_id,
            "fingerprint": fingerprint,
            "suggestedName": identity_name,
            "firstSeen": now,
            "lastSeen": now,
            "observations": 1,
        })
    return current_id


def match_and_observe_fingerprint(
    fingerprint: dict[str, Any],
    identity_name: str | None = None,
    observe_unknown: bool = True,
    update_last_seen: bool = True,
) -> dict[str, Any]:
    with _registry_lock:
        registry = _read_registry()
        matches: list[tuple[float, dict[str, Any], bool]] = []
        for supplier in registry["suppliers"]:
            if supplier.get("lifecycleStatus") != "Approved":
                continue
            score = similarity_score(fingerprint, supplier["fingerprint"])
            matches.append((score, supplier, True))
            identity_similarity = _set_similarity(
                supplier["fingerprint"].get("supplierIdentityClues", []),
                fingerprint.get("supplierIdentityClues", []),
            )
            header_similarity = _set_similarity(
                supplier["fingerprint"].get("columnNames", []),
                fingerprint.get("columnNames", []),
            )
            layout_similarity = _layout_similarity(
                supplier["fingerprint"].get("tableLayout", {}),
                fingerprint.get("tableLayout", {}),
            )
            if (
                score < HIGH_CONFIDENCE_THRESHOLD
                and identity_similarity is not None
                and identity_similarity >= 0.6
                and header_similarity is not None
                and header_similarity >= 0.5
                and layout_similarity is not None
                and layout_similarity < 0.5
            ):
                supplier["generalizationWarning"] = (
                    "Recognizes original PDF but fails similar layouts."
                )
                supplier["generalizationFlaggedAt"] = _now()
        for candidate in registry["candidates"]:
            score = similarity_score(fingerprint, candidate["fingerprint"])
            matches.append((score, candidate, False))
        matches.sort(key=lambda result: result[0], reverse=True)

        best = matches[0] if matches else None
        suggestions = [
            _candidate_summary(candidate, score, registered)
            for score, candidate, registered in matches[:3]
            if score >= MEDIUM_CONFIDENCE_THRESHOLD
        ]
        observed_id = fingerprint_id(fingerprint)
        if observe_unknown:
            observed_id = _observe_candidate(registry, fingerprint, identity_name)

        if best and best[0] >= HIGH_CONFIDENCE_THRESHOLD and best[2]:
            matched_supplier = best[1]
            if update_last_seen:
                matched_supplier["lastSeen"] = _now()
            status = "registered_match"
            matched_candidate = _candidate_summary(matched_supplier, best[0], True)
        elif best and best[0] >= MEDIUM_CONFIDENCE_THRESHOLD:
            status = "suggested_candidate"
            matched_candidate = _candidate_summary(best[1], best[0], best[2])
        else:
            status = "new_candidate"
            matched_candidate = None

        if observe_unknown or (best and best[2]):
            _write_registry(registry)
        return {
            "status": status,
            "fingerprintId": observed_id,
            "similarity": round(best[0] * 100, 1) if best else 0.0,
            "supplier": matched_candidate if status == "registered_match" else None,
            "suggestedSupplier": matched_candidate if status == "suggested_candidate" else None,
            "candidates": suggestions if status == "suggested_candidate" else [],
            "candidateId": next(
                (item["id"] for item in registry["candidates"] if item.get("fingerprintId") == observed_id),
                None,
            ) if observe_unknown else None,
            "thresholds": {
                "high": HIGH_CONFIDENCE_THRESHOLD * 100,
                "medium": MEDIUM_CONFIDENCE_THRESHOLD * 100,
            },
        }


def register_supplier_template(
    candidate_fingerprint_id: str,
    supplier_name: str,
    column_mappings: dict[str, str],
    supplier_id: str | None = None,
    automatically_activated: bool = False,
) -> dict[str, Any]:
    name = _validate_supplier_name(supplier_name)
    mappings = validate_column_mappings(column_mappings)

    with _registry_lock:
        registry = _read_registry()
        candidate = next(
            (item for item in registry["candidates"] if item.get("fingerprintId") == candidate_fingerprint_id),
            None,
        )
        if candidate is None:
            raise ValueError("This fingerprint candidate is no longer available. Analyze the PDF again.")
        available_columns = {
            str(column).casefold()
            for column in candidate["fingerprint"].get("columnNames", [])
        }
        invalid_columns = [column for column in mappings.values() if column.casefold() not in available_columns]
        if invalid_columns:
            raise ValueError(f"Mapped columns were not found in the candidate fingerprint: {', '.join(invalid_columns)}.")

        now = _now()
        existing = next(
            (
                item for item in registry["suppliers"]
                if supplier_id in {item["id"], item["supplierId"]}
            ),
            None,
        ) if supplier_id else None
        if supplier_id and existing is None:
            raise ValueError("The supplier to retrain no longer exists. Refresh the registry and try again.")
        if existing:
            version = _version_number(existing) + 1
            existing.update({
                "supplierName": name,
                "parserVersion": f"{version}.0",
                "parserId": "learned_layout",
                "parserMetadata": _parser_metadata(mappings, automatically_activated),
                "columnMappings": mappings,
                "fingerprint": candidate["fingerprint"],
                "lastSeen": now,
            })
            existing["versionHistory"].append(_version_snapshot(existing, "retrained", now))
            supplier = existing
        else:
            version = max(
                (_version_number(item) for item in registry["suppliers"] if item.get("supplierName", "").casefold() == name.casefold()),
                default=0,
            ) + 1
            internal_id = str(uuid4())
            supplier = {
                "id": internal_id,
                "supplierId": stable_supplier_id(internal_id),
                "supplierName": name,
                "parserVersion": f"{version}.0",
                "parserId": "learned_layout",
                "parserMetadata": _parser_metadata(mappings, automatically_activated),
                "columnMappings": mappings,
                "fingerprint": candidate["fingerprint"],
                "lifecycleStatus": "Approved",
                "enabled": True,
                "successCount": 0,
                "totalMatches": 0,
                "successRate": None,
                "totalPdfsProcessed": 0,
                "firstSeen": candidate.get("firstSeen", now),
                "lastSeen": now,
                "createdAt": now,
                "versionHistory": [],
            }
            supplier["versionHistory"].append(_version_snapshot(supplier, "registered", now))
            registry["suppliers"].append(supplier)
            registry["statistics"]["suppliersLearned"] += 1
        registry["candidates"].remove(candidate)
        _write_registry(
            registry,
            queue_status_updates=[{
                "candidate_id": candidate["id"],
                "status": "approved",
                "supplier_name": name,
                "fingerprint": candidate["fingerprint"],
            }],
        )
        return _supplier_details(supplier)


def _validate_supplier_name(supplier_name: str) -> str:
    if not isinstance(supplier_name, str):
        raise ValueError("Enter a supplier name between 1 and 120 characters.")
    name = " ".join(supplier_name.split())
    if not name or len(name) > 120:
        raise ValueError("Enter a supplier name between 1 and 120 characters.")
    return name


def validate_column_mappings(column_mappings: dict[str, str]) -> dict[str, str]:
    if not isinstance(column_mappings, dict):
        raise ValueError("Column mappings must be an object.")
    mappings: dict[str, str] = {}
    for field, column in column_mappings.items():
        if field not in ALLOWED_COLUMNS:
            raise ValueError(f"Unsupported extraction field: {field}.")
        if not isinstance(column, str) or not column.strip() or len(column) > 120:
            raise ValueError(f"Choose a valid source column for {field.replace('_', ' ')}.")
        mappings[field] = column.strip()
    if "article_description" not in mappings or "quantity" not in mappings:
        raise ValueError("Map both product description and quantity before registering this supplier.")
    if len({column.casefold() for column in mappings.values()}) != len(mappings):
        raise ValueError("Each extraction field must use a different source column.")
    return mappings


def _parser_metadata(
    mappings: dict[str, str],
    automatically_activated: bool = False,
) -> dict[str, Any]:
    metadata = {
        "parserId": "learned_layout",
        "strategy": "mapped_column_geometry",
        "requiredFields": ["article_description", "quantity"],
        "mappedFields": sorted(mappings),
        "mappingCount": len(mappings),
    }
    if automatically_activated:
        metadata["automaticallyActivated"] = True
    return metadata


def _supplier_details(supplier: dict[str, Any]) -> dict[str, Any]:
    lifecycle_status = supplier.get("lifecycleStatus", "Approved" if supplier.get("enabled", True) else "Disabled")
    return _candidate_summary(supplier, 1.0, True) | {
        "parserId": supplier["parserId"],
        "parserMetadata": supplier["parserMetadata"],
        "columnMappings": supplier["columnMappings"],
        "fingerprint": supplier["fingerprint"],
        "lifecycleStatus": lifecycle_status,
        "enabled": lifecycle_status == "Approved",
        "successCount": supplier["successCount"],
        "totalMatches": supplier["totalMatches"],
        "totalPdfsProcessed": supplier.get("totalPdfsProcessed", 0),
        "successRate": supplier["successRate"],
        "lastSeen": supplier["lastSeen"],
        "firstSeen": supplier["firstSeen"],
        "versionHistory": supplier.get("versionHistory", []),
    }


def _find_supplier(registry: dict[str, Any], supplier_id: str) -> dict[str, Any]:
    supplier = next(
        (
            item for item in registry["suppliers"]
            if supplier_id in {item["id"], item["supplierId"]}
        ),
        None,
    )
    if supplier is None:
        raise ValueError("Supplier was not found in the active registry.")
    return supplier


def edit_supplier_template(
    supplier_id: str,
    supplier_name: str,
    column_mappings: dict[str, str],
) -> dict[str, Any]:
    name = _validate_supplier_name(supplier_name)
    mappings = validate_column_mappings(column_mappings)
    with _registry_lock:
        registry = _read_registry()
        supplier = _find_supplier(registry, supplier_id)
        available_columns = {
            str(column).casefold()
            for column in supplier["fingerprint"].get("columnNames", [])
        }
        invalid_columns = [column for column in mappings.values() if column.casefold() not in available_columns]
        if invalid_columns:
            raise ValueError(f"Mapped columns were not found in the supplier fingerprint: {', '.join(invalid_columns)}.")
        now = _now()
        supplier.update({
            "supplierName": name,
            "parserVersion": f"{_version_number(supplier) + 1}.0",
            "columnMappings": mappings,
            "parserMetadata": _parser_metadata(mappings),
        })
        supplier["versionHistory"].append(_version_snapshot(supplier, "edited", now))
        _write_registry(registry)
        return _supplier_details(supplier)


def set_supplier_enabled(supplier_id: str, enabled: bool) -> dict[str, Any]:
    with _registry_lock:
        registry = _read_registry()
        supplier = _find_supplier(registry, supplier_id)
        if supplier.get("lifecycleStatus") == "Archived":
            raise ValueError("Archived suppliers cannot be enabled. Clone the supplier to use it again.")
        supplier["lifecycleStatus"] = "Approved" if enabled else "Disabled"
        supplier["enabled"] = enabled
        supplier["lastUpdated"] = _now()
        _write_registry(registry)
        return _supplier_details(supplier)


def clone_supplier_template(supplier_id: str, supplier_name: str) -> dict[str, Any]:
    name = _validate_supplier_name(supplier_name)
    with _registry_lock:
        registry = _read_registry()
        source = _find_supplier(registry, supplier_id)
        now = _now()
        internal_id = str(uuid4())
        clone = {
            **source,
            "id": internal_id,
            "supplierId": stable_supplier_id(internal_id),
            "supplierName": name,
            "parserVersion": "1.0",
            "parserMetadata": dict(source["parserMetadata"]),
            "columnMappings": dict(source["columnMappings"]),
            "fingerprint": dict(source["fingerprint"]),
            "lifecycleStatus": "Draft",
            "enabled": False,
            "successCount": 0,
            "totalMatches": 0,
            "successRate": None,
            "totalPdfsProcessed": 0,
            "firstSeen": now,
            "lastSeen": now,
            "createdAt": now,
            "versionHistory": [],
        }
        clone["versionHistory"].append(_version_snapshot(clone, "cloned", now))
        registry["suppliers"].append(clone)
        _write_registry(registry)
        return _supplier_details(clone)


def delete_supplier_template(supplier_id: str) -> None:
    with _registry_lock:
        registry = _read_registry()
        supplier = _find_supplier(registry, supplier_id)
        registry["suppliers"].remove(supplier)
        _write_registry(registry)
        _repository().delete_supplier(supplier["id"])


def archive_supplier_template(supplier_id: str) -> dict[str, Any]:
    with _registry_lock:
        registry = _read_registry()
        supplier = _find_supplier(registry, supplier_id)
        supplier["lifecycleStatus"] = "Archived"
        supplier["enabled"] = False
        supplier["lastUpdated"] = _now()
        _write_registry(registry)
        return _supplier_details(supplier)


def rollback_supplier_version(supplier_id: str, version: str) -> dict[str, Any]:
    with _registry_lock:
        registry = _read_registry()
        supplier = _find_supplier(registry, supplier_id)
        snapshot = next(
            (item for item in supplier.get("versionHistory", []) if str(item.get("version")) == str(version)),
            None,
        )
        if snapshot is None:
            raise ValueError(f"Version {version} was not found for this supplier.")
        now = _now()
        next_version = _version_number(supplier) + 1
        supplier.update({
            "supplierName": snapshot.get("supplierName", supplier["supplierName"]),
            "parserVersion": f"{next_version}.0",
            "fingerprint": snapshot["fingerprint"],
            "columnMappings": snapshot["columnMappings"],
            "parserMetadata": snapshot["parserMetadata"],
        })
        supplier["versionHistory"].append(_version_snapshot(supplier, f"rollback:{version}", now))
        supplier["lastUpdated"] = now
        _write_registry(registry)
        return _supplier_details(supplier)


def reject_training_candidate(candidate_id: str, note: str | None = None) -> dict[str, Any]:
    with _registry_lock:
        registry = _read_registry()
        candidate = next((item for item in registry["candidates"] if item["id"] == candidate_id), None)
        if candidate is None:
            raise ValueError("This pending fingerprint was not found.")
        registry["candidates"].remove(candidate)
        _write_registry(
            registry,
            queue_status_updates=[{
                "candidate_id": candidate_id,
                "status": "rejected",
                "note": note,
            }],
        )
        return {"id": candidate_id, "status": "rejected"}


def record_analysis_statistics(
    recognized: bool,
    failed: bool,
    *,
    supplier_id: str | None = None,
    supplier_name: str | None = None,
    version: str | None = None,
    confidence: float = 0,
    result: str | None = None,
) -> None:
    with _registry_lock:
        registry = _read_registry()
        stats = registry["statistics"]
        stats["totalPdfsProcessed"] += 1
        if not recognized:
            stats["unknownPdfsEncountered"] += 1
        else:
            stats["recognizedPdfs"] += 1
        if failed:
            stats["failedRecognitions"] += 1
        _write_registry(
            registry,
            recognition_event={
                "supplier_id": supplier_id,
                "supplier_name": supplier_name,
                "version": version,
                "confidence": confidence,
                "result": result or (
                    "recognized_failed"
                    if recognized and failed
                    else "recognized_success"
                    if recognized
                    else "unknown"
                ),
                "occurred_at": _now(),
            },
        )


def record_template_match(template_id: str, succeeded: bool) -> None:
    with _registry_lock:
        registry = _read_registry()
        template = next((item for item in registry["suppliers"] if item["id"] == template_id), None)
        if template is None:
            raise RuntimeError("The matched supplier template disappeared from the local registry.")
        template["totalMatches"] = int(template.get("totalMatches", 0)) + 1
        template["totalPdfsProcessed"] = int(template.get("totalPdfsProcessed", 0)) + 1
        template["successCount"] = int(template.get("successCount", 0)) + int(succeeded)
        template["successRate"] = round(100 * template["successCount"] / template["totalMatches"], 1)
        template["lastSeen"] = _now()
        _write_registry(registry)


def get_registry_summary() -> dict[str, Any]:
    with _registry_lock:
        registry = _read_registry()
        stats = registry["statistics"]
        enabled_count = sum(item.get("lifecycleStatus") == "Approved" for item in registry["suppliers"])
        total_processed = int(stats["totalPdfsProcessed"])
        analytics = _repository().analytics_summary()
        version_metrics = {
            supplier["supplierId"]: _repository().version_analytics(supplier["supplierId"])
            for supplier in registry["suppliers"]
        }
        queue = _repository().list_training_queue()
        health_status = "healthy" if not registry["candidates"] else "needs_review"
        decorated_suppliers = []
        for item in registry["suppliers"]:
            details = _supplier_details(item)
            for version in details["versionHistory"]:
                metrics = version_metrics[item["supplierId"]].get(str(version["version"]), {})
                version["matchCount"] = metrics.get("matchCount", 0)
                version["successRate"] = metrics.get("successRate")
                version["lastSeen"] = metrics.get("lastSeen")
                version["status"] = (
                    item["lifecycleStatus"]
                    if str(version["version"]) == str(item["parserVersion"])
                    else "Superseded"
                )
            metrics = next(
                (record for record in analytics["suppliers"] if record["supplierId"] == item["supplierId"]),
                None,
            )
            if metrics:
                details.update({
                    "totalMatches": item.get("totalMatches", 0),
                    "successCount": item.get("successCount", 0),
                    "totalPdfsProcessed": item.get("totalPdfsProcessed", 0),
                    "successRate": item.get("successRate"),
                    "learningMetrics": {
                        **metrics,
                        "totalUploads": item.get("totalPdfsProcessed", metrics["totalUploads"]),
                    },
                    "versionMetrics": version_metrics[item["supplierId"]],
                })
            if item.get("generalizationWarning"):
                details["generalizationWarning"] = item["generalizationWarning"]
            decorated_suppliers.append(details)
        return {
            "suppliers": [
                item
                for item in sorted(decorated_suppliers, key=lambda entry: (entry["supplierName"].casefold(), entry["parserVersion"]))
            ],
            "candidates": [
                {
                    "id": item["id"],
                    "fingerprintId": item["fingerprintId"],
                    "supplierName": item.get("suggestedName"),
                    "lastSeen": item["lastSeen"],
                    "observations": item["observations"],
                    "fingerprint": item["fingerprint"],
                    "lifecycleStatus": "Candidate",
                }
                for item in sorted(registry["candidates"], key=lambda entry: entry["lastSeen"], reverse=True)
            ],
            "trainingQueue": queue,
            "analytics": {
                **analytics,
                "failedMatches": int(stats["failedRecognitions"]),
                "recognitionSuccessRate": round(
                    100 * int(stats["recognizedPdfs"]) / total_processed, 1
                ) if total_processed else 0,
            },
            "recognitionEvents": _repository().list_analytics(),
            "statistics": {
                **stats,
                "recognitionRate": round(100 * int(stats["recognizedPdfs"]) / total_processed, 1) if total_processed else 0,
            },
            "health": {
                "status": health_status,
                "activeSuppliers": enabled_count,
                "approvedSuppliers": enabled_count,
                "disabledSuppliers": sum(item.get("lifecycleStatus") == "Disabled" for item in registry["suppliers"]),
                "archivedSuppliers": sum(item.get("lifecycleStatus") == "Archived" for item in registry["suppliers"]),
                "draftSuppliers": sum(item.get("lifecycleStatus") == "Draft" for item in registry["suppliers"]),
                "pendingFingerprints": len(registry["candidates"]),
                "totalSuppliers": len(registry["suppliers"]),
                "unknownPdfsEncountered": int(stats["unknownPdfsEncountered"]),
                "recognitionSuccessRate": analytics["recognizedUploads"] / analytics["totalUploads"] * 100
                    if analytics["totalUploads"] else 0,
                "failedMatches": int(stats["failedRecognitions"]),
                "averageConfidence": analytics["averageConfidence"],
            },
            "thresholds": {
                "high": HIGH_CONFIDENCE_THRESHOLD * 100,
                "medium": MEDIUM_CONFIDENCE_THRESHOLD * 100,
            },
            "storage": {
                "provider": "sqlite",
                "revision": registry.get("revision", 0),
            },
        }


def get_registry_diagnostics() -> dict[str, Any]:
    return get_registry_database_diagnostics(
        _registry_database_path(),
        REGISTRY_BACKUP_DIR,
    )


def get_recognition_analytics(limit: int = 100) -> dict[str, Any]:
    repository = _repository()
    return {
        **repository.analytics_summary(),
        "events": repository.list_analytics(limit),
    }


def get_training_queue(status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in {"pending", "approved", "rejected"}:
        raise ValueError("Training queue status must be pending, approved, or rejected.")
    return _repository().list_training_queue(status)
