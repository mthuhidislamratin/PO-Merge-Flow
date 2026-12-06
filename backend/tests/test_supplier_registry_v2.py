import json
import os
import sqlite3
import shutil
from uuid import UUID
from pathlib import Path

import fitz
import pytest

import app.services.supplier_learning as supplier_learning
from app.core.config import REGISTRY_DATA_DIR
from app.services.registry_store import RegistryWriteConflict, SQLiteRegistryRepository
from app.services.document_intelligence import analyze_document
from app.services.supplier_learning import (
    clone_supplier_template,
    edit_supplier_template,
    get_recognition_analytics,
    get_registry_summary,
    get_training_queue,
    match_and_observe_fingerprint,
    register_supplier_template,
    record_analysis_statistics,
    reject_training_candidate,
    rollback_supplier_version,
    set_supplier_enabled,
)


@pytest.fixture(autouse=True)
def isolate_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(
        supplier_learning,
        "LEARNED_REGISTRY_PATH",
        tmp_path / "learned_supplier_registry.json",
    )


def _make_mapped_pdf() -> bytes:
    document = fitz.open()
    page = document.new_page()
    for x, y, text in (
        (40, 30, "Mango Traders"),
        (40, 48, "Purchase Order PO-4900221"),
        (40, 80, "SKU"),
        (120, 80, "Description"),
        (350, 80, "Qty"),
        (400, 80, "UOM"),
        (450, 80, "Unit Price"),
        (535, 80, "Amount"),
        (40, 110, "M-100"),
        (120, 110, "Fresh mango box"),
        (350, 110, "4"),
        (400, 110, "BOX"),
        (450, 110, "25.50"),
        (535, 110, "102.00"),
    ):
        page.insert_text((x, y), text)
    content = document.tobytes()
    document.close()
    return content


def test_registry_database_path_uses_configured_default_and_test_legacy_override(tmp_path, monkeypatch):
    configured_database = tmp_path / "canonical.sqlite3"
    monkeypatch.setattr(supplier_learning, "REGISTRY_DB_PATH", configured_database)
    monkeypatch.setattr(
        supplier_learning,
        "LEARNED_REGISTRY_PATH",
        supplier_learning._default_learned_registry_path,
    )
    assert supplier_learning._registry_database_path() == configured_database

    custom_legacy_path = tmp_path / "legacy.json"
    monkeypatch.setattr(supplier_learning, "LEARNED_REGISTRY_PATH", custom_legacy_path)
    assert supplier_learning._registry_database_path() == tmp_path / "supplier_registry.sqlite3"


def test_windows_registry_default_uses_shared_appdata_directory():
    appdata = os.environ.get("APPDATA")
    if os.name != "nt" or not appdata or os.environ.get("PO_MERGEFLOW_DATA_DIR"):
        pytest.skip("The AppData registry default applies to Windows without an explicit data directory.")

    assert REGISTRY_DATA_DIR == Path(appdata) / "PO Merge Flow" / "data"


def _register_sample_supplier() -> tuple[bytes, dict]:
    pdf = _make_mapped_pdf()
    mappings = {
        "article_code": "SKU",
        "article_description": "Description",
        "quantity": "Qty",
        "uom": "UOM",
        "purchase_price": "Unit Price",
        "total_amount": "Amount",
    }
    analysis = analyze_document(
        pdf,
        "mango-training.pdf",
        preview_mappings=mappings,
        record_statistics=False,
    )
    candidate = match_and_observe_fingerprint(
        analysis["fingerprint"],
        "Mango Traders",
        observe_unknown=True,
    )
    supplier = register_supplier_template(
        candidate["fingerprintId"],
        "Mango Traders",
        mappings,
    )
    return pdf, supplier


def test_legacy_json_is_imported_once_into_migrated_sqlite(tmp_path, monkeypatch):
    legacy_path = tmp_path / "legacy.json"
    legacy_path.write_text(json.dumps({
        "schema_version": 2,
        "suppliers": [],
        "candidates": [],
        "statistics": {"totalPdfsProcessed": 2, "unknownPdfsEncountered": 1},
    }), encoding="utf-8")
    monkeypatch.setattr(supplier_learning, "LEARNED_REGISTRY_PATH", legacy_path)

    summary = get_registry_summary()
    database_path = tmp_path / "supplier_registry.sqlite3"

    assert database_path.exists()
    assert summary["statistics"]["totalPdfsProcessed"] == 2
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT version FROM schema_migrations").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 4
        assert connection.execute("SELECT value FROM registry_metadata WHERE key='legacy_imported'").fetchone()[0] == "1"

    supplier_learning._repository_instances.clear()
    assert get_registry_summary()["statistics"]["totalPdfsProcessed"] == 2
    assert legacy_path.exists()


