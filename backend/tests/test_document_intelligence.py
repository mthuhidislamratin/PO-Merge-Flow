import asyncio
import fitz
import json
import pytest

from app.api.routes.batches import (
    analyze_supplier_training_upload,
    analyze_uploaded_document,
    preview_supplier_training_upload,
)
from app.services.document_intelligence import analyze_document
from app.services.learned_parser import extract_learned_rows
from app.services.supplier_learning import (
    _upgrade_registry,
    clone_supplier_template,
    delete_supplier_template,
    edit_supplier_template,
    fingerprint_id,
    get_registry_summary,
    match_and_observe_fingerprint,
    register_supplier_template,
    set_supplier_enabled,
)
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers
from io import BytesIO


@pytest.fixture(autouse=True)
def isolate_learned_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.services.supplier_learning.LEARNED_REGISTRY_PATH",
        tmp_path / "learned_supplier_registry.json",
    )


def _make_pdf(text: str) -> bytes:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((40, 50), text)
    content = document.tobytes()
    document.close()
    return content


def test_identifies_known_supplier_selects_legacy_parser_and_returns_confidences():
    pdf = _make_pdf(
        """Fresh Foods Ltd
ORDER NO : PO000826090116
S/L BARCODE ITEM NAME ORD QTY TP TOTAL VAT UNIT VAT NET PRICE NET AMOUNT MRP
1
A008602
Maxell Battery
12 120.65 217.17 18.10 138.75 1,665.00 185.00
TOTAL: 217.17 1,665.00"""
    )

    result = analyze_document(pdf, "fresh-po.pdf")

    assert result["supplier"]["supplier"] == "Fresh"
    assert result["supplier"]["status"] == "SUPPORTED"
    assert result["supplier"]["confidence"] >= 70
    assert "ORD QTY found" in result["supplier"]["detectionReasons"]
    assert result["parser"]["selected"] == "fresh"
    assert result["pageCount"] == 1
    assert set(result["confidence"]) >= {
        "supplierConfidence",
        "tableConfidence",
        "columnConfidence",
        "totalConfidence",
        "overallConfidence",
    }


def test_unknown_supplier_candidate_is_automatically_activated():
    pdf = _make_pdf(
        """PURCHASE ORDER
PO Number ZZ-4900221
Line SKU Product Description Qty UOM VAT Net Amount
1 XQ-918 Lamp 10 PCS 4.00 44.00
Grand Total 44.00"""
    )

    result = analyze_document(pdf, "unknown-po.pdf")

    assert result["supplier"]["status"] == "SUPPORTED"
    assert result["supplier"]["supplier"].startswith("Unknown Supplier ")
    assert result["detectedColumns"]
    assert result["possibleHeaders"]
    assert result["parserCandidateReport"]["sampleRows"]
    assert result["parserCandidateReport"]["parserName"] == "UnknownSupplier_v1"
    assert result["parserCandidateReport"]["requiresHumanValidation"] is False
    assert result["parserCandidateReport"]["publicationAllowed"] is True
    assert result["parserCandidateReport"]["activation"]["status"] == "activated"
    assert result["parserCandidateReport"]["activation"]["automaticallyActivated"] is True
    assert result["learning"]["status"] == "registered_match"
    assert result["learning"]["candidateId"] is None
    assert result["parser"]["selected"] == "learned_layout"
    assert result["parser"]["rowsExtracted"] == 1
    assert result["confidence"]["requiresHumanReview"] is True
    assert result["fingerprint"]["headerKeywords"]
    assert result["fingerprint"]["columnNames"]
    assert "tableLayout" in result["fingerprint"]
    assert get_registry_summary()["candidates"] == []
    assert get_registry_summary()["health"]["activeSuppliers"] == 1


def test_candidate_without_required_mappings_stays_unknown():
    result = analyze_document(
        _make_pdf("PURCHASE ORDER\nSKU Barcode Unit Price Total Amount\n1 A-100 12.00 24.00"),
        "unmapped-po.pdf",
    )

    assert result["supplier"]["status"] == "UNKNOWN"
    assert result["parserCandidateReport"]["activation"]["status"] == "not_activated"
    assert "description and quantity" in result["parserCandidateReport"]["activation"]["reason"]
    assert result["learning"]["candidateId"]
    assert get_registry_summary()["suppliers"] == []


