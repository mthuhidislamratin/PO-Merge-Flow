from decimal import Decimal

import pytest

from app.services.consolidator import build_consolidated_rows
from app.services.header_validation import extract_header_fields
from app.services.pdf_parser import (
    extract_document_totals,
    extract_pdf_pages,
    extract_po_number,
    extract_rows_from_pdf_text,
)


def test_extract_pdf_pages_reports_unreadable_pdf():
    with pytest.raises(ValueError, match="Could not read the uploaded PDF"):
        extract_pdf_pages(b"not a PDF")


def test_extracts_po_numbers_from_supported_template_headers():
    assert extract_po_number("PO. No. : 4007211392") == "4007211392"
    assert extract_po_number("Purchase Order No\n6200284206") == "6200284206"
    assert extract_po_number("ORDER NO : PO000826090116") == "PO000826090116"
    assert extract_po_number("PO Number\n*PO-12000-01-26-002846*") == "PO-12000-01-26-002846"
    assert extract_po_number("PO Number\nPurchaser :\nDate\n*PO-12000-01-26-002846*") == "PO-12000-01-26-002846"


def test_extracts_fresh_header_fields_and_multiline_delivery_address():
    text = """ORDER NO : PO000826090116
DATE: 9/24/26
DELEVERY DATE: 05-Oct-2026
To : MN TRADERS
VENDOR ADDRESS: 346 Ga Pirerbag, Mirpur, Dhaka 1216 Bangladesh
CONTACT NO: 01737312647
CONTACT PERSON: Md. Rafiul Islam
DELIVERY NAME:
DELIVERY ADDRESS:
Fresh Villa, House # 15, Road # 34, Gulshan-1
Dhaka-1212, Bangladesh
S/L BARCODE ITEM NAME
"""

    fields = extract_header_fields(text)

    assert fields["po_number"] == "PO000826090116"
    assert fields["po_date"] == "9/24/26"
    assert fields["delivery_date"] == "05-Oct-2026"
    assert fields["supplier"] == "MN TRADERS"
    assert fields["vendor_address"].startswith("346 Ga Pirerbag")
    assert fields["contact_no"] == "01737312647"
    assert fields["contact_person"] == "Md. Rafiul Islam"
    assert fields["delivery_address"] == "Fresh Villa, House # 15, Road # 34, Gulshan-1 Dhaka-1212, Bangladesh"


def test_parser_handles_fresh_barcode_rows_and_ignores_footer_totals():
    text = """ORDER NO : PO000826090116
S/L BARCODE USER BARCODE ITEM NAME ORD QTY TP TOTAL VAT UNIT VAT Net Price (Inc Vat) NET AMOUNT MRP
1
A008602
Maxell Alkaline Battery AA 2 PCS
12 120.65 18.10 138.75 185.00 217.17 1,665.00
2
A008603
Maxell Alkaline Battery AAA 2 PCS
12 129.78 19.47 149.25 199.00 233.61 1,791.00
3
A008598
Sony Alkaline Battery AA 2 PCS
12 120.65 18.10 138.75 185.00 217.17 1,665.00
4
A008599
Sony Alkaline Battery AAA 2 PCS
12 129.78 19.47 149.25 199.00 233.61 1,791.00
5
A008600
Sony Cycle Energy Battery AA 12
2PCS
189.13 28.37 217.50 290.00 340.44 2,610.00
6
A008601
Sony Cycle Energy Battery AAA 12
2PCS
189.13 28.37 217.50 290.00 340.44 2,610.00
TOTAL: 72.00 1,582.44 12,132.00
Amount in Words: Taka thirteen thousand seven hundred fourteen only
"""

    rows = extract_rows_from_pdf_text(text, "fresh.pdf", "PO000826090116")

    assert len(rows) == 6
    assert [row["article_code"] for row in rows] == ["A008602", "A008603", "A008598", "A008599", "A008600", "A008601"]
    assert rows[0]["article_description"] == "Maxell Alkaline Battery AA 2 PCS"
    assert rows[4]["article_description"] == "Sony Cycle Energy Battery AA 2PCS"
    assert all(row["quantity"] == 12 for row in rows)
    assert all(row["uom"] == "PCS" for row in rows)
    assert rows[0]["purchase_price"] == Decimal("120.65")
    assert rows[0]["unit_vat"] == Decimal("18.10")
    assert rows[0]["net_price"] == Decimal("138.75")
    assert rows[0]["mrp"] == Decimal("185.00")
    assert rows[0]["total_vat"] == Decimal("217.17")
    assert rows[0]["total_amount"] == Decimal("1665.00")
    assert rows[-1]["total_amount"] == Decimal("2610.00")
    consolidated = build_consolidated_rows(rows)
    assert next(row for row in consolidated if row["article_code"] == "A008603")["mrp"] == Decimal("199.00")


