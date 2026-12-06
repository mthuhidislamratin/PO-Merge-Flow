import asyncio
from decimal import Decimal

import fitz
import pytest

import app.services.supplier_learning as supplier_learning
from app.api.routes.batches import get_consolidated_rows, process_batch, recalculate_grouped_values
from app.core.store import BATCH_STORE, create_batch


@pytest.fixture(autouse=True)
def isolate_learned_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(
        supplier_learning,
        "LEARNED_REGISTRY_PATH",
        tmp_path / "learned_supplier_registry.json",
    )


def _make_po_pdf(footer_vat: str | None, footer_amount: str | None) -> bytes:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((40, 50), "PO Number PO100001")
    text = """Sl. No. Article Article Description PO Qty UOM Pur. Price Unit VAT Net Price Total VAT Total Amount
1
2814185
Sample Product
12 EA 10.00 1.00 11.00 1.00 100.00"""
    if footer_vat is not None and footer_amount is not None:
        text += f"""
Net VAT Value
{footer_vat}
Net PO. Value
{footer_amount}
Amount in Words: One hundred only"""
    page.insert_text((40, 90), text)
    pdf_bytes = document.tobytes()
    document.close()
    return pdf_bytes


def test_batch_summary_uses_each_po_footer_totals_and_falls_back_when_missing():
    batch = create_batch([
        {
            "filename": "first.pdf",
            "content": _make_po_pdf("9.50", "90.00"),
        },
        {
            "filename": "second.pdf",
            "content": _make_po_pdf("4.00", "40.00"),
        },
        {
            "filename": "third.pdf",
            "content": _make_po_pdf(None, None),
        },
    ])

    try:
        process_batch(batch["batch_id"])

        assert batch["status"] == "completed"
        assert len(batch["source_rows"]) == 3
        assert batch["summary"]["total_vat"] == Decimal("14.50")
        assert batch["summary"]["total_amount"] == Decimal("230.00")
        assert sum(
            (row["total_amount"] for row in batch["source_rows"]),
            Decimal("0"),
        ) == Decimal("300.00")
        recalculated = asyncio.run(recalculate_grouped_values(batch["batch_id"]))
        assert recalculated["summary"]["total_vat"] == Decimal("14.50")
        assert recalculated["summary"]["total_amount"] == Decimal("230.00")
    finally:
        BATCH_STORE.pop(batch["batch_id"], None)


def test_batch_keeps_processing_valid_documents_when_another_pdf_is_unreadable():
    batch = create_batch([
        {"filename": "broken.pdf", "content": b"not a PDF"},
        {"filename": "valid.pdf", "content": _make_po_pdf(None, None)},
    ])

    try:
        process_batch(batch["batch_id"])

        assert batch["status"] == "completed"
        assert len(batch["source_rows"]) == 1
        assert batch["file_results"][0]["error"]
        assert batch["file_results"][0]["document_type"] == "unreadable"
        assert batch["file_results"][1]["row_count"] == 1
    finally:
        BATCH_STORE.pop(batch["batch_id"], None)


def test_consolidated_rows_can_include_exact_po_sources_and_recalculate_totals():
    batch = create_batch([])
    batch["source_rows"] = [
        {
            "row_id": "row-1",
            "article_code": "ITEM-1",
            "article_description": "Sample item",
            "quantity": Decimal("3"),
            "po_number": "PO-100",
            "total_vat": Decimal("3"),
            "total_amount": Decimal("33"),
        },
        {
            "row_id": "row-2",
            "article_code": "ITEM-1",
            "article_description": "Sample item",
            "quantity": Decimal("5"),
            "po_number": "PO-200",
            "total_vat": Decimal("5"),
            "total_amount": Decimal("55"),
        },
        {
            "row_id": "row-3",
            "article_code": "ITEM-2",
            "article_description": "Another item",
            "quantity": Decimal("2"),
            "po_number": "PO-300",
            "total_vat": Decimal("2"),
            "total_amount": Decimal("22"),
        },
    ]

    try:
        result = asyncio.run(get_consolidated_rows(
            batch["batch_id"],
            include_source_po=["PO-100", "PO-300"],
        ))

        assert [row["article_code"] for row in result["rows"]] == ["ITEM-1", "ITEM-2"]
        assert result["rows"][0]["quantity"] == Decimal("3")
        assert result["rows"][0]["source_po_numbers"] == ["PO-100"]
        assert result["summary"]["total_quantity"] == Decimal("5")
        assert result["summary"]["total_amount"] == Decimal("55")
        assert result["summary"]["source_rows"] == 2

        no_sources = asyncio.run(get_consolidated_rows(
            batch["batch_id"],
            include_source_po=[],
        ))
        assert no_sources["rows"] == []
        assert no_sources["summary"]["source_rows"] == 0
    finally:
        BATCH_STORE.pop(batch["batch_id"], None)