def test_v3_database_migration_backfills_supplier_ids_and_recognition_events(tmp_path):
    source_migrations = Path(__file__).parents[1] / "app" / "migrations"
    old_migrations = tmp_path / "old-migrations"
    old_migrations.mkdir()
    for version in range(1, 4):
        source = next(source_migrations.glob(f"{version:03d}_*.sql"))
        shutil.copyfile(source, old_migrations / source.name)

    database_path = tmp_path / "supplier_registry.sqlite3"
    internal_id = "0d923fca-9c14-4a56-896b-5e1cc30f89e2"
    old_repository = SQLiteRegistryRepository(
        database_path,
        old_migrations / "001_supplier_registry.sql",
    )
    old_repository.save_registry({
        "suppliers": [{
            "id": internal_id,
            "supplierId": "mango-traders",
            "supplierName": "Mango Traders",
            "fingerprint": {},
            "columnMappings": {},
            "parserMetadata": {},
            "versionHistory": [],
        }],
        "candidates": [],
        "statistics": {},
    })
    old_repository.record_recognition(
        internal_id,
        "Mango Traders",
        "1.0",
        0.99,
        "recognized_success",
        "2026-10-29T00:00:00+00:00",
    )

    migrated_repository = SQLiteRegistryRepository(
        database_path,
        source_migrations / "001_supplier_registry.sql",
    )
    expected_supplier_id = f"SUP-{internal_id}"
    assert migrated_repository.load_registry()["suppliers"][0]["supplierId"] == expected_supplier_id
    assert migrated_repository.list_analytics()[0]["supplierId"] == expected_supplier_id


def test_clone_is_draft_and_never_participates_until_approved():
    pdf, registered = _register_sample_supplier()
    clone = clone_supplier_template(registered["id"], "Mango Layout Copy")
    assert clone["lifecycleStatus"] == "Draft"

    set_supplier_enabled(registered["id"], False)
    fingerprint = analyze_document(pdf, "mango-disabled.pdf")["fingerprint"]
    result = match_and_observe_fingerprint(fingerprint, observe_unknown=False)

    assert result["status"] != "registered_match"
    assert {item["id"]: item["lifecycleStatus"] for item in get_registry_summary()["suppliers"]} == {
        registered["id"]: "Disabled",
        clone["id"]: "Draft",
    }

    enabled = set_supplier_enabled(clone["id"], True)
    assert enabled["lifecycleStatus"] == "Approved"
    assert match_and_observe_fingerprint(fingerprint, observe_unknown=False)["status"] == "registered_match"


def test_rollback_creates_a_new_version_and_analytics_are_durable():
    pdf, supplier = _register_sample_supplier()
    changed = edit_supplier_template(
        supplier["id"],
        "Mango Traders",
        {"article_description": "Description", "quantity": "Qty", "article_code": "SKU"},
    )
    assert changed["parserVersion"] == "2.0"

    rolled_back = rollback_supplier_version(supplier["id"], "1.0")
    assert rolled_back["parserVersion"] == "3.0"
    assert rolled_back["columnMappings"] == supplier["columnMappings"]
    assert rolled_back["versionHistory"][-1]["action"] == "rollback:1.0"

    analyze_document(pdf, "mango-production.pdf")
    summary = get_registry_summary()
    analytics = get_recognition_analytics()
    stored_supplier = next(item for item in summary["suppliers"] if item["id"] == supplier["id"])
    assert summary["storage"]["provider"] == "sqlite"
    assert summary["analytics"]["totalUploads"] == 1
    assert stored_supplier["learningMetrics"]["recognizedUploads"] == 1
    assert analytics["events"][0]["matchedVersion"] == "3.0"
    assert analytics["events"][0]["supplierId"] == supplier["supplierId"]


def test_supplier_id_is_a_stable_uuid_across_rename_and_rollback():
    _, supplier = _register_sample_supplier()
    initial_id = supplier["supplierId"]
    assert initial_id.startswith("SUP-")
    UUID(initial_id.removeprefix("SUP-"))

    renamed = edit_supplier_template(
        initial_id,
        "Mango Wholesale",
        supplier["columnMappings"],
    )
    assert renamed["supplierId"] == initial_id
    assert renamed["supplier_id"] == initial_id

    restored = rollback_supplier_version(initial_id, "1.0")
    assert restored["supplierId"] == initial_id
    assert restored["supplierName"] == "Mango Traders"

    clone = clone_supplier_template(initial_id, "Mango Clone")
    assert clone["supplierId"] != initial_id
    UUID(clone["supplier_id"].removeprefix("SUP-"))


