from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app.core.config import MAX_BATCH_FILES, MAX_UPLOAD_BYTES
from app.core.store import BATCH_STORE, clear_batches, create_batch, get_batch, update_batch
from app.services.consolidator import build_consolidated_rows, summarize_rows
from app.services.document_intelligence import analyze_document
from app.services.exporters import export_rows_csv, export_rows_json, export_rows_pdf, export_rows_xlsx
from app.services.file_service import cleanup_temp_files, read_document_bytes, validate_upload_files
from app.services.header_validation import validate_common_header
from app.services.registry_store import RegistryWriteConflict
from app.services.supplier_learning import (
    archive_supplier_template,
    clone_supplier_template,
    delete_supplier_template,
    edit_supplier_template,
    get_recognition_analytics,
    get_registry_diagnostics,
    get_registry_summary,
    get_training_queue,
    record_analysis_statistics,
    register_supplier_template,
    reject_training_candidate,
    rollback_supplier_version,
    set_supplier_enabled,
)

router = APIRouter(prefix="/api", tags=["batches"])
logger = logging.getLogger(__name__)


@router.post("/reset")
async def reset_backend():
    temp_paths = [
        item["temp_path"]
        for batch in BATCH_STORE.values()
        for item in batch.get("files", [])
        if item.get("temp_path")
    ]
    cleared_batches = clear_batches()
    cleanup_temp_files(temp_paths)
    return {"status": "cleared", "cleared_batches": cleared_batches}


@router.post("/batches")
async def upload_batch(files: list[UploadFile] = File(...)):
    if not files or len(files) > MAX_BATCH_FILES:
        raise HTTPException(status_code=400, detail=f"A batch must contain between 1 and {MAX_BATCH_FILES} PDF files.")
    try:
        file_payloads = validate_upload_files(files, stream_to_disk=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    batch = create_batch(file_payloads)
    return {
        "batch_id": batch["batch_id"],
        "files_received": len(file_payloads),
        "total_bytes": sum(item["size_bytes"] for item in file_payloads),
        "status": "uploaded",
        "progress": 0,
        "header_template_file": file_payloads[0]["filename"] if file_payloads else None,
    }


@router.get("/batches/{batch_id}/header-validation")
async def validate_batch_header(batch_id: str):
    batch = get_batch(batch_id)
    validation = validate_common_header(batch["files"])
    batch["header_template_valid"] = validation.get("valid", False)
    batch["header_template_fields"] = validation.get("fields", {})
    batch["header_validation"] = validation
    update_batch(batch_id, **batch)
    return validation


@router.post("/batches/{batch_id}/process")
async def start_processing(batch_id: str, background_tasks: BackgroundTasks):
    batch = get_batch(batch_id)
    batch["status"] = "processing"
    update_batch(batch_id, status="processing")

    background_tasks.add_task(process_batch, batch_id)
    return {
        "batch_id": batch_id,
        "status": "processing",
        "message": "Processing started in the background.",
    }


@router.get("/batches/{batch_id}/status")
async def get_batch_status(batch_id: str):
    batch = get_batch(batch_id)
    return {
        "batch_id": batch_id,
        "status": batch.get("status"),
        "progress": batch.get("progress", 0),
        "summary": batch.get("summary"),
        "source_rows": len(batch.get("source_rows", [])),
        "consolidated_rows": len(batch.get("consolidated_rows", [])),
        "files_received": len(batch.get("files", [])),
        "files_processed": len(batch.get("file_results", [])),
        "document_results": [
            {
                "filename": result["filename"],
                "supplier": result.get("supplier"),
                "document_type": result.get("document_type"),
                "confidence": result.get("confidence"),
                "parser": result.get("parser"),
                "row_count": result["row_count"],
                "error": result.get("error"),
            }
            for result in batch.get("file_results", [])
        ],
        "files_without_rows": [
            result["filename"]
            for result in batch.get("file_results", [])
            if result["row_count"] == 0
        ],
        "message": batch.get("error") or (
            "Processing completed with file errors."
            if any(result.get("error") for result in batch.get("file_results", []))
            else "Processing in progress."
        ),
    }


@router.post("/intelligence/analyze")
async def analyze_uploaded_document(file: UploadFile = File(...)):
    filename = file.filename or "purchase-order.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files can be analyzed.")
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The uploaded PDF is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"PDF exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB per-file limit.")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="The uploaded file does not have a valid PDF signature.")
    try:
        return analyze_document(content, filename)
    except RegistryWriteConflict:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/intelligence/training/analyze")
