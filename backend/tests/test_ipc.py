import asyncio
import base64
import io
import json
import tempfile
import zipfile
from pathlib import Path

import fitz
from openpyxl import load_workbook

import pytest

import app.services.supplier_learning as supplier_learning
from app.core.ipc import dispatch_ipc_request
from app.core.store import BATCH_STORE, create_batch, update_batch
from app.services.file_service import cleanup_temp_files
from app.services.registry_store import RegistryWriteConflict


@pytest.fixture(autouse=True)
def isolate_learned_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(
        supplier_learning,
        "LEARNED_REGISTRY_PATH",
        tmp_path / "learned_supplier_registry.json",
    )


def _minimal_pdf() -> bytes:
    document = fitz.open()
    document.new_page()
    pdf_bytes = document.tobytes()
    document.close()
    return pdf_bytes


def _mapped_training_pdf() -> bytes:
    document = fitz.open()
    page = document.new_page()
    for x, y, text in (
        (40, 30, "Fresh Foods Ltd"),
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
    pdf_bytes = document.tobytes()
    document.close()
    return pdf_bytes


def test_ipc_upload_reaches_fastapi_without_a_tcp_server():
    response = asyncio.run(dispatch_ipc_request({
        "id": 1,
        "method": "POST",
        "path": "/api/batches",
        "files": [{
            "filename": "purchase-order.pdf",
            "content_base64": base64.b64encode(_minimal_pdf()).decode("ascii"),
        }],
    }))

    assert response["id"] == 1
    assert response["status"] == 200
    payload = json.loads(base64.b64decode(response["body_base64"]))
    assert payload["files_received"] == 1
    assert payload["status"] == "uploaded"
    batch_id = payload["batch_id"]

    try:
        process_response = asyncio.run(dispatch_ipc_request({
            "id": 4,
            "method": "POST",
            "path": f"/api/batches/{batch_id}/process",
            "files": [],
        }))
        assert process_response["status"] == 200

        status_response = asyncio.run(dispatch_ipc_request({
            "id": 5,
            "method": "GET",
            "path": f"/api/batches/{batch_id}/status",
            "files": [],
        }))
        status = json.loads(base64.b64decode(status_response["body_base64"]))
        assert status["status"] == "completed"
        assert status["files_received"] == 1
        assert status["files_processed"] == 1
    finally:
        BATCH_STORE.pop(batch_id, None)


def test_ipc_registry_diagnostics_reports_configured_path_without_initializing_it(tmp_path):
    database_path = tmp_path / "supplier_registry.sqlite3"

    response = asyncio.run(dispatch_ipc_request({
        "id": 8,
        "method": "GET",
        "path": "/api/intelligence/registry/diagnostics",
        "files": [],
    }))

    payload = json.loads(base64.b64decode(response["body_base64"]))
    assert response["status"] == 200
    assert payload["databasePath"] == str(database_path.resolve())
    assert payload["connectionStatus"] == "missing"
    assert payload["recoveryAvailable"] is False
    assert not database_path.exists()


def test_ipc_registry_write_conflict_returns_http_409(monkeypatch):
    def raise_conflict(*args, **kwargs):
        raise RegistryWriteConflict("The supplier registry changed during this operation.")

    monkeypatch.setattr(supplier_learning, "_write_registry", raise_conflict)
    response = asyncio.run(dispatch_ipc_request({
        "id": 15,
        "method": "POST",
        "path": "/api/intelligence/training/analyze",
        "files": [{
            "filename": "training.pdf",
            "content_base64": base64.b64encode(_mapped_training_pdf()).decode("ascii"),
        }],
    }))

    payload = json.loads(base64.b64decode(response["body_base64"]))
    assert response["status"] == 409, payload
    assert payload["message"] == "The supplier registry changed. Refresh and retry."


def test_ipc_streams_desktop_pdf_upload_without_base64_payload():
    batch_id = None
    try:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source_path = Path(temporary_directory, "desktop.pdf")
            source_path.write_bytes(_minimal_pdf())
            response = asyncio.run(dispatch_ipc_request({
                "id": 8,
                "method": "POST",
                "path": "/api/batches",
                "files": [{
                    "filename": "desktop.pdf",
                    "file_path": str(source_path.resolve()),
                    "size_bytes": source_path.stat().st_size,
                }],
            }))

            assert response["status"] == 200
            payload = json.loads(base64.b64decode(response["body_base64"]))
            batch_id = payload["batch_id"]
            staged_path = Path(BATCH_STORE[batch_id]["files"][0]["temp_path"])
            assert staged_path.exists()

            process_response = asyncio.run(dispatch_ipc_request({
                "id": 9,
                "method": "POST",
                "path": f"/api/batches/{batch_id}/process",
                "files": [],
            }))

            assert process_response["status"] == 200
            assert not staged_path.exists()
    finally:
        if batch_id:
            batch = BATCH_STORE.pop(batch_id, None)
            if batch:
                cleanup_temp_files([
                    item["temp_path"]
                    for item in batch.get("files", [])
                    if item.get("temp_path")
                ])


def test_ipc_streams_pdf_upload_to_supplier_training_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.services.supplier_learning.LEARNED_REGISTRY_PATH",
        tmp_path / "learned_supplier_registry.json",
    )
    with tempfile.TemporaryDirectory() as temporary_directory:
        source_path = Path(temporary_directory, "training.pdf")
        source_path.write_bytes(_minimal_pdf())
        response = asyncio.run(dispatch_ipc_request({
            "id": 11,
            "method": "POST",
            "path": "/api/intelligence/training/analyze",
            "files": [{
                "filename": "training.pdf",
                "file_path": str(source_path.resolve()),
                "size_bytes": source_path.stat().st_size,
            }],
        }))

    assert response["status"] == 200
    payload = json.loads(base64.b64decode(response["body_base64"]))
    assert payload["learning"]["candidateId"]


