from __future__ import annotations

import hashlib
import re
from bisect import bisect_right
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.consolidator import normalize_article_code
from app.services.pdf_parser import extract_po_number

NUMBER_PATTERN = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
FOOTER_PATTERN = re.compile(
    r"^(?:sub\s*total|grand\s*total|total\b|balance\s+due|shipping|notes?\s*:|terms?\s*:|"
    r"amount\s+in\s+words|thanks\b|page\s+\d+)",
    re.IGNORECASE,
)
UOMS = {"EA", "EACH", "KG", "G", "PCS", "PC", "BOX", "PKT", "SET", "LTR", "L", "ML", "DOZEN"}


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def _number(value: str) -> Decimal | None:
    match = NUMBER_PATTERN.search(value.replace("৳", " ").replace("$", " "))
    if not match:
        return None
    try:
        return Decimal(match.group(0).replace(",", ""))
    except InvalidOperation:
        return None


def _group_words(words: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for word in sorted(words, key=lambda item: (float(item[1]), float(item[0]))):
        x0, y0, x1, y1, text = float(word[0]), float(word[1]), float(word[2]), float(word[3]), str(word[4])
        line = next((candidate for candidate in reversed(lines) if abs(candidate["y"] - y0) <= 2.5), None)
        if line is None:
            line = {"y": y0, "words": []}
            lines.append(line)
        line["words"].append({"x0": x0, "x1": x1, "center": (x0 + x1) / 2, "text": text})
    for line in lines:
        line["words"].sort(key=lambda word: word["x0"])
        line["text"] = " ".join(word["text"] for word in line["words"])
    return lines


def _header_position(lines: list[dict[str, Any]], label: str, page_height: float) -> tuple[float, float] | None:
    normalized_label = _normalize(label)
    if not normalized_label:
        return None
    matches = []
    for line in lines:
        if line["y"] > page_height * 0.55:
            continue
        normalized_line = _normalize(line["text"])
        if normalized_label == normalized_line or normalized_label in normalized_line:
            matching_words = [
                word for word in line["words"]
                if _normalize(word["text"]) in normalized_label
            ]
            if matching_words:
                center = sum(word["center"] for word in matching_words) / len(matching_words)
            else:
                center = sum(word["center"] for word in line["words"]) / len(line["words"])
            matches.append((line["y"], center))
    return min(matches, key=lambda match: match[0]) if matches else None


def _row_values(line: dict[str, Any], columns: list[tuple[str, float]]) -> dict[str, str]:
    centers = [center for _, center in columns]
    limits = [(left + right) / 2 for left, right in zip(centers, centers[1:])]
    buckets = {field: [] for field, _ in columns}
    for word in line["words"]:
        index = min(bisect_right(limits, word["center"]), len(columns) - 1)
        buckets[columns[index][0]].append(word["text"])
    return {field: " ".join(tokens).strip() for field, tokens in buckets.items()}


def extract_learned_rows(
    file_bytes: bytes,
    source_file: str,
    template: dict[str, Any],
    analyzed_pages: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    try:
        import fitz
    except ImportError as exc:
        raise ValueError(f"Learned PDF extraction requires PyMuPDF: {exc}") from exc

    mappings = template.get("columnMappings", {})
    if "article_description" not in mappings or "quantity" not in mappings:
        return []

    rows: list[dict[str, Any]] = []
    try:
        document = fitz.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        raise ValueError(f"Could not open PDF for learned extraction: {exc}") from exc
    with document:
        for page_number, page in enumerate(document, start=1):
            analyzed_page = analyzed_pages[page_number - 1] if analyzed_pages and page_number <= len(analyzed_pages) else {}
            source_words = analyzed_page.get("ocr_words") if analyzed_page.get("ocr_used") else None
            lines = _group_words(source_words or page.get_text("words", sort=True))
            positions = {
                field: _header_position(lines, label, float(page.rect.height))
                for field, label in mappings.items()
            }
            positions = {field: position for field, position in positions.items() if position is not None}
            if "article_description" not in positions or "quantity" not in positions:
                continue
            header_y = max(y for y, _ in positions.values())
            columns = sorted(
                ((field, x) for field, (_y, x) in positions.items()),
                key=lambda column: column[1],
            )
            latest_row: dict[str, Any] | None = None

            for line in lines:
                if line["y"] <= header_y + 3:
                    continue
                text = line["text"].strip()
                if not text:
                    continue
                if FOOTER_PATTERN.search(text):
                    break
                values = _row_values(line, columns)
                quantity = _number(values.get("quantity", ""))
                description = values.get("article_description", "").strip()
                code = values.get("article_code", "").strip()

                if quantity is None:
                    if latest_row and description and not any(
                        _number(values.get(field, ""))
                        for field in ("purchase_price", "unit_vat", "net_price", "mrp", "total_vat", "total_amount")
                    ):
                        latest_row["article_description"] = f"{latest_row['article_description']} {description}".strip()
                        latest_row["article_description_original"] = latest_row["article_description"]
                        latest_row["article_description_normalized"] = " ".join(latest_row["article_description"].split())
                    continue
                if not description:
                    continue

                if not code:
                    suffix = hashlib.sha1(description.casefold().encode("utf-8")).hexdigest()[:10].upper()
                    code = f"AUTO-{suffix}"
                uom_value = values.get("uom", "").upper()
                uom = next((unit for unit in UOMS if re.search(rf"\b{re.escape(unit)}\b", uom_value)), "EA")
                row: dict[str, Any] = {
                    "row_id": f"{source_file}-{code}-{len(rows) + 1}",
                    "source_file": source_file,
                    "source_page": page_number,
                    "po_number": extract_po_number(
                        str(analyzed_page.get("text") or page.get_text("text")),
                        "N/A",
                    ),
                    "article_code": code,
                    "article_code_normalized": normalize_article_code(code),
                    "article_description": description,
                    "article_description_original": description,
                    "article_description_normalized": " ".join(description.split()),
                    "quantity": quantity,
                    "uom": uom,
                    "purchase_price": _number(values.get("purchase_price", "")) or Decimal("0"),
                    "unit_vat": _number(values.get("unit_vat", "")) or Decimal("0"),
                    "net_price": _number(values.get("net_price", "")) or Decimal("0"),
                    "mrp": _number(values.get("mrp", "")) or Decimal("0"),
                    "total_vat": _number(values.get("total_vat", "")) or Decimal("0"),
                    "total_amount": _number(values.get("total_amount", "")) or Decimal("0"),
                    "confidence": 0.85,
                    "warnings": [],
                    "is_manually_edited": False,
                    "raw_values": {field: values.get(field, "") for field in mappings},
                }
                rows.append(row)
                latest_row = row
    return rows
