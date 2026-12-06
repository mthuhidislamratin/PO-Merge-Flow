from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any


def normalize_article_code(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    text = text.replace(",", "")
    text = text.replace("\n", "")
    text = text.replace("\r", "")
    text = re.sub(r"\s+", "", text)
    text = text.replace("\u00a0", "")
    return text


def decimalize(value: Any, default: str = "0") -> Decimal:
    if value in (None, ""):
        return Decimal(default)
    return Decimal(str(value))


def build_consolidated_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "article_code": "",
        "article_code_normalized": "",
        "article_description": "",
        "quantity": Decimal("0"),
        "uom": "",
        "unit_price": Decimal("0"),
        "unit_vat": Decimal("0"),
        "net_price": Decimal("0"),
        "mrp": Decimal("0"),
        "total_vat": Decimal("0"),
        "total_amount": Decimal("0"),
        "source_count": 0,
        "source_files": set(),
        "source_po_numbers": set(),
        "warnings": set(),
        "source_row_ids": [],
    })

    for row in rows:
        key = normalize_article_code(row.get("article_code_normalized") or row.get("article_code") or "")
        item = grouped[key]
        item["article_code"] = row.get("article_code") or key
        item["article_code_normalized"] = key
        item["article_description"] = row.get("article_description") or row.get("article_description_original") or item["article_description"]
        item["quantity"] += decimalize(row.get("quantity"))
        item["uom"] = row.get("uom") or item["uom"]
        if not item["source_row_ids"]:
            item["unit_price"] = decimalize(row.get("purchase_price"))
            item["unit_vat"] = decimalize(row.get("unit_vat"))
            item["net_price"] = decimalize(row.get("net_price"))
            item["mrp"] = decimalize(row.get("mrp"))
        item["total_vat"] += decimalize(row.get("total_vat"))
        item["total_amount"] += decimalize(row.get("total_amount"))
        item["source_files"].add(row.get("source_file") or "unknown")
        item["source_po_numbers"].add(row.get("po_number") or "N/A")
        item["source_row_ids"].append(row.get("row_id") or key)
        item["source_count"] += 1

        for warning in row.get("warnings", []):
            item["warnings"].add(warning)

    consolidated: list[dict[str, Any]] = []
    for key, item in grouped.items():
        status = "Merged" if item["source_count"] > 1 else "Single"
        consolidated.append({
            "article_code": item["article_code"],
            "article_code_normalized": key,
            "article_description": item["article_description"],
            "quantity": item["quantity"],
            "uom": item["uom"],
            "purchase_price": item["unit_price"],
            "unit_vat": item["unit_vat"],
            "net_price": item["net_price"],
            "mrp": item["mrp"],
            "total_vat": item["total_vat"],
            "total_amount": item["total_amount"],
            "source_count": item["source_count"],
            "status": status,
            "source_files": sorted(item["source_files"]),
            "source_po_numbers": sorted(item["source_po_numbers"]),
            "warnings": sorted(item["warnings"]),
            "source_row_ids": item["source_row_ids"],
        })

    return sorted(consolidated, key=lambda item: str(item["article_code"]))


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total_qty = sum((decimalize(row.get("quantity")) for row in rows), Decimal("0"))
    total_vat = sum((decimalize(row.get("total_vat")) for row in rows), Decimal("0"))
    total_amount = sum((decimalize(row.get("total_amount")) for row in rows), Decimal("0"))
    return {
        "source_rows": len(rows),
        "unique_articles": len({normalize_article_code(r.get("article_code")) for r in rows if r.get("article_code")}),
        "merged_articles": sum(1 for row in rows if row.get("status") == "Merged"),
        "single_articles": sum(1 for row in rows if row.get("status") == "Single"),
        "total_quantity": total_qty,
        "total_vat": total_vat,
        "total_amount": total_amount,
        "currency": "BDT",
    }