async def analyze_supplier_training_upload(
    files: list[UploadFile] = File(...),
    supplier_id: str | None = None,
):
    if len(files) != 1:
        raise HTTPException(status_code=400, detail="Supplier training requires exactly one PDF.")
    file = files[0]
    filename = file.filename or "supplier-training.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files can be used for supplier training.")
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The training PDF is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"PDF exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB per-file limit.")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="The uploaded file does not have a valid PDF signature.")
    try:
        return analyze_document(
            content,
            filename,
            observe_unknown=True,
            force_candidate=True,
            record_statistics=False,
        )
    except RegistryWriteConflict:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/intelligence/training/preview")
async def preview_supplier_training_upload(
    files: list[UploadFile] = File(...),
    column_mappings: str = Query(..., max_length=4096),
):
    if len(files) != 1:
        raise HTTPException(status_code=400, detail="Supplier training preview requires exactly one PDF.")
    try:
        mappings = json.loads(column_mappings)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Column mappings must be valid JSON.") from exc
    if not isinstance(mappings, dict):
        raise HTTPException(status_code=400, detail="Column mappings must be a JSON object.")

    file = files[0]
    filename = file.filename or "supplier-training.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files can be previewed for supplier training.")
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The training PDF is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"PDF exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB per-file limit.")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="The uploaded file does not have a valid PDF signature.")
    try:
        return analyze_document(
            content,
            filename,
            record_statistics=False,
            preview_mappings=mappings,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/intelligence/registry")
async def get_supplier_learning_registry():
    try:
        return get_registry_summary()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/intelligence/registry/diagnostics")
async def get_supplier_registry_diagnostics():
    return get_registry_diagnostics()


@router.get("/intelligence/registry/analytics")
async def get_supplier_recognition_analytics(limit: int = 100):
    try:
        return get_recognition_analytics(limit)
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/intelligence/registry/training-queue")
async def get_supplier_training_queue(status: str | None = None):
    try:
        return {"items": get_training_queue(status)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/intelligence/registry/training-queue/{candidate_id}/reject")
async def reject_supplier_training_candidate(candidate_id: str, payload: dict[str, Any] | None = None):
    try:
        return reject_training_candidate(candidate_id, (payload or {}).get("note"))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/intelligence/registry/register")
async def register_supplier_learning_template(payload: dict[str, Any]):
    try:
        return register_supplier_template(
            candidate_fingerprint_id=payload.get("candidateFingerprintId", ""),
            supplier_name=payload.get("supplierName", ""),
            column_mappings=payload.get("columnMappings", {}),
            supplier_id=payload.get("supplierId"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.put("/intelligence/registry/suppliers/{supplier_id}")
async def edit_supplier_learning_template(supplier_id: str, payload: dict[str, Any]):
    try:
        return edit_supplier_template(
            supplier_id=supplier_id,
            supplier_name=payload.get("supplierName", ""),
            column_mappings=payload.get("columnMappings", {}),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/intelligence/registry/suppliers/{supplier_id}/clone")
async def clone_supplier_learning_template(supplier_id: str, payload: dict[str, Any]):
    try:
        return clone_supplier_template(supplier_id, payload.get("supplierName", ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.patch("/intelligence/registry/suppliers/{supplier_id}/enabled")
async def update_supplier_learning_enabled(supplier_id: str, payload: dict[str, Any]):
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="The enabled field must be true or false.")
    try:
        return set_supplier_enabled(supplier_id, enabled)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/intelligence/registry/suppliers/{supplier_id}/archive")
async def archive_supplier_learning_template(supplier_id: str):
    try:
        return archive_supplier_template(supplier_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/intelligence/registry/suppliers/{supplier_id}/versions")
async def get_supplier_learning_versions(supplier_id: str):
    try:
        supplier = next(
            (
                item for item in get_registry_summary()["suppliers"]
                if supplier_id in {item["id"], item["supplierId"]}
            ),
            None,
        )
        if supplier is None:
            raise HTTPException(status_code=404, detail="Supplier was not found.")
        return {
            "supplierId": supplier["supplierId"],
            "versions": supplier["versionHistory"],
            "versionMetrics": supplier.get("versionMetrics", {}),
        }
    except HTTPException:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/intelligence/registry/suppliers/{supplier_id}/rollback")
async def rollback_supplier_learning_template(supplier_id: str, payload: dict[str, Any]):
    version = payload.get("version")
    if not isinstance(version, (str, int)):
        raise HTTPException(status_code=400, detail="Provide the supplier version to restore.")
    try:
        return rollback_supplier_version(supplier_id, str(version))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.delete("/intelligence/registry/suppliers/{supplier_id}")
async def delete_supplier_learning_template(supplier_id: str):
    try:
        delete_supplier_template(supplier_id)
        return {"deleted": True, "supplierId": supplier_id}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/batches/{batch_id}/intelligence")
async def get_batch_intelligence(batch_id: str):
    batch = get_batch(batch_id)
    return {
        "batch_id": batch_id,
        "documents": batch.get("intelligence_results", []),
    }


@router.get("/batches/{batch_id}/source-rows")
async def get_source_rows(batch_id: str):
    batch = get_batch(batch_id)
    return {"batch_id": batch_id, "rows": batch.get("source_rows", [])}


@router.get("/batches/{batch_id}/consolidated")
async def get_consolidated_rows(
    batch_id: str,
    include_source_po: list[str] | None = Query(default=None),
):
    batch = get_batch(batch_id)
    if include_source_po is not None:
        included_sources = {
            source.strip().casefold()
            for source in include_source_po
            if source.strip()
        }
        source_rows = [
            row
            for row in batch.get("source_rows", [])
            if str(row.get("po_number") or "N/A").strip().casefold() in included_sources
        ]
        rows = build_consolidated_rows(source_rows)
        summary = summarize_rows(rows)
        summary["source_rows"] = len(source_rows)
        return {"batch_id": batch_id, "rows": rows, "summary": summary}
    return {"batch_id": batch_id, "rows": batch.get("consolidated_rows", [])}


@router.put("/batches/{batch_id}/source-rows/{row_id}")
async def edit_source_row(batch_id: str, row_id: str, payload: dict[str, Any]):
    batch = get_batch(batch_id)
    for row in batch["source_rows"]:
        if row.get("row_id") == row_id:
            row.update(payload)
            batch["status"] = "updated"
            update_batch(batch_id, source_rows=batch["source_rows"], status="updated")
            return {"batch_id": batch_id, "row_id": row_id, "updated": True, "row": row}
    raise HTTPException(status_code=404, detail="Row not found")


@router.post("/batches/{batch_id}/recalculate")
async def recalculate_grouped_values(batch_id: str):
    batch = get_batch(batch_id)
    rows = batch.get("source_rows", [])
    consolidated = build_consolidated_rows(rows)
    summary = summarize_rows(consolidated)
    summary["source_rows"] = len(rows)
    document_totals = batch.get("document_totals", {})
    for field in ("total_vat", "total_amount"):
        if field in document_totals:
            summary[field] = document_totals[field]
    batch["consolidated_rows"] = consolidated
    batch["summary"] = summary
    batch["status"] = "completed"
    update_batch(batch_id, consolidated_rows=consolidated, summary=summary, status="completed")
    return {"batch_id": batch_id, "rows": consolidated, "summary": summary}


@router.get("/batches/{batch_id}/export/xlsx")
async def export_xlsx(batch_id: str):
    batch = get_batch(batch_id)
    data = export_rows_xlsx(batch.get("consolidated_rows", []))
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": "attachment; filename=consolidated.xlsx"})


@router.get("/batches/{batch_id}/export/csv")
async def export_csv(batch_id: str):
    batch = get_batch(batch_id)
    data = export_rows_csv(batch.get("consolidated_rows", []))
    return Response(data, media_type="text/csv", headers={"Content-Disposition": "attachment; filename=consolidated.csv"})


@router.get("/batches/{batch_id}/export/json")
async def export_json(batch_id: str):
    batch = get_batch(batch_id)
    data = export_rows_json(batch.get("consolidated_rows", []))
    return Response(data, media_type="application/json", headers={"Content-Disposition": "attachment; filename=consolidated.json"})


@router.get("/batches/{batch_id}/export/pdf")
async def export_pdf(batch_id: str):
    batch = get_batch(batch_id)
    data = export_rows_pdf(batch.get("consolidated_rows", []))
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": "attachment; filename=consolidated.pdf"})


def process_batch(batch_id: str):
    batch = get_batch(batch_id)
    rows: list[dict[str, Any]] = []
    file_results: list[dict[str, Any]] = []
    total_vat = Decimal("0")
    total_amount = Decimal("0")
    try:
        batch["status"] = "processing"
        batch["progress"] = 10
        batch["intelligence_results"] = []
        update_batch(batch_id, status="processing", progress=10, file_results=file_results)

        total_files = len(batch["files"])
        for file_index, file in enumerate(batch["files"], start=1):
            document_bytes: bytes | None = None
            try:
                document_bytes = read_document_bytes(file)
                analysis = analyze_document(
                    document_bytes,
                    file["filename"],
                    observe_unknown=True,
                )
            except Exception as exc:
                logger.exception("Could not analyze PDF %s in batch %s.", file["filename"], batch_id)
                record_analysis_statistics(
                    recognized=False,
                    failed=True,
                    result="analysis_failed",
                )
                file_result = {
                    "filename": file["filename"],
                    "page_count": 0,
                    "row_count": 0,
                    "supplier": {"supplier": None, "status": "UNKNOWN", "confidence": 0.0, "detectionReasons": []},
                    "document_type": "unreadable",
                    "confidence": {
                        "supplierConfidence": 0.0,
                        "tableConfidence": 0.0,
                        "columnConfidence": 0.0,
                        "totalConfidence": 0.0,
                        "overallConfidence": 0.0,
                        "requiresHumanReview": True,
                        "method": "Analysis failed before confidence scoring.",
                    },
                    "parser": {"selected": None, "rowsExtracted": 0, "fallbackUsed": False},
                    "error": str(exc),
                }
                file_results.append(file_result)
                batch.setdefault("intelligence_results", []).append(file_result)
                progress = int((file_index / max(total_files, 1)) * 70)
                update_batch(
                    batch_id,
                    progress=progress,
                    file_results=file_results,
                    intelligence_results=batch["intelligence_results"],
                )
                continue
            finally:
                document_bytes = None
            first_file_row = len(rows)
            rows.extend(analysis["rows"])
            file_rows = rows[first_file_row:]
            file_row_count = len(file_rows)
            footer_totals = {
                field: Decimal(value)
                for field, value in analysis["footerTotals"].items()
            }
            total_vat += footer_totals.get(
                "total_vat",
                sum((row["total_vat"] for row in file_rows), Decimal("0")),
            )
            total_amount += footer_totals.get(
                "total_amount",
                sum((row["total_amount"] for row in file_rows), Decimal("0")),
            )

            file_results.append({
                "filename": file["filename"],
                "page_count": analysis["pageCount"],
                "row_count": file_row_count,
                "supplier": analysis["supplier"],
                "document_type": analysis["documentType"],
                "confidence": analysis["confidence"],
                "parser": analysis["parser"],
            })
            intelligence_result = {key: value for key, value in analysis.items() if key != "rows"}
            batch.setdefault("intelligence_results", []).append(intelligence_result)

            progress = int((file_index / max(total_files, 1)) * 70)
            batch["progress"] = progress
            update_batch(
                batch_id,
                progress=progress,
                file_results=file_results,
                intelligence_results=batch["intelligence_results"],
            )

        consolidated = build_consolidated_rows(rows)
        summary = summarize_rows(consolidated)
        summary["source_rows"] = len(rows)
        summary["total_vat"] = total_vat
        summary["total_amount"] = total_amount
        batch["source_rows"] = rows
        batch["consolidated_rows"] = consolidated
        batch["summary"] = summary
        batch["document_totals"] = {
            "total_vat": total_vat,
            "total_amount": total_amount,
        }
        batch["status"] = "completed"
        batch["progress"] = 100
        batch["error"] = None
        batch["updated_at"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
        BATCH_STORE[batch_id] = batch
        update_batch(
            batch_id,
            source_rows=rows,
            consolidated_rows=consolidated,
            summary=summary,
            document_totals=batch["document_totals"],
            file_results=file_results,
            intelligence_results=batch.get("intelligence_results", []),
            status="completed",
            progress=100,
            error=None,
        )
    except Exception as exc:
        batch["status"] = "failed"
        batch["error"] = str(exc)
        batch["progress"] = 0
        BATCH_STORE[batch_id] = batch
        update_batch(batch_id, status="failed", error=str(exc), progress=0)
    finally:
        temp_paths = [item.get("temp_path") for item in batch.get("files", []) if item.get("temp_path")]
        cleanup_temp_files(temp_paths)