def test_similar_header_with_drifted_geometry_flags_over_specific_template():
    _, supplier = _register_sample_supplier()
    fingerprint = supplier["fingerprint"]
    drifted = {
        **fingerprint,
        "tableLayout": {
            **fingerprint["tableLayout"],
            "columnPositions": [
                min(1.0, position + 0.45)
                for position in fingerprint["tableLayout"]["columnPositions"]
            ],
        },
    }

    match_and_observe_fingerprint(drifted, observe_unknown=False)

    stored = next(
        item for item in get_registry_summary()["suppliers"]
        if item["id"] == supplier["id"]
    )
    assert stored["generalizationWarning"] == "Recognizes original PDF but fails similar layouts."


def test_unknown_layout_queue_tracks_rejections_without_storing_pdf():
    analysis = analyze_document(
        _make_mapped_pdf(),
        "unrecognized.pdf",
        preview_mappings={
            "article_description": "Description",
            "quantity": "Qty",
        },
    )
    candidate = match_and_observe_fingerprint(
        analysis["fingerprint"],
        "Mango Traders",
        observe_unknown=True,
    )
    queued = get_training_queue("pending")

    assert candidate["candidateId"]
    assert len(queued) == 1
    assert queued[0]["fingerprint"]["columnNames"]
    assert "content" not in queued[0]
    supplier_learning.reject_training_candidate(queued[0]["id"], "Not a supplier purchase order")
    assert get_training_queue("pending") == []
    assert get_training_queue("rejected")[0]["reviewNote"] == "Not a supplier purchase order"


def test_stale_registry_write_is_rejected_without_overwriting_newer_state():
    _, supplier = _register_sample_supplier()
    stale_registry = supplier_learning._read_registry()
    repository = supplier_learning._repository()

    repository.save_registry(
        stale_registry,
        expected_revision=stale_registry["revision"],
    )

    with pytest.raises(RegistryWriteConflict, match="changed during this operation"):
        repository.save_registry(
            stale_registry,
            expected_revision=stale_registry["revision"],
        )

    saved_registry = supplier_learning._read_registry()
    assert saved_registry["revision"] == stale_registry["revision"] + 1
    assert [item["supplierId"] for item in saved_registry["suppliers"]] == [supplier["supplierId"]]


def test_supplier_registration_and_queue_approval_roll_back_together_on_failure():
    analysis = analyze_document(
        _make_mapped_pdf(),
        "candidate.pdf",
        preview_mappings={
            "article_description": "Description",
            "quantity": "Qty",
        },
    )
    candidate = match_and_observe_fingerprint(
        analysis["fingerprint"],
        "Mango Candidate",
        observe_unknown=True,
    )
    repository = supplier_learning._repository()
    with repository._connect() as connection:
        connection.execute("DELETE FROM training_queue WHERE id = ?", (candidate["candidateId"],))

    with pytest.raises(ValueError, match="Training queue item was not found"):
        register_supplier_template(
            candidate["fingerprintId"],
            "Mango Candidate",
            {
                "article_description": "Description",
                "quantity": "Qty",
            },
        )

    registry = supplier_learning._read_registry()
    assert registry["suppliers"] == []
    assert [item["id"] for item in registry["candidates"]] == [candidate["candidateId"]]


def test_rejection_commits_candidate_removal_and_queue_status_together():
    analysis = analyze_document(
        _make_mapped_pdf(),
        "candidate.pdf",
        preview_mappings={
            "article_description": "Description",
            "quantity": "Qty",
        },
    )
    candidate = match_and_observe_fingerprint(
        analysis["fingerprint"],
        "Mango Candidate",
        observe_unknown=True,
    )

    result = reject_training_candidate(candidate["candidateId"], "Not a supplier")

    registry = supplier_learning._read_registry()
    queue = supplier_learning.get_training_queue()
    assert result["status"] == "rejected"
    assert registry["candidates"] == []
    assert queue[0]["status"] == "rejected"


def test_recognition_statistics_and_event_roll_back_together_on_event_failure():
    supplier_learning._read_registry()
    repository = supplier_learning._repository()
    with repository._connect() as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_recognition_event
            BEFORE INSERT ON recognition_events
            BEGIN
                SELECT RAISE(ABORT, 'event write blocked');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="event write blocked"):
        record_analysis_statistics(
            recognized=False,
            failed=False,
            result="unknown",
        )

    registry = supplier_learning._read_registry()
    assert registry["statistics"]["totalPdfsProcessed"] == 0
    with repository._connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM recognition_events").fetchone()[0] == 0