def test_ipc_supplier_registry_management_api_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.services.supplier_learning.LEARNED_REGISTRY_PATH",
        tmp_path / "learned_supplier_registry.json",
    )
    training = asyncio.run(dispatch_ipc_request({
        "id": 12,
        "method": "POST",
        "path": "/api/intelligence/training/analyze",
        "files": [{
            "filename": "training.pdf",
            "content_base64": base64.b64encode(_mapped_training_pdf()).decode("ascii"),
        }],
    }))
    assert training["status"] == 200
    fingerprint_id = json.loads(base64.b64decode(training["body_base64"]))["learning"]["fingerprintId"]

    def send_json(method, path, payload=None):
        body = json.dumps(payload or {}).encode("utf-8")
        return asyncio.run(dispatch_ipc_request({
            "id": 13,
            "method": method,
            "path": path,
            "files": [],
            "body_base64": base64.b64encode(body).decode("ascii"),
            "content_type": "application/json",
        }))

    registration = send_json("POST", "/api/intelligence/registry/register", {
        "candidateFingerprintId": fingerprint_id,
        "supplierName": "Mango Traders",
        "columnMappings": {
            "article_code": "SKU",
            "article_description": "Description",
            "quantity": "Qty",
            "uom": "UOM",
            "purchase_price": "Unit Price",
            "total_amount": "Amount",
        },
    })
    assert registration["status"] == 200
    supplier_id = json.loads(base64.b64decode(registration["body_base64"]))["id"]

    registry = asyncio.run(dispatch_ipc_request({
        "id": 14,
        "method": "GET",
        "path": "/api/intelligence/registry",
        "files": [],
    }))
    assert json.loads(base64.b64decode(registry["body_base64"]))["health"]["activeSuppliers"] == 1

    edited = send_json("PUT", f"/api/intelligence/registry/suppliers/{supplier_id}", {
        "supplierName": "Mango Wholesale",
        "columnMappings": {"article_description": "Description", "quantity": "Qty"},
    })
    assert json.loads(base64.b64decode(edited["body_base64"]))["parserVersion"] == "2.0"

    cloned = send_json("POST", f"/api/intelligence/registry/suppliers/{supplier_id}/clone", {
        "supplierName": "Mango Wholesale Copy",
    })
    clone_id = json.loads(base64.b64decode(cloned["body_base64"]))["id"]
    disabled = send_json("PATCH", f"/api/intelligence/registry/suppliers/{supplier_id}/enabled", {"enabled": False})
    assert json.loads(base64.b64decode(disabled["body_base64"]))["enabled"] is False
    enabled = send_json("PATCH", f"/api/intelligence/registry/suppliers/{supplier_id}/enabled", {"enabled": True})
    assert json.loads(base64.b64decode(enabled["body_base64"]))["enabled"] is True
    deleted = asyncio.run(dispatch_ipc_request({
        "id": 15,
        "method": "DELETE",
        "path": f"/api/intelligence/registry/suppliers/{clone_id}",
        "files": [],
    }))
    assert deleted["status"] == 200
    assert json.loads(base64.b64decode(deleted["body_base64"]))["deleted"] is True