def test_supplier_training_analysis_explicitly_observes_unknown_layout():
    upload = UploadFile(
        filename="unknown.pdf",
        file=BytesIO(_make_pdf("Purchase Order\nSKU Description Quantity\n1 SKU-1 Sample 3")),
        headers=Headers({"content-type": "application/pdf"}),
    )

    result = asyncio.run(analyze_supplier_training_upload([upload]))

    assert result["learning"]["status"] == "registered_match"
    registry = get_registry_summary()
    assert registry["candidates"] == []
    assert len(registry["suppliers"]) == 1
    assert registry["statistics"]["totalPdfsProcessed"] == 0
    assert registry["statistics"]["unknownPdfsEncountered"] == 0


def test_training_can_add_and_activate_a_supplier_without_an_approval_step():
    upload = UploadFile(
        filename="fresh-supplier-po.pdf",
        file=BytesIO(_make_pdf(
            """Fresh Foods Ltd
ORDER NO : PO000826090116
S/L BARCODE ITEM NAME ORD QTY TP TOTAL VAT UNIT VAT NET PRICE NET AMOUNT MRP
1 A008602 Maxell Battery 12 120.65 217.17 18.10 138.75 1,665.00 185.00"""
        )),
        headers=Headers({"content-type": "application/pdf"}),
    )

    analysis = asyncio.run(analyze_supplier_training_upload([upload]))

    assert analysis["supplier"]["status"] == "SUPPORTED"
    assert analysis["learning"]["candidateId"]
    columns = analysis["fingerprint"]["columnNames"]
    description_column = next(column for column in columns if column.casefold() == "item name")
    quantity_column = next(column for column in columns if column.casefold() == "ord qty")
    supplier = register_supplier_template(
        analysis["learning"]["fingerprintId"],
        "Fresh Direct",
        {
            "article_description": description_column,
            "quantity": quantity_column,
        },
    )

    assert supplier["lifecycleStatus"] == "Approved"
    assert supplier["enabled"] is True
    assert get_registry_summary()["health"]["activeSuppliers"] == 1


def test_registry_schema_v1_migration_backfills_history_and_statistics():
    registry = _upgrade_registry({
        "schema_version": 1,
        "suppliers": [{
            "id": "legacy-id",
            "supplierId": "legacy",
            "supplierName": "Legacy Supplier",
            "parserVersion": "1.0",
            "parserId": "learned_layout",
            "fingerprint": {"columnNames": ["SKU"]},
            "columnMappings": {"article_description": "Description", "quantity": "Qty"},
            "successCount": 3,
            "totalMatches": 4,
            "successRate": 75,
            "lastSeen": "2025-01-02",
            "firstSeen": "2024-01-01",
            "createdAt": "2024-01-01",
        }],
        "candidates": [{"observations": 2}],
        "statistics": {
            "totalPdfsProcessed": 6,
            "unknownPdfsEncountered": 2,
            "recognizedPdfs": 3,
        },
    })

    assert registry["schema_version"] == 2
    assert registry["suppliers"][0]["enabled"] is True
    assert registry["suppliers"][0]["versionHistory"][0]["action"] == "migrated"
    assert registry["statistics"]["suppliersLearned"] == 1
    assert registry["statistics"]["failedRecognitions"] == 1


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
        (400, 740, "Grand Total"),
        (535, 740, "102.00"),
    ):
        page.insert_text((x, y), text)
    content = document.tobytes()
    document.close()
    return content


