from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from app.services.exporters import export_rows_pdf, export_rows_xlsx


def test_xlsx_export_contains_only_the_merged_products_report():
    rows = [
        {
            "article_code": "2603983",
            "article_description": "Orchid Air Freshener",
            "quantity": Decimal("18"),
            "uom": "EA",
            "purchase_price": Decimal("139.04"),
            "unit_vat": Decimal("20.86"),
            "net_price": Decimal("159.90"),
            "mrp": Decimal("190"),
            "total_vat": Decimal("375.41"),
            "total_amount": Decimal("2878.20"),
            "source_count": 2,
            "source_po_numbers": ["4007211392", "4007211450"],
            "source_files": ["po1.pdf", "po2.pdf"],
            "status": "Merged",
        },
        {
            "article_code": "2604668",
            "article_description": "Air King Mist",
            "quantity": Decimal("5"),
            "uom": "EA",
            "purchase_price": Decimal("42.39"),
            "unit_vat": Decimal("6.36"),
            "net_price": Decimal("48.75"),
            "mrp": Decimal("75"),
            "total_vat": Decimal("75"),
            "total_amount": Decimal("600"),
            "source_count": 1,
            "source_po_numbers": ["4007211392"],
            "source_files": ["po1.pdf"],
            "status": "Single",
        },
    ]

    workbook = load_workbook(BytesIO(export_rows_xlsx(rows)), data_only=True)

    assert workbook.sheetnames == ["All Merged Products"]
    sheet = workbook["All Merged Products"]
    assert [cell.value for cell in sheet[1]] == [
        "Article Code",
        "Description",
        "Total Quantity",
        "UOM",
        "Unit Price (BDT)",
        "Unit VAT (BDT)",
        "Net Price (BDT)",
        "MRP (BDT)",
        "Total VAT (BDT)",
        "Total Amount (BDT)",
        "Source Row Count",
        "Source POs",
        "Source Files",
        "Status",
    ]
    assert sheet.max_row == 3
    assert sheet["A2"].value == "2603983"
    assert sheet["E2"].value == 139.04
    assert sheet["J2"].value == 2878.2
    assert sheet["K2"].value == 2
    assert sheet["L2"].value == "4007211392, 4007211450"
    assert sheet["M2"].value == "po1.pdf, po2.pdf"
    assert sheet["N2"].value == "Merged"
    assert sheet["N3"].value == "Single"
    assert sheet["E2"].data_type == "n"
    assert sheet["J2"].number_format == "#,##0.00;[Red]-#,##0.00"
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:N3"
    assert sheet["A1"].fill.fgColor.rgb.endswith("1F4E78")


def test_pdf_export_uses_landscape_pages_and_repeats_table_header():
    import fitz

    rows = [
        {
            "article_code": str(index),
            "article_description": f"Product description {index} with a longer supplier name",
            "quantity": Decimal("12"),
            "purchase_price": Decimal("10.25"),
            "unit_vat": Decimal("1.54"),
            "net_price": Decimal("11.79"),
            "mrp": Decimal("15"),
            "total_vat": Decimal("18.48"),
            "total_amount": Decimal("141.48"),
            "uom": "EA",
            "source_count": 4,
            "source_po_numbers": ["PO-12345"],
            "source_files": ["private-source-file.pdf"],
            "status": "Merged",
        }
        for index in range(80)
    ]

    pdf_bytes = export_rows_pdf(rows)
    document = fitz.open(stream=pdf_bytes, filetype="pdf")

    assert len(document) > 1
    for page in document:
        assert page.rect.width > page.rect.height
        assert "Article" in page.get_text()
        assert "Total Amount" in page.get_text()
        for block in page.get_text("blocks"):
            x0, y0, x1, y1 = block[:4]
            assert x0 >= 0
            assert y0 >= 0
            assert x1 <= page.rect.width
            assert y1 <= page.rect.height

    extracted_text = "\n".join(page.get_text() for page in document)
    assert "Product description 0 with a longer supplier name" in extracted_text
    assert "Product description 79 with a longer supplier name" in extracted_text
    for header in (
        "Article",
        "Description",
        "Qty",
        "Unit Price",
        "Unit VAT",
        "Net Price",
        "MRP",
        "Total VAT",
        "Total Amount",
    ):
        assert header in extracted_text
    assert "private-source-file.pdf" not in extracted_text
    assert "PO-12345" not in extracted_text
    assert "Merged" not in extracted_text
    assert "Source Row Count" not in extracted_text
    assert "UOM" not in extracted_text
    document.close()