def test_parser_accepts_fresh_header_label_variants():
    text = """SL BARCODE ITEM ORDER QTY T.P. VAT PER UNIT NET PRICE (INC VAT) M.R.P. TOTAL VAT TOTAL AMOUNT
1
A008602
Maxell Alkaline Battery AA 2 PCS
12 120.65 18.10 138.75 185.00 217.17 1,665.00
TOTAL: 12.00 217.17 1,665.00
"""

    rows = extract_rows_from_pdf_text(text, "fresh-alias.pdf", "PO000826090116")

    assert len(rows) == 1
    assert rows[0]["quantity"] == Decimal("12")
    assert rows[0]["purchase_price"] == Decimal("120.65")
    assert rows[0]["unit_vat"] == Decimal("18.10")
    assert rows[0]["net_price"] == Decimal("138.75")
    assert rows[0]["mrp"] == Decimal("185.00")


def test_parser_handles_fresh_pdf_text_order_with_quantity_before_serial():
    text = """ITEM NAME
TP
ORD QTY
S/L
BARCODE
TOTAL VAT
UNIT VAT
Net Price
(Inc Vat)
NET
AMOUNT
MRP
 12
1
A008602
Maxell Alkaline Battery AA 2 PCS
 217.17
 18.10
 138.75
 1,665.00
 120.65
 185.00
 12
2
A008603
Maxell Alkaline Battery AAA 2 PCS
 233.61
 19.47
 149.25
 1,791.00
 129.78
 199.00
TOTAL:
72.00
"""

    rows = extract_rows_from_pdf_text(text, "fresh-column-order.pdf", "PO000826090116")

    assert len(rows) == 2
    assert rows[0]["article_code"] == "A008602"
    assert rows[0]["quantity"] == Decimal("12")
    assert rows[0]["purchase_price"] == Decimal("120.65")
    assert rows[0]["unit_vat"] == Decimal("18.10")
    assert rows[0]["net_price"] == Decimal("138.75")
    assert rows[0]["mrp"] == Decimal("185.00")
    assert rows[0]["total_vat"] == Decimal("217.17")
    assert rows[0]["total_amount"] == Decimal("1665.00")
    assert rows[1]["article_code"] == "A008603"
    assert rows[1]["quantity"] == Decimal("12")
    assert rows[1]["total_amount"] == Decimal("1791.00")


def test_parser_handles_multiline_product_descriptions_and_page_metadata():
    text = """
    Sl. No. Article Article Description PO Qty UOM Pur. Price Unit VAT Net Price Total VAT Total Amount
    1 2603983 Orchid Air Freshener
    50g(Buy3 Get1 Free)
    12.00 EA 139.04 20.86 159.90 250.27 1,918.80
    2 2604668 Air King L. Mist Air
    Freshner 48g(BOGOF)
    12.00 EA 42.39 6.36 48.75 76.30 585.00
    Note: Rounded to two decimal places for convenience of view.
    """

    rows = extract_rows_from_pdf_text(text, "demo.pdf", "4007211392", source_page=2)

    assert len(rows) == 2
    assert rows[0]["article_code"] == "2603983"
    assert rows[0]["article_description"] == "Orchid Air Freshener 50g(Buy3 Get1 Free)"
    assert rows[0]["source_page"] == 2
    assert rows[0]["po_number"] == "4007211392"
    assert rows[1]["total_amount"] == 585


def test_parser_handles_inline_uom_and_prices_in_aci_purchase_orders():
    text = """PURCHASE ORDER
PO. No.
:
2000487349
Sl. No.
Article
Article Description
PO Qty
UO
M
Pur. Price Unit VAT
Net Price
(Price + VAT)
Total
VAT
Total
Amount
1
2814185
Snickers Chocolate
25±5g
1536.00
EA           57.13
8.57
65.70       13,162.37      100,915.20
2
3006640
Gillette Guard Razor
1Pcs
2160.00
EA           45.91
6.89
52.80       14,875.28      114,048.00
Net PO. Value
214,963.20
"""

    rows = extract_rows_from_pdf_text(text, "aci-po.pdf", "2000487349")

    assert len(rows) == 2
    assert [row["article_code"] for row in rows] == ["2814185", "3006640"]
    assert rows[0]["article_description"] == "Snickers Chocolate 25±5g"
    assert rows[0]["quantity"] == Decimal("1536.00")
    assert rows[0]["purchase_price"] == Decimal("57.13")
    assert rows[0]["unit_vat"] == Decimal("8.57")
    assert rows[0]["net_price"] == Decimal("65.70")
    assert rows[0]["total_vat"] == Decimal("13162.37")
    assert rows[0]["total_amount"] == Decimal("100915.20")
    assert sum((row["total_amount"] for row in rows), Decimal("0")) == Decimal("214963.20")


