from decimal import Decimal

from app.models.schemas import ExtractedRow
from app.services.processor import build_consolidated_rows


def make_row(
    article_code: str,
    qty: str,
    total_vat: str,
    total_amount: str,
    source_file: str = "po1.pdf",
    po_number: str = "4007211392",
    page: int = 1,
    purchase_price: str = "139.04",
    unit_vat: str = "20.86",
    net_price: str = "159.90",
    mrp: str = "190",
):
    return ExtractedRow(
        row_id=f"{article_code}-{source_file}-{page}",
        document_id="doc-1",
        source_file=source_file,
        source_page=page,
        po_number=po_number,
        article_code=article_code,
        article_code_normalized=article_code,
        article_description_original="Sample product",
        article_description_normalized="Sample product",
        quantity=Decimal(qty),
        uom="EA",
        purchase_price=Decimal(purchase_price),
        unit_vat=Decimal(unit_vat),
        net_price=Decimal(net_price),
        total_vat=Decimal(total_vat),
        total_amount=Decimal(total_amount),
        mrp=Decimal(mrp),
        confidence=0.98,
        warnings=[],
        raw_values={},
    )


def test_build_consolidated_rows_merges_by_article_code():
    rows = [
        make_row("2603983", "12", "250.27", "1918.80", source_file="po1.pdf", po_number="4007211392"),
        make_row("2603983", "6", "125.14", "959.40", source_file="po2.pdf", po_number="4007211450"),
        make_row("2604668", "5", "75.00", "600.00", source_file="po1.pdf", po_number="4007211392"),
    ]

    result = build_consolidated_rows(rows)

    assert len(result) == 2

    merged = next(item for item in result if item.article_code == "2603983")
    single = next(item for item in result if item.article_code == "2604668")

    assert merged.status == "Merged"
    assert merged.total_qty == Decimal("18")
    assert merged.total_vat == Decimal("375.41")
    assert merged.total_amount == Decimal("2878.20")
    assert merged.source_count == 2
    assert merged.source_po_numbers == ["4007211392", "4007211450"]

    assert single.status == "Single"
    assert single.total_qty == Decimal("5")


def test_processor_sums_quantity_and_line_totals_but_preserves_first_unit_prices():
    rows = [
        make_row(
            "2603983",
            "12",
            "250.27",
            "1918.80",
            purchase_price="139.04",
            unit_vat="20.86",
            net_price="159.90",
            mrp="190",
        ),
        make_row(
            "2603983",
            "6",
            "125.14",
            "959.40",
            source_file="po2.pdf",
            po_number="4007211450",
            purchase_price="100.00",
            unit_vat="15.00",
            net_price="115.00",
            mrp="150",
        ),
    ]

    [merged] = build_consolidated_rows(rows)

    assert merged.total_qty == Decimal("18")
    assert merged.unit_price == Decimal("139.04")
    assert merged.unit_vat == Decimal("20.86")
    assert merged.net_price == Decimal("159.90")
    assert merged.mrp == Decimal("190")
    assert merged.total_vat == Decimal("375.41")
    assert merged.total_amount == Decimal("2878.20")
