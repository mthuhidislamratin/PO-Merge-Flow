from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.services.consolidator import normalize_article_code


def extract_pdf_text(file_bytes: bytes) -> str:
    try:
        import fitz
        with fitz.open(stream=file_bytes, filetype="pdf") as doc:
            return "\n".join(getattr(page, "get_text")() for page in doc)
    except Exception:
        return ""


def extract_pdf_pages(file_bytes: bytes) -> list[str]:
    try:
        import fitz
        with fitz.open(stream=file_bytes, filetype="pdf") as doc:
            return [getattr(page, "get_text")() for page in doc]
    except Exception as exc:
        raise ValueError(f"Could not read the uploaded PDF: {exc}") from exc


def extract_po_number(text: str, default: str = "N/A") -> str:
    if not text:
        return default

    standalone_match = re.search(r"\*?(PO-[A-Za-z0-9/\-]+)\*?", text, flags=re.IGNORECASE)
    if standalone_match:
        return standalone_match.group(1)

    label_pattern = re.compile(
        r"(?is)(?:purchase\s+order\s+no|order\s*(?:no\.?|number)|po\.?\s*(?:no\.?|number))\s*[:\-]?\s*\n?\s*[*]?([A-Za-z0-9][A-Za-z0-9/.-]*)[*]?"
    )
    match = label_pattern.search(text)
    if match:
        candidate = match.group(1)
        if candidate.lower() not in {"purchaser", "date", "delivery", "address", "supplier", "in"}:
            return candidate

    return default


def _safe_decimal(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value).replace(",", ""))


def _numeric_fields(values: list[str | None], fields: tuple[str, ...]) -> tuple[dict[str, Decimal], list[str]]:
    padded_values = (values + [None] * len(fields))[:len(fields)]
    parsed = {
        field: _safe_decimal(value)
        for field, value in zip(fields, padded_values)
    }
    warnings = [
        f"Missing numeric value: {field.replace('_', ' ').title()}"
        for field, value in zip(fields, padded_values)
        if value is None
    ]
    return parsed, warnings


def _is_numeric_or_missing(value: str) -> bool:
    return _is_number(value) or value in {"-", "—", "–"}


def _numeric_or_missing(value: str) -> str | None:
    return value if _is_number(value) else None


def _clean_description(value: str) -> str:
    value = re.sub(r"\s+", " ", value).strip(" -:")
    return value


def _row_from_text(row_text: str, source_file: str, source_page: int, po_number: str, row_number: str, article_code: str, row_index: int) -> dict[str, Any] | None:
    normalized_text = " ".join(row_text.split())
    number = r"[\d,]+(?:\.\d+)?"
    uom_pattern = re.compile(
        rf"(?P<quantity>{number}|[-—–])\s+(?P<uom>EA|KG|PCS|BOX|PKT|SET|LTR)\b|"
        rf"(?P<uom_only>EA|KG|PCS|BOX|PKT|SET|LTR)\b",
        re.IGNORECASE,
    )
    matches = list(uom_pattern.finditer(normalized_text))
    if not matches:
        return None

    match = matches[-1]
    quantity = match.group("quantity")
    description = _clean_description(
        normalized_text[:match.start("quantity") if quantity is not None else match.start()]
    )
    if not description:
        return None

    value_tokens = [
        token if _is_number(token) else None
        for token in normalized_text[match.end():].split()
        if _is_numeric_or_missing(token)
    ]
    value_tokens.insert(0, quantity if quantity is not None and _is_number(quantity) else None)
    fields, warnings = _numeric_fields(
        value_tokens,
        ("quantity", "purchase_price", "unit_vat", "net_price", "total_vat", "total_amount"),
    )
    return {
        "row_id": f"{source_file}-{article_code}-{row_index}",
        "source_file": source_file,
        "source_page": source_page,
        "po_number": po_number,
        "article_code": article_code,
        "article_code_normalized": normalize_article_code(article_code),
        "article_description": description,
        "article_description_original": description,
        "article_description_normalized": " ".join(description.split()),
        "quantity": fields["quantity"],
        "uom": (match.group("uom") or match.group("uom_only")).upper(),
        "purchase_price": fields["purchase_price"],
        "unit_vat": fields["unit_vat"],
        "net_price": fields["net_price"],
        "total_vat": fields["total_vat"],
        "total_amount": fields["total_amount"],
        "confidence": 0.96,
        "warnings": warnings,
        "is_manually_edited": False,
        "raw_values": {"source_row_number": row_number},
    }


