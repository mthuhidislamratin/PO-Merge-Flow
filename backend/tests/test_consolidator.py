from decimal import Decimal

from app.services.consolidator import build_consolidated_rows


def test_consolidator_sums_quantities_and_line_totals_but_preserves_first_unit_prices():
    rows = [
        {
            "article_code": "2603983",
            "article_description": "Orchid Air Freshener",
            "quantity": Decimal("12"),
            "purchase_price": Decimal("139.04"),
            "unit_vat": Decimal("20.86"),
            "net_price": Decimal("159.90"),
            "mrp": Decimal("190"),
            "total_vat": Decimal("250.27"),
            "total_amount": Decimal("1918.80"),
            "source_count": 1,
            "source_file": "po1.pdf",
            "po_number": "4007211392",
        },
        {
            "article_code": "2603983",
            "article_description": "Orchid Air Freshener",
            "quantity": Decimal("6"),
            "purchase_price": Decimal("100.00"),
            "unit_vat": Decimal("15.00"),
            "net_price": Decimal("115.00"),
            "mrp": Decimal("150"),
            "total_vat": Decimal("125.14"),
            "total_amount": Decimal("959.40"),
            "source_count": 1,
            "source_file": "po2.pdf",
            "po_number": "4007211450",
        },
    ]

    [merged] = build_consolidated_rows(rows)

    assert merged["status"] == "Merged"
    assert merged["quantity"] == Decimal("18")
    assert merged["purchase_price"] == Decimal("139.04")
    assert merged["unit_vat"] == Decimal("20.86")
    assert merged["net_price"] == Decimal("159.90")
    assert merged["mrp"] == Decimal("190")
    assert merged["total_vat"] == Decimal("375.41")
    assert merged["total_amount"] == Decimal("2878.20")