def test_training_preview_extracts_rows_without_saving_or_observing_candidate():
    upload = UploadFile(
        filename="mango-training.pdf",
        file=BytesIO(_make_mapped_pdf()),
        headers=Headers({"content-type": "application/pdf"}),
    )
    mappings = {
        "article_code": "SKU",
        "article_description": "Description",
        "quantity": "Qty",
        "uom": "UOM",
        "purchase_price": "Unit Price",
        "total_amount": "Amount",
    }

    result = asyncio.run(
        preview_supplier_training_upload([upload], json.dumps(mappings))
    )

    assert result["parser"]["selected"] == "training_preview"
    assert result["parser"]["rowsExtracted"] == 1
    assert result["rows"][0]["article_code"] == "M-100"
    assert result["rows"][0]["article_description"] == "Fresh mango box"
    assert result["rows"][0]["quantity"] == 4
    assert result["rows"][0]["total_amount"] == 102
    assert result["learning"] is None
    registry = get_registry_summary()
    assert registry["candidates"] == []
    assert registry["statistics"]["totalPdfsProcessed"] == 0


def test_registered_fingerprint_auto_selects_learned_parser_and_tracks_outcome():
    pdf = _make_mapped_pdf()
    initial = analyze_document(pdf, "mango-first.pdf")

    assert initial["supplier"]["status"] == "SUPPORTED"
    assert initial["supplier"]["supplier"] == "Mango Traders"
    assert initial["parserCandidateReport"]["activation"]["automaticallyActivated"] is True
    assert {"Description", "Qty", "SKU"}.issubset(set(initial["fingerprint"]["columnNames"]))
    assert initial["parserCandidateReport"]["activation"]["columnMappings"]["uom"] == "UOM"
    mappings = initial["parserCandidateReport"]["activation"]["columnMappings"]

    learned = analyze_document(pdf, "mango-repeat.pdf")

    assert learned["learning"]["status"] == "registered_match"
    assert learned["learning"]["similarity"] >= 84
    assert learned["supplier"]["supplier"] == "Mango Traders"
    assert learned["parser"]["selected"] == "learned_layout"
    assert learned["parser"]["rowsExtracted"] == 1
    assert learned["rows"][0]["article_code"] == "M-100"
    assert learned["rows"][0]["article_description"] == "Fresh mango box"
    assert learned["rows"][0]["quantity"] == 4
    assert learned["rows"][0]["total_amount"] == 102

    from app.services.supplier_learning import get_registry_summary

    template = get_registry_summary()["suppliers"][0]
    assert template["totalMatches"] == 2
    assert template["successRate"] == 100

    changed_fingerprint = {
        **initial["fingerprint"],
        "supplierIdentityClues": ["different supplier"],
        "suggestedName": "Different Supplier",
        "tableLayout": {
            **initial["fingerprint"]["tableLayout"],
            "pageCount": 4,
            "alignedXAnchors": 100,
        },
    }
    assert fingerprint_id(changed_fingerprint) == fingerprint_id({
        **changed_fingerprint,
        "tableLayout": {
            **changed_fingerprint["tableLayout"],
            "pageCount": 1,
            "alignedXAnchors": 2,
        },
    })
    second_candidate = match_and_observe_fingerprint(changed_fingerprint, "Different Supplier")
    second_version = register_supplier_template(
        second_candidate["fingerprintId"],
        "Mango Traders",
        mappings,
    )
    assert second_version["parserVersion"] == "2.0"


