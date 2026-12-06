from collections import defaultdict
from decimal import Decimal

from app.models.schemas import ConsolidatedArticle, ExtractedRow, StatusEnum


def build_consolidated_rows(rows: list[ExtractedRow]) -> list[ConsolidatedArticle]:
    grouped: dict[str, dict] = defaultdict(lambda: {
        "article_code": "",
        "article_code_normalized": "",
        "article_description": "",
        "total_qty": Decimal("0"),
        "uom": "",
        "unit_price": Decimal("0"),
        "unit_vat": Decimal("0"),
        "net_price": Decimal("0"),
        "mrp": Decimal("0"),
        "total_vat": Decimal("0"),
        "total_amount": Decimal("0"),
        "source_files": set(),
        "source_po_numbers": set(),
        "warnings": set(),
        "source_row_ids": [],
    })

    for row in rows:
        key = row.article_code_normalized or row.article_code
        bucket = grouped[key]
        bucket["article_code"] = row.article_code
        bucket["article_code_normalized"] = key
        bucket["article_description"] = row.article_description_original or row.article_description_normalized
        bucket["total_qty"] += row.quantity
        bucket["uom"] = row.uom or bucket.get("uom") or ""
        bucket["total_vat"] += row.total_vat
        bucket["total_amount"] += row.total_amount
        if not bucket["source_row_ids"]:
            bucket["unit_price"] = row.purchase_price
            bucket["unit_vat"] = row.unit_vat
            bucket["net_price"] = row.net_price
            bucket["mrp"] = row.mrp
        bucket["source_files"].add(row.source_file)
        bucket["source_po_numbers"].add(row.po_number)
        bucket["source_row_ids"].append(row.row_id)

        if row.warnings:
            for warning in row.warnings:
                bucket["warnings"].add(warning)

    consolidated: list[ConsolidatedArticle] = []

    for key, bucket in grouped.items():
        source_count = len(bucket["source_row_ids"])
        status = StatusEnum.MERGED if source_count > 1 else StatusEnum.SINGLE

        consolidated.append(
            ConsolidatedArticle(
                article_code=bucket["article_code"],
                article_code_normalized=bucket["article_code_normalized"],
                article_description=bucket["article_description"],
                total_qty=bucket["total_qty"],
                uom=bucket["uom"],
                unit_price=bucket["unit_price"],
                unit_vat=bucket["unit_vat"],
                net_price=bucket["net_price"],
                mrp=bucket["mrp"],
                total_vat=bucket["total_vat"],
                total_amount=bucket["total_amount"],
                source_count=source_count,
                status=status,
                source_files=sorted(bucket["source_files"]),
                source_po_numbers=sorted(bucket["source_po_numbers"]),
                warnings=sorted(bucket["warnings"]),
                source_row_ids=bucket["source_row_ids"],
            )
        )

    return sorted(consolidated, key=lambda item: item.article_code)