def test_ipc_rejects_non_api_paths():
    response = asyncio.run(dispatch_ipc_request({
        "id": 2,
        "method": "GET",
        "path": "http://localhost:5174/health",
    }))

    assert response["id"] == 2
    assert response["status"] == 400
    assert json.loads(base64.b64decode(response["body_base64"])) == {
        "detail": "The desktop API only accepts application API routes."
    }


def test_ipc_rejects_invalid_uploaded_file_encoding():
    response = asyncio.run(dispatch_ipc_request({
        "id": 3,
        "method": "POST",
        "path": "/api/batches",
        "files": [{"filename": "purchase-order.pdf", "content_base64": "not-base64"}],
    }))

    assert response["id"] == 3
    assert response["status"] == 400
    assert "invalid encoded content" in json.loads(
        base64.b64decode(response["body_base64"])
    )["detail"]


def test_ipc_forwards_json_body_to_supplier_registry_endpoint():
    response = asyncio.run(dispatch_ipc_request({
        "id": 10,
        "method": "POST",
        "path": "/api/intelligence/registry/register",
        "files": [],
        "body_base64": base64.b64encode(b"{}").decode("ascii"),
        "content_type": "application/json",
    }))

    assert response["status"] == 400
    assert "supplier name" in json.loads(
        base64.b64decode(response["body_base64"])
    )["detail"].lower()


def test_ipc_reset_clears_backend_batches():
    batch = create_batch([])

    response = asyncio.run(dispatch_ipc_request({
        "id": 6,
        "method": "POST",
        "path": "/api/reset",
        "files": [],
    }))

    assert response["status"] == 200
    assert BATCH_STORE == {}
    assert json.loads(base64.b64decode(response["body_base64"])) == {
        "status": "cleared",
        "cleared_batches": 1,
    }


def test_ipc_xlsx_export_returns_a_complete_workbook():
    batch = create_batch([])
    update_batch(
        batch["batch_id"],
        consolidated_rows=[{
            "article_code": "2603983",
            "article_description": "Orchid Air Freshener",
            "quantity": 18,
            "uom": "EA",
            "purchase_price": 139.04,
            "unit_vat": 20.86,
            "net_price": 159.90,
            "mrp": 190,
            "total_vat": 375.41,
            "total_amount": 2878.20,
            "source_count": 2,
            "source_po_numbers": ["4007211392", "4007211450"],
            "source_files": ["po1.pdf", "po2.pdf"],
            "status": "Merged",
        }],
    )

    try:
        response = asyncio.run(dispatch_ipc_request({
            "id": 7,
            "method": "GET",
            "path": f"/api/batches/{batch['batch_id']}/export/xlsx",
            "files": [],
        }))

        workbook_bytes = base64.b64decode(response["body_base64"])
        assert response["status"] == 200
        assert workbook_bytes.startswith(b"PK")
        with zipfile.ZipFile(io.BytesIO(workbook_bytes)) as archive:
            assert archive.testzip() is None
        workbook = load_workbook(io.BytesIO(workbook_bytes), data_only=True)
        assert workbook.sheetnames == ["All Merged Products"]
        assert workbook.active["A2"].value == "2603983"
        assert workbook.active["J2"].value == 2878.2
        workbook.close()
    finally:
        BATCH_STORE.pop(batch["batch_id"], None)