def _is_number(value: str) -> bool:
    return bool(re.fullmatch(r"[\d,]+(?:\.\d+)?", value.strip()))


def _extract_column_rows(lines: list[str], source_file: str, source_page: int, po_number: str, row_index: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    starts = [
        index for index, line in enumerate(lines[:-1])
        if re.fullmatch(r"\d{1,3}", line) and re.fullmatch(r"\d{5,}", lines[index + 1])
    ]

    for start_position, start in enumerate(starts):
        end = starts[start_position + 1] if start_position + 1 < len(starts) else len(lines)
        footer_index = next((
            index for index in range(start + 2, end)
            if re.match(
                r"^(?:total\s*:|amount\s+in\s+words|net\s+vat\s+value|net\s+po\.?\s+value|"
                r"delivery\s+schedule|thanks\s*&|prepared\s+by|terms\s*&\s*conditions|signature)",
                lines[index],
                re.IGNORECASE,
            )
        ), end)
        end = footer_index
        row_number = lines[start]
        article_code = lines[start + 1]
        tokens = [token for line in lines[start + 2:end] for token in line.split()]
        uom_candidates = [
            index for index, token in enumerate(tokens)
            if token.upper() in {"EA", "KG", "PCS", "BOX", "PKT", "SET", "LTR"}
            and any(_is_numeric_or_missing(value) for value in tokens[index + 1:])
        ]
        uom_index = uom_candidates[-1] if uom_candidates else None
        if uom_index is None:
            continue

        quantity = (
            tokens[uom_index - 1]
            if uom_index > 0 and _is_numeric_or_missing(tokens[uom_index - 1])
            else None
        )
        description_end = uom_index - 1 if quantity is not None else uom_index
        values = [
            token if _is_number(token) else None
            for token in tokens[uom_index + 1:]
            if _is_numeric_or_missing(token)
        ]
        values.insert(0, quantity)
        description = " ".join(tokens[:description_end])
        if not description:
            continue
        parsed = _row_from_text(
            f"{description} {'-' if quantity is None else quantity} {tokens[uom_index]} "
            + " ".join("-" if value is None else value for value in values[1:]),
            source_file,
            source_page,
            po_number,
            row_number,
            article_code,
            row_index + len(rows) + 1,
        )
        if parsed:
            rows.append(parsed)

    return rows


def _extract_fresh_rows(lines: list[str], source_file: str, source_page: int, po_number: str) -> list[dict[str, Any]]:
    header_text = re.sub(r"\s+", " ", " ".join(lines)).lower()
    header_patterns = {
        "quantity": r"\b(?:ord(?:er)?\s*qty|qty|quantity)\b",
        "purchase_price": r"\b(?:t\.?\s*p\.?|trade\s+price|unit\s+price)\b",
        "unit_vat": r"\b(?:unit\s*vat|vat\s+per\s+unit)\b",
        "net_price": r"\bnet\s*price\b",
        "mrp": r"\b(?:m\.?\s*r\.?\s*p\.?|maximum\s+retail\s+price|retail\s+price)\b",
        "total_vat": r"\btotal\s*vat\b",
        "total_amount": r"\b(?:net\s+amount|total\s+amount)\b",
    }
    detected_fields = {
        field for field, pattern in header_patterns.items()
        if re.search(pattern, header_text)
    }
    if "barcode" not in header_text or not detected_fields.intersection({"quantity", "purchase_price", "total_amount"}):
        return []

    starts = [
        index for index in range(len(lines) - 1)
        if re.fullmatch(r"\d{1,3}", lines[index])
        and re.fullmatch(r"[A-Za-z]\d{5,}", lines[index + 1])
    ]
    rows: list[dict[str, Any]] = []
    number_pattern = re.compile(r"[\d,]+(?:\.\d+)?")

    for row_index, start in enumerate(starts):
        end = starts[row_index + 1] if row_index + 1 < len(starts) else len(lines)
        article_code = lines[start + 1]
        quantity_precedes_row = start > 0 and _is_number(lines[start - 1])
        segment = lines[start + 2:end]
        footer_index = next((
            index for index, line in enumerate(segment)
            if re.match(r"^(?:total\s*:|amount\s+in\s+words|terms\s*&\s*conditions)", line, re.IGNORECASE)
        ), len(segment))
        segment = segment[:footer_index]
        if row_index + 1 < len(starts) and segment and _is_number(segment[-1]):
            segment = segment[:-1]
        if segment and re.fullmatch(r"\d{8,14}", segment[0]):
            segment = segment[1:]
        numeric_lines_start = len(segment)
        while numeric_lines_start > 0:
            line_tokens = segment[numeric_lines_start - 1].split()
            if line_tokens and all(_is_numeric_or_missing(token) for token in line_tokens):
                numeric_lines_start -= 1
            else:
                break
        trailing_numeric_lines = segment[numeric_lines_start:]
        numeric_source = trailing_numeric_lines or segment
        numeric_line_offset = numeric_lines_start if trailing_numeric_lines else 0
        numeric_tokens = [
            (line_index, token_index, token)
            for line_index, line in enumerate(numeric_source, start=numeric_line_offset)
            for token_index, token in enumerate(line.split())
            if number_pattern.fullmatch(token) or token in {"-", "—", "–"}
        ]
        expected_value_count = 6 if quantity_precedes_row else 7
        if (
            not quantity_precedes_row
            and len(numeric_tokens) < expected_value_count
            and numeric_lines_start >= 2
            and re.fullmatch(r"\d{1,2}\s*PCS", segment[numeric_lines_start - 1], re.IGNORECASE)
        ):
            previous_line = segment[numeric_lines_start - 2]
            previous_tokens = previous_line.split()
            if previous_tokens and _is_number(previous_tokens[-1]):
                numeric_tokens.append((
                    numeric_lines_start - 2,
                    len(previous_tokens) - 1,
                    previous_tokens[-1],
                ))
                numeric_tokens.sort(key=lambda token: (token[0], token[1]))
        values = numeric_tokens[-expected_value_count:]
        selected = {(line_index, token_index) for line_index, token_index, _ in values}
        description_tokens = [
            token
            for line_index, line in enumerate(segment)
            for token_index, token in enumerate(line.split())
            if (line_index, token_index) not in selected
        ]
        description = _clean_description(" ".join(description_tokens))
        if not description:
            continue

        if quantity_precedes_row:
            field_order = ("total_vat", "unit_vat", "net_price", "total_amount", "purchase_price", "mrp")
            quantity = _safe_decimal(lines[start - 1])
        else:
            field_order = ("quantity", "purchase_price", "unit_vat", "net_price", "mrp", "total_vat", "total_amount")
            quantity = None
        parsed_values, warnings = _numeric_fields(
            [_numeric_or_missing(value) for _, _, value in values],
            field_order,
        )
        values_by_field = parsed_values
        if quantity is not None:
            values_by_field["quantity"] = quantity
        elif "quantity" in warnings:
            warnings.remove("Missing numeric value: Quantity")
        rows.append({
            "row_id": f"{source_file}-{article_code}-{row_index + 1}",
            "source_file": source_file,
            "source_page": source_page,
            "po_number": po_number,
            "article_code": article_code,
            "article_code_normalized": normalize_article_code(article_code),
            "article_description": description,
            "article_description_original": description,
            "article_description_normalized": " ".join(description.split()),
            "quantity": values_by_field["quantity"],
            "uom": "PCS" if re.search(r"PCS\b", description, flags=re.IGNORECASE) else "EA",
            "purchase_price": values_by_field["purchase_price"],
            "unit_vat": values_by_field["unit_vat"],
            "net_price": values_by_field["net_price"],
            "mrp": values_by_field["mrp"],
            "total_vat": values_by_field["total_vat"],
            "total_amount": values_by_field["total_amount"],
            "confidence": 0.94,
            "warnings": warnings,
            "is_manually_edited": False,
            "raw_values": {
                "source_row_number": lines[start],
                "mrp": str(values_by_field["mrp"]),
            },
        })

    return rows


def _extract_best_buy_rows(lines: list[str], source_file: str, source_page: int, po_number: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    starts = [
        index for index in range(len(lines) - 1)
        if re.fullmatch(r"\d{1,3}", lines[index]) and re.fullmatch(r"\d{5,6}", lines[index + 1])
    ]
    uoms = {"PIECE", "EA", "KG", "PCS", "BOX", "PKT", "SET", "LTR"}

    for start_index, start in enumerate(starts):
        end = starts[start_index + 1] if start_index + 1 < len(starts) else len(lines)
        row_number = lines[start]
        article_code = lines[start + 1]
        cursor = start + 2
        description_parts: list[str] = []
        while cursor < end and lines[cursor].upper() not in uoms:
            description_parts.append(lines[cursor])
            cursor += 1
        if cursor >= end:
            continue

        uom = lines[cursor].upper()
        footer_index = next((
            index for index in range(cursor + 1, end)
            if re.match(
                r"^(?:total\s*:|amount\s+in\s+words|delivery\s+schedule|thanks\s*&|note\s*:|prepared\s+by|terms\s*&\s*conditions|\(?[^0-9]*\b(?:taka|paisa)\b)",
                lines[index],
                re.IGNORECASE,
            )
        ), end)
        numeric_tokens = [
            token
            for line in lines[cursor + 1:footer_index]
            for token_index, token in enumerate(line.split())
            if _is_numeric_or_missing(token)
        ]
        values, warnings = _numeric_fields(
            [_numeric_or_missing(token) for token in numeric_tokens[:4]],
            ("quantity", "purchase_price", "discount", "total_amount"),
        )
        total_token_index = next((
            index for index, token in enumerate(
                token for line in lines[cursor + 1:footer_index] for token in line.split()
            )
            if token == numeric_tokens[3]
        ), -1) if len(numeric_tokens) >= 4 else -1
        flattened_tokens = [
            token for line in lines[cursor + 1:footer_index] for token in line.split()
        ]
        note = " ".join(flattened_tokens[total_token_index + 1:]) if total_token_index >= 0 else ""
        description = _clean_description(" ".join(description_parts))
        if not description:
            continue

        rows.append({
            "row_id": f"{source_file}-{article_code}-{row_number}",
            "source_file": source_file,
            "source_page": source_page,
            "po_number": po_number,
            "article_code": article_code,
            "article_code_normalized": normalize_article_code(article_code),
            "article_description": description,
            "article_description_original": description,
            "article_description_normalized": " ".join(description.split()),
            "quantity": values["quantity"],
            "uom": uom,
            "purchase_price": values["purchase_price"],
            "unit_vat": Decimal("0"),
            "net_price": values["purchase_price"],
            "total_vat": Decimal("0"),
            "total_amount": values["total_amount"],
            "confidence": 0.94,
            "warnings": warnings,
            "is_manually_edited": False,
            "raw_values": {
                "source_row_number": row_number,
                "discount": str(values["discount"]),
                "note": note,
            },
        })

    return rows


def _extract_agora_record_rows(lines: list[str], source_file: str, source_page: int, po_number: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    row_start = re.compile(r"^\d{1,3}$")
    article_code_pattern = re.compile(r"^\d{8}$")
    uoms = {"EA", "KG", "PCS", "BOX", "PKT", "SET", "LTR"}

    index = 0
    while index + 3 < len(lines):
        if not row_start.fullmatch(lines[index]) or not article_code_pattern.fullmatch(lines[index + 1]):
            index += 1
            continue

        row_number = lines[index]
        article_code = lines[index + 1]
        ean = lines[index + 2]
        cursor = index + 3
        if not re.fullmatch(r"\d{8,14}", ean):
            index += 1
            continue

        if len(ean) < 13 and cursor < len(lines) and re.fullmatch(r"\d{1,2}", lines[cursor]):
            ean += lines[cursor]
            cursor += 1

        description_parts: list[str] = []
        while cursor < len(lines) and lines[cursor].upper() not in uoms:
            if not row_start.fullmatch(lines[cursor]):
                description_parts.append(lines[cursor])
            cursor += 1
        if cursor >= len(lines):
            index += 1
            continue

        uom = lines[cursor].upper()
        numeric_values: list[str] = []
        value_cursor = cursor + 1
        while value_cursor < len(lines) and len(numeric_values) < 6:
            if (
                row_start.fullmatch(lines[value_cursor])
                and value_cursor + 2 < len(lines)
                and article_code_pattern.fullmatch(lines[value_cursor + 1])
                and re.fullmatch(r"\d{8,14}", lines[value_cursor + 2])
            ):
                break
            if re.match(r"^(?:total\s*:|amount\s+in\s+words|terms\s*&\s*conditions)", lines[value_cursor], re.IGNORECASE):
                break
            if _is_numeric_or_missing(lines[value_cursor]):
                numeric_values.append(lines[value_cursor])
            value_cursor += 1

        values, warnings = _numeric_fields(
            [_numeric_or_missing(value) for value in numeric_values],
            ("quantity", "purchase_price", "unit_vat", "vat_rate", "net_price", "total_amount"),
        )
        description = _clean_description(" ".join(description_parts))
        if not description:
            index += 1
            continue

        quantity_value = values["quantity"]
        rows.append({
            "row_id": f"{source_file}-{article_code}-{len(rows) + 1}",
            "source_file": source_file,
            "source_page": source_page,
            "po_number": po_number,
            "article_code": article_code,
            "article_code_normalized": normalize_article_code(article_code),
            "article_description": description,
            "article_description_original": description,
            "article_description_normalized": " ".join(description.split()),
            "quantity": quantity_value,
            "uom": uom,
            "purchase_price": values["purchase_price"],
            "unit_vat": values["unit_vat"],
            "net_price": values["net_price"],
            "total_vat": quantity_value * values["unit_vat"],
            "total_amount": values["total_amount"],
            "confidence": 0.96,
            "warnings": warnings,
            "is_manually_edited": False,
            "raw_values": {"source_row_number": row_number, "ean": ean, "vat_rate": str(values["vat_rate"])},
        })
        index = max(value_cursor, cursor + 1)

    return rows


def _extract_agora_rows(lines: list[str], source_file: str, source_page: int, po_number: str) -> list[dict[str, Any]]:
    has_ean_header = any("ean no" in line.lower() for line in lines)
    if not has_ean_header:
        return []

    record_rows = _extract_agora_record_rows(lines, source_file, source_page, po_number)
    if record_rows:
        return record_rows

    first_article = next((
        index for index, line in enumerate(lines)
        if re.match(r"^\d{8}(?:\s+\d{8,14}.*)?$", line)
    ), None)
    if first_article is None:
        return []

    article_starts: list[int] = []
    for index in range(first_article, len(lines)):
        if re.match(r"^\d{8}(?:\s+\d{8,14}.*)?$", lines[index]):
            if article_starts and lines[index] == lines[article_starts[-1]]:
                continue
            article_starts.append(index)
    if not article_starts:
        return []

    articles: list[tuple[str, str, str]] = []
    for article_index, start in enumerate(article_starts):
        end = article_starts[article_index + 1] if article_index + 1 < len(article_starts) else len(lines)
        article_line = lines[start]
        article_match = re.match(r"^(?P<article>\d{8})(?:\s+(?P<ean>\d{8,14})(?P<description>.*))?$", article_line)
        if not article_match:
            continue

        article_code = article_match.group("article")
        ean = article_match.group("ean")
        description_parts = [article_match.group("description") or ""]
        following_lines = lines[start + 1:end]
        if ean is None and following_lines and re.fullmatch(r"\d{8,14}", following_lines[0]):
            ean = following_lines.pop(0)
        elif ean is None and following_lines and following_lines[0] == article_code:
            ean = following_lines.pop(0)
        description_parts.extend(following_lines)
        description = _clean_description(" ".join(part for part in description_parts if not _is_number(part)))
        articles.append((article_code, ean or "", description))

    row_count = len(articles)
    if not row_count:
        return []

    uom_start = next((index for index in range(len(lines) - row_count + 1) if lines[index:index + row_count] == ["EA"] * row_count), None)
    if uom_start is None:
        return []

    description_chunks: list[str] = []
    description_parts: list[str] = []
    for line in lines[first_article:uom_start]:
        if re.fullmatch(r"\d{8}", line) or _is_number(line):
            continue
        text = re.sub(r"^\d{8,14}", "", line).strip()
        if not text:
            continue
        description_parts.append(text)
        if text.upper().endswith("IN"):
            description_chunks.append(_clean_description(" ".join(description_parts)))
            description_parts = []
    if description_parts:
        description_chunks.append(_clean_description(" ".join(description_parts)))
    if len(description_chunks) == row_count:
        articles = [
            (article_code, ean, description_chunks[index])
            for index, (article_code, ean, _) in enumerate(articles)
        ]

    numeric_values: list[str | None] = [
        line if _is_number(line) else None
        for line in lines[uom_start + row_count:]
        if _is_number(line) or line in {"-", "—", "–"}
    ]
    numeric_values.extend([None] * max(0, row_count * 5 - len(numeric_values)))

    quantities = numeric_values[:row_count]
    purchase_prices = numeric_values[row_count:row_count * 2]
    unit_vats = numeric_values[row_count * 2:row_count * 3]
    net_prices = numeric_values[-row_count * 2:-row_count]
    total_amounts = numeric_values[-row_count:]
    vat_rates = numeric_values[row_count * 3:-row_count * 2]
    vat_rates = (vat_rates + ["15.00"] * row_count)[:row_count]
    row_numbers = [line for line in lines[:article_starts[0]] if re.fullmatch(r"\d{1,3}", line)]

    rows: list[dict[str, Any]] = []
    for index, (article_code, ean, description) in enumerate(articles):
        if not description:
            continue
        quantity = _safe_decimal(quantities[index])
        unit_vat = _safe_decimal(unit_vats[index])
        row_values = {
            "quantity": quantities[index],
            "purchase_price": purchase_prices[index],
            "unit_vat": unit_vats[index],
            "net_price": net_prices[index],
            "total_amount": total_amounts[index],
        }
        warnings = [
            f"Missing numeric value: {field.replace('_', ' ').title()}"
            for field, value in row_values.items()
            if value is None
        ]
        rows.append({
            "row_id": f"{source_file}-{article_code}-{index + 1}",
            "source_file": source_file,
            "source_page": source_page,
            "po_number": po_number,
            "article_code": article_code,
            "article_code_normalized": normalize_article_code(article_code),
            "article_description": description,
            "article_description_original": description,
            "article_description_normalized": " ".join(description.split()),
            "quantity": quantity,
            "uom": "EA",
            "purchase_price": _safe_decimal(purchase_prices[index]),
            "unit_vat": unit_vat,
            "net_price": _safe_decimal(net_prices[index]),
            "total_vat": quantity * unit_vat,
            "total_amount": _safe_decimal(total_amounts[index]),
            "confidence": 0.9,
            "warnings": warnings,
            "is_manually_edited": False,
            "raw_values": {
                "source_row_number": row_numbers[index] if index < len(row_numbers) else str((index + 1) * 10),
                "ean": ean,
                "vat_rate": str(vat_rates[index]) if index < len(vat_rates) and vat_rates[index] is not None else "15.00",
            },
        })

    return rows


def extract_rows_from_pdf_text(pdf_text: str, source_file: str, po_number: str = "N/A", source_page: int = 1) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not pdf_text:
        return rows

    normalized_lines = [" ".join(line.split()) for line in pdf_text.splitlines() if line.strip()]
    fresh_rows = _extract_fresh_rows(normalized_lines, source_file, source_page, po_number)
    if fresh_rows:
        return fresh_rows

    best_buy_rows = _extract_best_buy_rows(normalized_lines, source_file, source_page, po_number)
    if best_buy_rows:
        return best_buy_rows

    agora_rows = _extract_agora_rows(normalized_lines, source_file, source_page, po_number)
    if agora_rows:
        return agora_rows

    column_rows = _extract_column_rows(normalized_lines, source_file, source_page, po_number, 0)
    if column_rows:
        return column_rows

    current_row: dict[str, str] | None = None

    def flush_row() -> None:
        if current_row is None:
            return
        parsed = _row_from_text(
            current_row["text"],
            source_file,
            source_page,
            po_number,
            current_row["row_number"],
            current_row["article_code"],
            len(rows) + 1,
        )
        if parsed:
            rows.append(parsed)

    for line in pdf_text.splitlines():
        cleaned = " ".join(line.split())
        if not cleaned:
            continue
        if re.match(
            r"^(?:total\s*:|amount\s+in\s+words|net\s+vat\s+value|net\s+po\.?\s+value|"
            r"delivery\s+schedule|thanks\s*&|prepared\s+by|terms\s*&\s*conditions|signature)",
            cleaned,
            re.IGNORECASE,
        ):
            flush_row()
            current_row = None
            continue
        if any(token in cleaned.lower() for token in ("sl. no", "article description", "po qty", "total amount", "note: rounded", "net vat value", "net po.")):
            continue

        row_start = re.match(r"^(?P<row_number>\d{1,3})\s+(?P<article_code>\d{5,})\b\s*(?P<rest>.*)$", cleaned)
        if not row_start:
            if current_row is not None:
                current_row["text"] += f" {cleaned}"
            continue

        flush_row()
        current_row = {
            "row_number": row_start.group("row_number"),
            "article_code": row_start.group("article_code"),
            "text": row_start.group("rest"),
        }

    flush_row()

    return rows


def extract_document_totals(
    pages: list[str],
    rows: list[dict[str, Any]],
) -> dict[str, Decimal]:
    if not rows:
        return {}

    number = r"(?P<value>-?[\d,]+(?:\.\d+)?)"
    footer_patterns = {
        "total_vat": re.compile(
            rf"\b(?:net\s+vat\s+value|total\s+vat\s+value|vat\s+value|total\s+vat)\b"
            rf"\s*[:\-]?\s*(?:(?:tk\.?|bdt)\s*)?{number}",
            re.IGNORECASE,
        ),
        "total_amount": re.compile(
            rf"\b(?:net\s+po\.?\s*value|total\s+po\.?\s*value|po\.?\s+value|"
            rf"total\s+value(?!\s*\()|total\s+amount|net\s+amount|grand\s+total|total\s+tk(?:\.|\b))"
            rf"\s*[:\-]?\s*(?:(?:tk\.?|bdt)\s*)?{number}",
            re.IGNORECASE,
        ),
    }
    rows_by_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        rows_by_page[int(row.get("source_page", 1))].append(row)
    last_product_page = max(rows_by_page, default=0)

    totals: dict[str, Decimal] = {}
    for page_number, page_text in enumerate(pages, start=1):
        if page_number < last_product_page:
            continue
        normalized_text = " ".join(page_text.split())
        page_rows = rows_by_page.get(page_number, [])
        if page_rows:
            product_positions = [
                normalized_text.rfind(str(row.get("article_code", "")))
                for row in page_rows
                if row.get("article_code")
            ]
            last_product_position = max(product_positions, default=-1)
        else:
            last_product_position = -1

        for field, pattern in footer_patterns.items():
            matches = [
                match
                for match in pattern.finditer(normalized_text)
                if match.start() > last_product_position
            ]
            if matches:
                totals[field] = _safe_decimal(matches[-1].group("value"))

    return totals