def test_registry_management_versions_templates_and_hot_reloads_without_restart():
    pdf = _make_mapped_pdf()
    mappings = {
        "article_code": "SKU",
        "article_description": "Description",
        "quantity": "Qty",
        "uom": "UOM",
        "purchase_price": "Unit Price",
        "total_amount": "Amount",
    }
    initial = analyze_document(
        pdf,
        "mango-training.pdf",
        preview_mappings=mappings,
    )
    candidate = match_and_observe_fingerprint(
        initial["fingerprint"],
        "Mango Traders",
        observe_unknown=True,
    )
    registered = register_supplier_template(
        candidate["fingerprintId"],
        "Mango Traders",
        mappings,
    )
    supplier_id = registered["id"]

    registry = get_registry_summary()
    assert registry["suppliers"][0]["fingerprint"] == initial["fingerprint"]
    assert registry["suppliers"][0]["columnMappings"] == mappings
    assert registry["suppliers"][0]["parserMetadata"]["parserId"] == "learned_layout"
    assert registry["suppliers"][0]["versionHistory"][0]["version"] == "1.0"
    assert registry["statistics"]["suppliersLearned"] == 1

    learned = analyze_document(pdf, "mango-after-registration.pdf")
    assert learned["learning"]["status"] == "registered_match"
    assert learned["parser"]["selected"] == "learned_layout"
    assert learned["rows"][0]["article_code"] == "M-100"

    set_supplier_enabled(supplier_id, False)
    disabled = analyze_document(pdf, "mango-disabled.pdf")
    assert disabled["learning"]["status"] != "registered_match"

    set_supplier_enabled(supplier_id, True)
    enabled_again = analyze_document(pdf, "mango-enabled.pdf")
    assert enabled_again["learning"]["status"] == "registered_match"

    edited = edit_supplier_template(supplier_id, "Mango Wholesale", mappings)
    assert edited["parserVersion"] == "2.0"
    assert edited["versionHistory"][-1]["action"] == "edited"

    clone = clone_supplier_template(supplier_id, "Mango Wholesale Copy")
    assert clone["parserVersion"] == "1.0"
    assert clone["totalMatches"] == 0
    assert clone["fingerprint"] == edited["fingerprint"]
    assert get_registry_summary()["statistics"]["suppliersLearned"] == 1

    delete_supplier_template(clone["id"])
    assert all(item["id"] != clone["id"] for item in get_registry_summary()["suppliers"])

    stats = get_registry_summary()["statistics"]
    assert stats["totalPdfsProcessed"] == 4
    assert stats["unknownPdfsEncountered"] == 2
    assert stats["recognizedPdfs"] == 2
    assert stats["failedRecognitions"] == 2
    assert stats["recognitionRate"] == 50
    assert get_registry_summary()["health"]["activeSuppliers"] == 1


def test_learned_extractor_uses_ocr_word_geometry_for_scanned_pages():
    document = fitz.open()
    document.new_page()
    pdf = document.tobytes()
    document.close()
    texts = [
        (40, 80, "SKU"),
        (120, 80, "Description"),
        (350, 80, "Qty"),
        (40, 110, "M-200"),
        (120, 110, "Apple crate"),
        (350, 110, "3"),
    ]
    ocr_words = [(x, y, x + 24, y + 10, text) for x, y, text in texts]

    rows = extract_learned_rows(
        pdf,
        "scanned.pdf",
        {
            "columnMappings": {
                "article_code": "SKU",
                "article_description": "Description",
                "quantity": "Qty",
            },
        },
        [{"page_number": 1, "ocr_used": True, "ocr_words": ocr_words, "text": "PO-123"}],
    )

    assert len(rows) == 1
    assert rows[0]["article_code"] == "M-200"
    assert rows[0]["article_description"] == "Apple crate"
    assert rows[0]["quantity"] == 3


def test_plain_text_pdf_does_not_require_ocr():
    result = analyze_document(_make_pdf("Purchase Order\nSKU Description Quantity\n1 SKU-1 Sample 3"), "plain.pdf")

    assert result["documentType"] == "text"
    assert result["ocr"]["status"] == "not_needed"


def test_analyze_endpoint_rejects_non_pdf_and_returns_intelligence_for_pdf():
    invalid = UploadFile(
        filename="not.pdf",
        file=BytesIO(b"not a pdf"),
        headers=Headers({"content-type": "application/pdf"}),
    )
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(analyze_uploaded_document(invalid))
    assert exc_info.value.status_code == 400

    upload = UploadFile(
        filename="unknown.pdf",
        file=BytesIO(_make_pdf("Purchase Order\nSKU Description Quantity\n1 SKU-1 Sample 3")),
        headers=Headers({"content-type": "application/pdf"}),
    )
    result = asyncio.run(analyze_uploaded_document(upload))
    assert result["documentType"] == "text"
    assert result["supplier"]["status"] == "SUPPORTED"
    assert result["parserCandidateReport"]["activation"]["automaticallyActivated"] is True