def test_document_totals_use_footer_values_after_the_last_product_row():
    pages = [
        """Article Description PO Qty Total VAT Total Amount
1
2814185
Snickers Chocolate
1536 EA 57.13 8.57 65.70 13,162.37 100,915.20
""",
        """Article Description PO Qty Total VAT Total Amount
2
3006640
Gillette Guard Razor
2160 EA 45.91 6.89 52.80 14,875.28 114,048.00
Net VAT Value
165,526.32
Net PO. Value
1,269,081.60
Amount in Words: Taka one million two hundred sixty-nine thousand eighty-one only.
""",
        "Prepared By: Supplier",
    ]
    rows = [
        {"article_code": "2814185", "source_page": 1},
        {"article_code": "3006640", "source_page": 2},
    ]

    totals = extract_document_totals(pages, rows)

    assert totals == {
        "total_vat": Decimal("165526.32"),
        "total_amount": Decimal("1269081.60"),
    }


@pytest.mark.parametrize(
    ("amount_label", "expected_amount"),
    [
        ("Total Amount: 900.00", Decimal("900.00")),
        ("Total Value: 900.00", Decimal("900.00")),
        ("Total Tk. 900.00", Decimal("900.00")),
    ],
)
def test_document_totals_support_footer_label_variants_without_reading_table_headers(
    amount_label: str,
    expected_amount: Decimal,
):
    pages = [
        """Article Description Total VAT Total Amount Total Value (Incl. VAT)
1
10002890
Chocolate bar
10 EA 62.61 9.39 72.00 90.00 900.00
Total VAT Value: 93.90
"""
        + amount_label,
    ]
    rows = [{"article_code": "10002890", "source_page": 1}]

    totals = extract_document_totals(pages, rows)

    assert totals == {
        "total_vat": Decimal("93.90"),
        "total_amount": expected_amount,
    }


def test_parser_handles_agora_columnar_table_with_ean_and_vat_rate():
    text = """
    PO Issue Date Purchase Order No EAN No Description VAT (%)
    10
    20
    10002890 8903361339432GANDOUR SAFARI
    2 CHOCOLATE BAR 10G
    3+1 IN
    10006026 8901725015275SUNFEAST DRK
    5 FANASY CHO FILLS 69GM IN
    EA
    EA
    24.00
    24.00
    62.61
    114.78
    9.39
    17.22
    15.00
    15.00
    72.00
    132.00
    1,728.00
    3,168.00
    """

    rows = extract_rows_from_pdf_text(text, "agora.pdf", "6200284206")

    assert len(rows) == 2
    assert rows[0]["article_code"] == "10002890"
    assert rows[0]["raw_values"]["ean"] == "8903361339432"
    assert rows[0]["net_price"] == 72
    assert rows[0]["total_vat"] == Decimal("225.36")
    assert rows[1]["total_amount"] == 3168


def test_parser_handles_best_buy_rows_without_vat_columns():
    text = """
    PO Number *PO-12000-01-26-002846*
    Code Name Unit Qnty Rate Discount Total Note
    1
    971173
    Anmol Kali
    Piece
    6.00
    80.00
    0.00
    480.00 120
    2
    777898
    Denver Perfume Polo Club league 60ml
    Piece
    6.00
    525.00
    0.00
    3,150.00 700
    """

    rows = extract_rows_from_pdf_text(text, "best-buy.pdf", "PO-12000-01-26-002846")

    assert len(rows) == 2
    assert rows[0]["article_code"] == "971173"
    assert rows[0]["uom"] == "PIECE"
    assert rows[0]["total_amount"] == 480
    assert rows[1]["po_number"] == "PO-12000-01-26-002846"


