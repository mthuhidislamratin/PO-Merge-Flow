from __future__ import annotations

import csv
import io
import json
from decimal import Decimal
from typing import Any


def export_rows_csv(rows: list[dict[str, Any]]) -> bytes:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=[
        "article_code", "article_description", "quantity", "uom", "purchase_price", "unit_vat", "net_price", "mrp", "total_vat", "total_amount", "source_files", "source_po_numbers"
    ])
    writer.writeheader()
    for row in rows:
        writer.writerow({
            "article_code": row.get("article_code"),
            "article_description": row.get("article_description"),
            "quantity": str(row.get("quantity", Decimal("0"))),
            "uom": row.get("uom"),
            "purchase_price": str(row.get("purchase_price", Decimal("0"))),
            "unit_vat": str(row.get("unit_vat", Decimal("0"))),
            "net_price": str(row.get("net_price", Decimal("0"))),
            "mrp": str(row.get("mrp", Decimal("0"))),
            "total_vat": str(row.get("total_vat", Decimal("0"))),
            "total_amount": str(row.get("total_amount", Decimal("0"))),
            "source_files": ", ".join(row.get("source_files", [])),
            "source_po_numbers": ", ".join(row.get("source_po_numbers", [])),
        })
    return output.getvalue().encode("utf-8")


def export_rows_json(rows: list[dict[str, Any]]) -> bytes:
    exported_rows = [{key: value for key, value in row.items() if key not in {"status", "warnings"}} for row in rows]
    return json.dumps(exported_rows, default=str).encode("utf-8")


def export_rows_xlsx(rows: list[dict[str, Any]]) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"openpyxl is required for XLSX export: {exc}") from exc

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "All Merged Products"
    headers = [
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
    sheet.append(headers)
    for row in rows:
        sheet.append([
            row.get("article_code"),
            row.get("article_description"),
            row.get("quantity", Decimal("0")),
            row.get("uom"),
            row.get("purchase_price", Decimal("0")),
            row.get("unit_vat", Decimal("0")),
            row.get("net_price", Decimal("0")),
            row.get("mrp", Decimal("0")),
            row.get("total_vat", Decimal("0")),
            row.get("total_amount", Decimal("0")),
            row.get("source_count"),
            ", ".join(row.get("source_po_numbers", [])),
            ", ".join(row.get("source_files", [])),
            row.get("status"),
        ])

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    header_fill = PatternFill("solid", fgColor="1F4E78")
    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    sheet.row_dimensions[1].height = 32

    for column_cells in sheet.columns:
        column_index = column_cells[0].column
        max_width = min(
            max(len(str(cell.value or "")) for cell in column_cells) + 2,
            60,
        )
        sheet.column_dimensions[get_column_letter(column_index)].width = max(
            max_width,
            12,
        )

    for row_index in range(2, sheet.max_row + 1):
        for column_index in range(3, 11):
            sheet.cell(row=row_index, column=column_index).number_format = (
                "#,##0.00;[Red]-#,##0.00"
            )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_rows_pdf(rows: list[dict[str, Any]]) -> bytes:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.enums import TA_RIGHT
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
        from xml.sax.saxutils import escape
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"reportlab is required for PDF export: {exc}") from exc

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=24,
        rightMargin=24,
        topMargin=24,
        bottomMargin=24,
    )
    header_style = ParagraphStyle(
        "ExportHeader",
        fontName="Helvetica-Bold",
        fontSize=7,
        leading=8,
        textColor=colors.whitesmoke,
    )
    text_style = ParagraphStyle(
        "ExportText",
        fontName="Helvetica",
        fontSize=7,
        leading=8.5,
        textColor=colors.HexColor("#172033"),
    )
    number_style = ParagraphStyle(
        "ExportNumber",
        parent=text_style,
        alignment=TA_RIGHT,
    )
    pdf_columns = (
        ("Article", "article_code"),
        ("Description", "article_description"),
        ("Qty", "quantity"),
        ("Unit Price", "purchase_price"),
        ("Unit VAT", "unit_vat"),
        ("Net Price", "net_price"),
        ("MRP", "mrp"),
        ("Total VAT", "total_vat"),
        ("Total Amount", "total_amount"),
    )
    headers = [header for header, _ in pdf_columns]
    data = [[Paragraph(escape(header), header_style) for header in headers]]
    for row in rows:
        cells = []
        for _, field in pdf_columns:
            is_text = field in {"article_code", "article_description"}
            value = row.get(field, "" if is_text else Decimal("0"))
            cells.append(
                Paragraph(
                    escape(str(value)),
                    text_style if is_text else number_style,
                )
            )
        data.append(cells)

    column_proportions = (0.09, 0.29, 0.07, 0.09, 0.08, 0.09, 0.07, 0.10, 0.12)
    column_widths = [
        doc.width * proportion
        for proportion in column_proportions
    ]
    table = Table(data, colWidths=column_widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6FA")]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    doc.build([table])
    return buffer.getvalue()