def test_best_buy_rows_only_require_four_numeric_values_and_ignore_footer_totals():
    text = """PO Number *PO-12000-01-26-013989*
Code Name Unit Qnty Rate Discount Total Note
1
974404
Fa Roll On Invisible Power 50ml-HT
Piece
6.00
195.30
0.00
1,171.80 DSD
2
777891
Secret Temptation B/S Pearl 120ML
Piece
3.00
427.50
0.00
1,282.50 DSD
(Two thousand four hundred fifty-four Taka and thirty paisa.)
2,454.30
"""

    rows = extract_rows_from_pdf_text(text, "best-buy-multirow.pdf", "PO-12000-01-26-013989")

    assert len(rows) == 2
    assert [row["article_code"] for row in rows] == ["974404", "777891"]
    assert [row["total_amount"] for row in rows] == [Decimal("1171.80"), Decimal("1282.50")]
    assert [row["raw_values"]["note"] for row in rows] == ["DSD", "DSD"]


def test_fresh_row_is_kept_when_trailing_numeric_value_is_missing():
    text = """S/L BARCODE ITEM ORDER QTY TP UNIT VAT NET PRICE MRP TOTAL VAT TOTAL AMOUNT
1
A008602
Maxell AA Battery 2 PCS
12
120.65
18.10
138.75
185.00
217.17
"""

    rows = extract_rows_from_pdf_text(text, "fresh-missing-value.pdf")

    assert len(rows) == 1
    assert rows[0]["article_code"] == "A008602"
    assert rows[0]["total_amount"] == 0
    assert "Missing numeric value: Total Amount" in rows[0]["warnings"]


def test_fresh_row_is_kept_when_all_numeric_values_are_missing():
    text = """S/L BARCODE ITEM ORDER QTY TP UNIT VAT NET PRICE MRP TOTAL VAT TOTAL AMOUNT
1
A008602
Maxell AA Battery
"""

    rows = extract_rows_from_pdf_text(text, "fresh-empty-values.pdf")

    assert len(rows) == 1
    assert rows[0]["article_code"] == "A008602"
    assert rows[0]["quantity"] == 0
    assert rows[0]["total_amount"] == 0
    assert "Missing numeric value: Quantity" in rows[0]["warnings"]


def test_generic_row_is_kept_when_numeric_fields_are_missing():
    text = """Sl. No. Article Article Description PO Qty UOM Pur. Price Unit VAT Net Price Total VAT Total Amount
1 2603983 Orchid Soap 12 EA 10.00 1.50 11.50 2.00 -
"""

    rows = extract_rows_from_pdf_text(text, "generic-missing-value.pdf")

    assert len(rows) == 1
    assert rows[0]["article_code"] == "2603983"
    assert rows[0]["total_amount"] == 0
    assert "Missing numeric value: Total Amount" in rows[0]["warnings"]


def test_column_row_does_not_use_document_footer_as_a_missing_product_value():
    text = """Sl. No. Article Article Description PO Qty UOM Pur. Price Unit VAT Net Price Total VAT Total Amount
1
2603983
Orchid Soap
10
EA
10.00
1.50
11.50
2.00
Net PO. Value
100.00
"""

    rows = extract_rows_from_pdf_text(text, "column-missing-value.pdf")

    assert len(rows) == 1
    assert rows[0]["article_code"] == "2603983"
    assert rows[0]["quantity"] == Decimal("10")
    assert rows[0]["total_amount"] == 0
    assert "Missing numeric value: Total Amount" in rows[0]["warnings"]


def test_best_buy_row_is_kept_when_a_numeric_field_is_explicitly_missing():
    text = """PO Number *PO-12000-01-26-002846*
Code Name Unit Qnty Rate Discount Total Note
1
971173
Anmol Kali
Piece
6.00
80.00
0.00
- 120
"""

    rows = extract_rows_from_pdf_text(text, "best-buy-missing-value.pdf")

    assert len(rows) == 1
    assert rows[0]["article_code"] == "971173"
    assert rows[0]["quantity"] == Decimal("6.00")
    assert rows[0]["total_amount"] == 0
    assert "Missing numeric value: Total Amount" in rows[0]["warnings"]


def test_agora_row_is_kept_when_a_numeric_field_is_explicitly_missing():
    text = """PO Issue Date Purchase Order No EAN No Description VAT (%)
1
10002890
8903361339432
Gandour Safari Chocolate
EA
24.00
62.61
9.39
15.00
72.00
-
"""

    rows = extract_rows_from_pdf_text(text, "agora-missing-value.pdf")

    assert len(rows) == 1
    assert rows[0]["article_code"] == "10002890"
    assert rows[0]["net_price"] == Decimal("72.00")
    assert rows[0]["total_amount"] == 0
    assert "Missing numeric value: Total Amount" in rows[0]["warnings"]
