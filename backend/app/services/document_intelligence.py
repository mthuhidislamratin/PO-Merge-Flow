from __future__ import annotations

import json
import os
import re
import shutil
import statistics
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.services.pdf_parser import (
    _extract_agora_rows,
    _extract_best_buy_rows,
    _extract_fresh_rows,
    extract_document_totals,
    extract_po_number,
    extract_rows_from_pdf_text,
)
from app.services.learned_parser import extract_learned_rows
from app.services.supplier_learning import (
    get_registry_summary,
    fingerprint_id,
    match_and_observe_fingerprint,
    record_analysis_statistics,
    record_template_match,
    register_supplier_template,
    validate_column_mappings,
)

REGISTRY_PATH = Path(__file__).with_name("supplier_registry.json")
MAX_PDF_PAGES = 100
OCR_DPI = 160
OCR_PAGE_TIMEOUT_SECONDS = 20
SUPPLIER_THRESHOLD = float(os.environ.get("PO_MERGEFLOW_SUPPLIER_CONFIDENCE", "70"))
SUPPLIER_MARGIN_THRESHOLD = float(os.environ.get("PO_MERGEFLOW_SUPPLIER_MARGIN", "8"))
AUTOMATIC_EXTRACTION_THRESHOLD = float(os.environ.get("PO_MERGEFLOW_EXTRACTION_CONFIDENCE", "85"))
TABLE_HEADERS: dict[str, tuple[str, ...]] = {
    "item_code": (r"\b(?:article|item|product)\s*(?:code|no\.?|number|#)\b", r"\bbarcode\b", r"\bsku\b", r"\bean\s+no\b"),
    "description": (r"\b(?:article|item|product)\s*(?:description|name)\b", r"\bparticulars\b"),
    "quantity": (r"\b(?:ord(?:er)?\s*qty|po\s*qty|qty|quantity)\b",),
    "unit": (r"\b(?:uom|unit\s+of\s+measure|unit)\b",),
    "vat": (r"\b(?:unit\s+vat|total\s+vat|vat\s+per\s+unit|vat)\b",),
    "net_amount": (r"\b(?:net\s+amount|total\s+amount|line\s+total|amount)\b",),
    "unit_price": (r"\b(?:pur\.?\s*price|trade\s+price|unit\s+price|rate|price|t\.?\s*p\.?)\b",),
}
FINGERPRINT_LABELS: dict[str, tuple[str, ...]] = {
    "article_code": ("article code", "item code", "product code", "sku", "barcode", "ean"),
    "article_description": ("article description", "item name", "product description", "description", "particulars", "item", "product"),
    "quantity": ("ord qty", "order qty", "po qty", "qty", "quantity"),
    "uom": ("uom", "unit of measure", "unit"),
    "purchase_price": ("pur price", "trade price", "unit price", "rate", "price", "tp"),
    "unit_vat": ("unit vat", "vat per unit"),
    "total_vat": ("total vat", "vat value"),
    "net_price": ("net price",),
    "total_amount": ("net amount", "total amount", "line total", "amount"),
    "mrp": ("mrp", "retail price"),
}
FINGERPRINT_STOP_WORDS = {
    "and", "the", "for", "from", "with", "purchase", "order", "page", "invoice",
    "number", "date", "name", "address", "phone", "email", "www", "com", "limited",
    "ltd", "company", "co", "total", "subtotal",
}
FOOTER_TOTALS = {
    "total_vat": (r"net\s+vat\s+value", r"total\s+vat(?:\s+value)?"),
    "total_amount": (r"net\s+po\.?\s*value", r"grand\s+total", r"net\s+amount", r"total\s+(?:po\.?\s*)?value"),
}
PO_PATTERNS = (
    r"\b(?:purchase\s+order|order|po)\s*(?:no\.?|number|#)\s*[:#-]?\s*[\w/-]{4,}\b",
    r"\bPO-[A-Z0-9/-]{4,}\b",
)


@dataclass(frozen=True)
class SupplierProfile:
    id: str
    name: str
    version: str
    parser_id: str
    country: str
    brand_patterns: tuple[re.Pattern[str], ...]
    feature_patterns: tuple[tuple[re.Pattern[str], str, float], ...]


def _load_registry() -> tuple[SupplierProfile, ...]:
    try:
        raw = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not load supplier registry at {REGISTRY_PATH}: {exc}") from exc
    if raw.get("schema_version") != 1 or not isinstance(raw.get("suppliers"), list):
        raise RuntimeError("Supplier registry has an unsupported schema.")

    profiles: list[SupplierProfile] = []
    seen_ids: set[str] = set()
    for item in raw["suppliers"]:
        supplier_id = str(item.get("id", ""))
        if not supplier_id or supplier_id in seen_ids:
            raise RuntimeError(f"Supplier registry contains a missing or duplicate id: {supplier_id!r}.")
        seen_ids.add(supplier_id)
        try:
            brands = tuple(re.compile(pattern, re.IGNORECASE) for pattern in item["brand_patterns"])
            features = tuple(
                (re.compile(feature["pattern"], re.IGNORECASE), feature["reason"], float(feature["weight"]))
                for feature in item["feature_patterns"]
            )
        except (KeyError, TypeError, re.error, ValueError) as exc:
            raise RuntimeError(f"Supplier registry entry {supplier_id!r} is invalid: {exc}") from exc
        if not brands or any(weight < 0 or weight > 1 for _, _, weight in features):
            raise RuntimeError(f"Supplier registry entry {supplier_id!r} has invalid recognition rules.")
        profiles.append(SupplierProfile(
            id=supplier_id,
            name=str(item["name"]),
            version=str(item["version"]),
            parser_id=str(item["parser_id"]),
            country=str(item.get("country", "")),
            brand_patterns=brands,
            feature_patterns=features,
        ))
    return tuple(profiles)


SUPPLIER_REGISTRY = _load_registry()


def _metadata_text(metadata: dict[str, Any]) -> str:
    return " ".join(str(value) for key, value in metadata.items() if key.lower() in {"title", "author", "subject", "keywords"})


def _fingerprint_tokens(value: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9&'-]{2,}", value.casefold())
    return list(dict.fromkeys(token for token in tokens if token not in FINGERPRINT_STOP_WORDS))


def _extract_column_names(text: str) -> list[str]:
    labels: list[str] = []
    for line in text.splitlines():
        normalized_line = " ".join(line.split())
        if not normalized_line:
            continue
        for aliases in FINGERPRINT_LABELS.values():
            for alias in aliases:
                match = re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", normalized_line, re.IGNORECASE)
                if match:
                    label = match.group(0).strip()
                    if label.casefold() not in {existing.casefold() for existing in labels}:
                        labels.append(label)
    return labels


def _suggest_supplier_name(text: str, pages: list[dict[str, Any]], metadata: dict[str, Any]) -> str | None:
    labelled = re.search(
        r"\b(?:supplier|vendor|seller)\s*(?:name)?\s*[:#-]\s*([^\n|]{2,100})",
        text,
        re.IGNORECASE,
    )
    if labelled:
        candidate = " ".join(labelled.group(1).split()).strip(" -:")
        if candidate:
            return candidate

    metadata_name = next(
        (str(metadata.get(key)).strip() for key in ("author", "title") if metadata.get(key)),
        "",
    )
    if metadata_name and len(metadata_name) <= 100 and not re.search(r"\b(?:purchase order|invoice|statement)\b", metadata_name, re.I):
        return metadata_name

    generic = {
        "purchase", "order", "invoice", "tax", "invoice", "delivery", "note",
        "bill", "page", "customer", "supplier", "vendor", "ship", "to", "from",
    }
    for line in "\n".join(str(page.get("header_text", "")) for page in pages).splitlines():
        candidate = " ".join(line.split()).strip(" -:")
        words = re.findall(r"[A-Za-z][A-Za-z&'.-]*", candidate)
        if not words or len(words) > 5 or candidate.casefold() in generic:
            continue
        if len(words) <= 4 and not any(word.casefold() in generic for word in words):
            return candidate[:100]

    for line in text.splitlines()[:16]:
        candidate = " ".join(line.split()).strip(" -:")
        words = re.findall(r"[A-Za-z][A-Za-z&'.-]*", candidate)
        if 1 <= len(words) <= 4 and not any(word.casefold() in generic for word in words):
            if not re.search(r"\d", candidate):
                return candidate[:100]
    return None


def _build_supplier_fingerprint(
    text: str,
    pages: list[dict[str, Any]],
    metadata: dict[str, Any],
    mappings: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], str | None]:
    header_text = " ".join(str(page.get("header_text", "")) for page in pages)
    footer_text = " ".join(str(page.get("footer_text", "")) for page in pages)
    column_names = _extract_column_names(text)
    totals_labels = [
        label
        for labels in FOOTER_TOTALS.values()
        for label in labels
        if re.search(label, text, re.IGNORECASE)
    ]
    identity_text = f"{_metadata_text(metadata)} {header_text}"
    identity_name = _suggest_supplier_name(text, pages, metadata)
    identity_clues = _fingerprint_tokens(identity_text)
    if identity_name:
        identity_clues.extend(token for token in _fingerprint_tokens(identity_name) if token not in identity_clues)

    positioned_anchors = []
    for page in pages:
        page_width = max(float(page.get("rect", {}).get("width", 1.0)), 1.0)
        positioned_anchors.extend(
            round((anchor * 12) / page_width, 3)
            for anchor, count in page.get("x_anchors", {}).items()
            if count >= 3
        )
    column_positions = sorted(set(positioned_anchors))[:16]
    fingerprint = {
        "headerKeywords": _fingerprint_tokens(header_text),
        "footerKeywords": _fingerprint_tokens(footer_text),
        "columnNames": column_names,
        "tableLayout": {
            "columnPositions": column_positions,
            "columnCount": len(column_names),
            "alignedXAnchors": sum(int(page.get("aligned_x_anchors", 0)) for page in pages),
            "pageCount": len(pages),
            "hasSampleRows": bool(_sample_rows(text)),
        },
        "totalsLabels": list(dict.fromkeys(totals_labels)),
        "supplierIdentityClues": identity_clues,
        "suggestedName": identity_name,
        "detectedColumnFields": sorted(mappings),
    }
    return fingerprint, identity_name


def _read_pdf(file_bytes: bytes) -> dict[str, Any]:
    try:
        import fitz
    except ImportError as exc:
        raise ValueError(f"PDF analysis requires PyMuPDF: {exc}") from exc
    try:
        document = fitz.open(stream=file_bytes, filetype="pdf")
    # PyMuPDF uses different native exception classes across supported releases.
    except Exception as exc:
        raise ValueError(f"Could not open uploaded PDF: {exc}") from exc

    with document:
        page_count = len(document)
        if page_count == 0:
            raise ValueError("The PDF contains no pages.")
        if page_count > MAX_PDF_PAGES:
            raise ValueError(f"The PDF has {page_count} pages; the maximum analyzed length is {MAX_PDF_PAGES}.")

        pages: list[dict[str, Any]] = []
        metadata = document.metadata or {}
        for page_number, page in enumerate(document, start=1):
            text = page.get_text("text")
            words = page.get_text("words", sort=True)
            blocks = page.get_text("blocks")
            page_area = max(float(page.rect.width * page.rect.height), 1.0)
            image_area = 0.0
            images = page.get_images(full=True)
            image_rects = []
            for image in images:
                for rect in page.get_image_rects(image[0]):
                    image_area += float(rect.width * rect.height)
                    image_rects.append(rect)
            x_anchors: dict[int, int] = {}
            for word in words:
                x_anchor = round(float(word[0]) / 12)
                x_anchors[x_anchor] = x_anchors.get(x_anchor, 0) + 1
            header_text = " ".join(
                str(word[4]) for word in words if float(word[1]) <= float(page.rect.height) * 0.2
            )
            footer_text = " ".join(
                str(word[4]) for word in words if float(word[3]) >= float(page.rect.height) * 0.85
            )
            pages.append({
                "page_number": page_number,
                "text": text,
                "word_count": len(words),
                "block_count": sum(1 for block in blocks if len(block) > 4 and str(block[4]).strip()),
                "image_area_ratio": min(1.0, image_area / page_area),
                "image_count": len(images),
                "header_text": header_text,
                "footer_text": footer_text,
                "aligned_x_anchors": sum(1 for count in x_anchors.values() if count >= 3),
                "x_anchors": x_anchors,
                "rect": {"width": float(page.rect.width), "height": float(page.rect.height)},
            })
        return {"pages": pages, "metadata": metadata, "page_count": page_count}


def _ocr_page(file_bytes: bytes, page_number: int, language: str = "eng") -> dict[str, Any]:
    try:
        import fitz
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        return {"status": "unavailable", "reason": f"OCR dependencies are unavailable: {exc}", "text": "", "confidence": None}

    if not shutil.which("tesseract"):
        return {"status": "unavailable", "reason": "Tesseract executable is not installed.", "text": "", "confidence": None}

    try:
        with fitz.open(stream=file_bytes, filetype="pdf") as document:
            page = document[page_number - 1]
            scale = OCR_DPI / 72
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            result = pytesseract.image_to_data(
                image,
                lang=language,
                output_type=pytesseract.Output.DICT,
                timeout=OCR_PAGE_TIMEOUT_SECONDS,
            )
            scale = OCR_DPI / 72
    except (RuntimeError, ValueError, OSError) as exc:
        return {"status": "failed", "reason": f"OCR failed on page {page_number}: {exc}", "text": "", "confidence": None}
    finally:
        if "image" in locals():
            image.close()

    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []
    word_boxes: list[tuple[float, float, float, float, str]] = []
    for index, value in enumerate(result["text"]):
        word = str(value).strip()
        if not word:
            continue
        left = float(result["left"][index]) / scale
        top = float(result["top"][index]) / scale
        width = float(result["width"][index]) / scale
        height = float(result["height"][index]) / scale
        word_boxes.append((left, top, left + width, top + height, word))
        key = (int(result["block_num"][index]), int(result["par_num"][index]), int(result["line_num"][index]))
        lines.setdefault(key, []).append(word)
        try:
            confidence = float(result["conf"][index])
        except (TypeError, ValueError):
            continue
        if confidence >= 0:
            confidences.append(confidence)
    text = "\n".join(" ".join(words) for words in lines.values())
    return {
        "status": "completed" if text else "empty",
        "reason": None if text else f"OCR returned no text on page {page_number}.",
        "text": text,
        "confidence": round(statistics.mean(confidences), 1) if confidences else None,
        "word_boxes": word_boxes,
    }


def _ocr_language_for_document(native_text: str) -> str:
    return "eng+ben" if re.search(r"[\u0980-\u09ff]", native_text) else "eng"


def _classify_pages(file_bytes: bytes, pages: list[dict[str, Any]], native_text: str) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    ocr_results: list[dict[str, Any]] = []
    extraction_pages: list[dict[str, Any]] = []
    language = _ocr_language_for_document(native_text)
    for page in pages:
        text = str(page["text"])
        image_coverage = float(page["image_area_ratio"])
        needs_ocr = len(text.strip()) < 40 or (image_coverage >= 0.6 and len(text.strip()) < 200)
        if needs_ocr:
            result = _ocr_page(file_bytes, int(page["page_number"]), language)
            ocr_results.append({
                "page": page["page_number"],
                **{key: value for key, value in result.items() if key not in {"text", "word_boxes"}},
            })
            if result["text"]:
                page = {
                    **page,
                    "text": result["text"],
                    "ocr_confidence": result["confidence"],
                    "ocr_words": result["word_boxes"],
                    "ocr_used": True,
                }
            else:
                page = {**page, "ocr_confidence": result["confidence"], "ocr_used": False}
        else:
            page = {**page, "ocr_used": False}
        extraction_pages.append(page)

    page_modes = ["ocr" if page.get("ocr_used") else "text" if len(str(page["text"]).strip()) >= 40 else "empty" for page in extraction_pages]
    if "ocr" in page_modes and "text" in page_modes:
        document_type = "mixed"
    elif "ocr" in page_modes:
        document_type = "scanned"
    elif "text" in page_modes:
        document_type = "text"
    else:
        document_type = "unreadable"
    return document_type, extraction_pages, ocr_results


def _detect_supplier(text: str, metadata_text: str) -> dict[str, Any]:
    evidence_text = f"{text}\n{metadata_text}"
    candidates: list[dict[str, Any]] = []
    for profile in SUPPLIER_REGISTRY:
        brand_matches = [pattern.search(evidence_text) for pattern in profile.brand_patterns]
        brand_match = next((match for match in brand_matches if match), None)
        features = [
            (pattern, reason, weight)
            for pattern, reason, weight in profile.feature_patterns
            if pattern.search(evidence_text)
        ]
        score = 0.0
        reasons: list[str] = []
        if brand_match:
            score += 0.70
            reasons.append(f'{profile.name} supplier name detected')
        for _, reason, weight in features:
            score += weight
            reasons.append(reason)
        score = min(99.3, score * 100)
        candidates.append({
            "supplier": profile.name,
            "supplierId": profile.id,
            "parserId": profile.parser_id,
            "version": profile.version,
            "confidence": round(score, 1),
            "reasons": reasons,
            "hasBrandMatch": brand_match is not None,
        })
    candidates.sort(key=lambda candidate: candidate["confidence"], reverse=True)
    top = candidates[0] if candidates else None
    second_score = candidates[1]["confidence"] if len(candidates) > 1 else 0.0
    is_known = bool(
        top
        and top["hasBrandMatch"]
        and top["confidence"] >= SUPPLIER_THRESHOLD
        and top["confidence"] - second_score >= SUPPLIER_MARGIN_THRESHOLD
    )
    if is_known:
        status = "SUPPORTED"
        selected = top
        confidence = top["confidence"]
        reasons = top["reasons"]
    else:
        status = "UNKNOWN"
        selected = None
        confidence = min(23.0, top["confidence"]) if top else 0.0
        reasons = top["reasons"] if top else []
    return {
        "supplier": selected["supplier"] if selected else None,
        "supplierId": selected["supplierId"] if selected else None,
        "parserId": selected["parserId"] if selected else None,
        "version": selected["version"] if selected else None,
        "confidence": round(confidence, 1),
        "status": status,
        "detectionReasons": reasons,
        "alternatives": [
            {"supplier": item["supplier"], "confidence": item["confidence"]}
            for item in candidates[:3]
        ],
    }


def _detect_columns(text: str) -> tuple[dict[str, dict[str, Any]], list[str]]:
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    mappings: dict[str, dict[str, Any]] = {}
    possible_headers: list[str] = []
    for field, patterns in TABLE_HEADERS.items():
        matches: list[str] = []
        for line in lines:
            if any(re.search(pattern, line, re.IGNORECASE) for pattern in patterns):
                matches.append(line)
                if line not in possible_headers:
                    possible_headers.append(line)
        if matches:
            mappings[field] = {
                "headerCandidates": matches[:5],
                "confidence": min(98.0, 68.0 + 8.0 * (len(matches) - 1)),
            }
    return mappings, possible_headers[:20]


def _sample_rows(text: str) -> list[dict[str, str]]:
    samples: list[dict[str, str]] = []
    for line in text.splitlines():
        normalized = " ".join(line.split())
        if not normalized or len(samples) >= 5:
            continue
        if re.match(r"^\d{1,4}\s+\S+", normalized) and re.search(r"\d", normalized[3:]):
            samples.append({"text": normalized[:240]})
    return samples


def _find_po_number(text: str) -> str | None:
    for pattern in PO_PATTERNS:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(0)
    return None


def _template_name(supplier_name: str | None) -> str:
    name = supplier_name or "UnknownSupplier"
    slug = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "", slug)[:40] or "UnknownSupplier"
    return f"{slug}_v1"


def _discover_parser_candidate(
    supplier: dict[str, Any],
    mappings: dict[str, dict[str, Any]],
    possible_headers: list[str],
    sample_rows: list[dict[str, str]],
    pages: list[dict[str, Any]],
    text: str,
) -> dict[str, Any]:
    columns = {field: value for field, value in mappings.items()}
    footer_rules = {
        field: [pattern for pattern in patterns if re.search(pattern, text, re.IGNORECASE)]
        for field, patterns in FOOTER_TOTALS.items()
    }
    footer_rules = {field: patterns for field, patterns in footer_rules.items() if patterns}
    return {
        "parserName": _template_name(supplier.get("supplier")),
        "schemaVersion": 1,
        "headerPatterns": possible_headers,
        "columnMappings": columns,
        "tableStartCandidates": [
            {"page": page["page_number"], "line": line_index + 1, "text": line[:200]}
            for page in pages
            for line_index, line in enumerate(str(page["text"]).splitlines())
            if re.search(r"\b(?:article|item|product|barcode|ean|sku)\b", line, re.IGNORECASE)
        ][:10],
        "footerRules": footer_rules,
        "purchaseOrderNumber": _find_po_number(text),
        "supplierInformation": {
            "name": supplier.get("supplier"),
            "country": None,
        },
        "sampleRows": sample_rows,
        "requiresHumanValidation": True,
        "publicationAllowed": False,
    }


def _automatic_column_mappings(fingerprint: dict[str, Any]) -> dict[str, str]:
    field_aliases = {
        "article_code": "article_code",
        "article_description": "article_description",
        "quantity": "quantity",
        "uom": "uom",
        "purchase_price": "purchase_price",
        "unit_vat": "unit_vat",
        "net_price": "net_price",
        "mrp": "mrp",
        "total_vat": "total_vat",
        "total_amount": "total_amount",
    }
    columns = [str(column) for column in fingerprint.get("columnNames", [])]
    mappings: dict[str, str] = {}
    used_columns: set[str] = set()
    for field, alias_group in field_aliases.items():
        aliases = [
            re.sub(r"[^a-z0-9]+", "", alias.casefold())
            for alias in FINGERPRINT_LABELS[alias_group]
        ]
        candidates = [
            (aliases.index(re.sub(r"[^a-z0-9]+", "", column.casefold())), column)
            for column in columns
            if re.sub(r"[^a-z0-9]+", "", column.casefold()) in aliases
            and column.casefold() not in used_columns
        ]
        if candidates:
            _alias_priority, column = min(candidates)
            mappings[field] = column
            used_columns.add(column.casefold())
    return mappings


def _automatic_supplier_name(
    identity_name: str | None,
    fingerprint_key: str,
    text: str,
    metadata: dict[str, Any],
) -> str:
    if identity_name:
        first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
        explicit_label = re.search(
            r"\b(?:supplier|vendor|seller)\s*(?:name)?\s*[:#-]",
            text,
            re.IGNORECASE,
        )
        metadata_names = {
            str(metadata.get(key, "")).strip().casefold()
            for key in ("title", "author")
        }
        if (
            explicit_label
            or identity_name.casefold() == first_line.casefold()
            or identity_name.casefold() in metadata_names
        ):
            return identity_name
    return f"Unknown Supplier {fingerprint_key[:8]}"


def _confidence_report(
    supplier: dict[str, Any],
    mappings: dict[str, dict[str, Any]],
    possible_headers: list[str],
    sample_rows: list[dict[str, str]],
    rows: list[dict[str, Any]],
    footer_totals: dict[str, Any],
    document_type: str,
    ocr_results: list[dict[str, Any]],
) -> dict[str, Any]:
    table_score = 20.0
    if len(mappings) >= 2:
        table_score += min(35.0, (len(mappings) - 1) * 8.0)
    if possible_headers:
        table_score += 15.0
    if sample_rows or rows:
        table_score += 30.0
    table_score = min(table_score, 98.0)

    extracted_fields = 0
    if rows:
        for field in ("article_code", "article_description", "quantity", "uom", "purchase_price", "total_amount"):
            if any(row.get(field) not in (None, "", 0) for row in rows):
                extracted_fields += 1
    else:
        extracted_fields = len(mappings)
    column_score = round(100 * min(extracted_fields, 6) / 6, 1)
    if document_type == "scanned":
        ocr_scores = [item["confidence"] for item in ocr_results if item.get("confidence") is not None]
        if ocr_scores:
            column_score *= statistics.mean(ocr_scores) / 100
    total_score = 60.0
    if rows:
        total_score = 80.0
        if footer_totals:
            row_amount = sum(float(row.get("total_amount", 0) or 0) for row in rows)
            if "total_amount" in footer_totals and abs(row_amount - float(footer_totals["total_amount"])) <= max(0.05, abs(row_amount) * 0.01):
                total_score = 95.0
            else:
                total_score = 55.0
    total_score = round(max(0.0, min(100.0, total_score)), 1)
    supplier_score = float(supplier["confidence"])
    overall = round(
        0.25 * supplier_score
        + 0.25 * table_score
        + 0.35 * column_score
        + 0.15 * total_score,
        1,
    )
    return {
        "supplierConfidence": round(supplier_score, 1),
        "tableConfidence": round(table_score, 1),
        "columnConfidence": round(column_score, 1),
        "totalConfidence": total_score,
        "overallConfidence": overall,
        "requiresHumanReview": overall < AUTOMATIC_EXTRACTION_THRESHOLD or supplier["status"] != "SUPPORTED",
        "aiEscalationRecommended": overall < AUTOMATIC_EXTRACTION_THRESHOLD,
        "thresholds": {
            "supplier": SUPPLIER_THRESHOLD,
            "supplierMargin": SUPPLIER_MARGIN_THRESHOLD,
            "automaticExtraction": AUTOMATIC_EXTRACTION_THRESHOLD,
        },
        "method": "Heuristic estimate; not a calibrated probability or measured accuracy.",
    }


def _extract_rows_for_strategy(
    pages: list[dict[str, Any]],
    source_file: str,
    parser_id: str | None,
) -> tuple[list[dict[str, Any]], str]:
    rows: list[dict[str, Any]] = []
    strategy = parser_id or "generic_heuristic"
    parsers = {
        "fresh": _extract_fresh_rows,
        "best_buy": _extract_best_buy_rows,
        "agora": _extract_agora_rows,
    }
    for page in pages:
        text = str(page["text"])
        po_number = extract_po_number(text, "N/A")
        page_number = int(page["page_number"])
        if parser_id in parsers:
            parsed = parsers[parser_id](text.splitlines(), source_file, page_number, po_number)
        else:
            parsed = extract_rows_from_pdf_text(text, source_file, po_number, page_number)
        if not parsed and parser_id in parsers:
            parsed = extract_rows_from_pdf_text(text, source_file, po_number, page_number)
            if parsed:
                strategy = f"{parser_id}_fallback"
        rows.extend(parsed)
    return rows, strategy


def _row_quality_score(rows: list[dict[str, Any]], mappings: dict[str, str]) -> float:
    if not rows or not mappings:
        return 0.0
    valid_values = 0
    for row in rows:
        for field in mappings:
            value = row.get(field)
            if field == "article_code":
                valid = bool(value) and not str(value).startswith("AUTO-")
            elif field == "article_description":
                valid = bool(str(value or "").strip()) and any(
                    character.isalpha() for character in str(value)
                )
            elif field == "uom":
                valid = bool(str(value or "").strip())
            else:
                try:
                    valid = Decimal(str(value or 0).replace(",", "")) > 0
                except InvalidOperation:
                    valid = False
            valid_values += int(valid)
    return valid_values / (len(rows) * len(mappings))


def analyze_document(
    file_bytes: bytes,
    filename: str,
    *,
    observe_unknown: bool = False,
    force_candidate: bool = False,
    record_statistics: bool = True,
    preview_mappings: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not file_bytes:
        raise ValueError("The uploaded PDF is empty.")
    pdf = _read_pdf(file_bytes)
    native_text = "\n".join(page["text"] for page in pdf["pages"])
    document_type, pages, ocr_results = _classify_pages(file_bytes, pdf["pages"], native_text)
    text = "\n".join(str(page["text"]) for page in pages)
    metadata_text = _metadata_text(pdf["metadata"]) + "\n" + "\n".join(
        str(page.get("header_text", "")) + "\n" + str(page.get("footer_text", ""))
        for page in pages
    )
    supplier = _detect_supplier(text, metadata_text)
    mappings, possible_headers = _detect_columns(text)
    sample_rows = _sample_rows(text)
    fingerprint, identity_name = _build_supplier_fingerprint(text, pages, pdf["metadata"], mappings)
    if preview_mappings is not None:
        preview_mappings = validate_column_mappings(preview_mappings)
        available_columns = {
            str(column).casefold()
            for column in fingerprint.get("columnNames", [])
        }
        invalid_columns = [
            column for column in preview_mappings.values()
            if column.casefold() not in available_columns
        ]
        if invalid_columns:
            raise ValueError(
                f"Mapped columns were not found in this PDF: {', '.join(invalid_columns)}."
            )
        learning = None
    else:
        learning = match_and_observe_fingerprint(
            fingerprint,
            identity_name,
            observe_unknown=observe_unknown and force_candidate,
            update_last_seen=record_statistics,
        )
        if supplier["status"] == "UNKNOWN" and not (observe_unknown and force_candidate):
            learning = match_and_observe_fingerprint(
                fingerprint,
                identity_name,
                observe_unknown=learning["status"] != "registered_match",
                update_last_seen=record_statistics,
            )
    parser_candidate = None
    auto_activated = False
    if supplier["status"] == "UNKNOWN":
        parser_candidate = _discover_parser_candidate(
            supplier, mappings, possible_headers, sample_rows, pages, text
        )
        if learning and learning["status"] == "registered_match":
            matched_template = next(
                (
                    item for item in get_registry_summary()["suppliers"]
                    if item["id"] == learning["supplier"]["id"]
                ),
                None,
            )
            parser_candidate["activation"] = {
                "status": "matched_existing",
                "supplierId": learning["supplier"]["supplierId"],
                "supplierName": learning["supplier"]["supplierName"],
                "parserVersion": learning["supplier"]["parserVersion"],
                "automaticallyActivated": bool(
                    matched_template
                    and matched_template.get("parserMetadata", {}).get("automaticallyActivated")
                ),
            }
        elif preview_mappings is None and learning:
            fingerprint_key = fingerprint_id(fingerprint)
            existing_inactive_template = next(
                (
                    item for item in get_registry_summary()["suppliers"]
                    if fingerprint_id(item["fingerprint"]) == fingerprint_key
                    and item.get("lifecycleStatus") != "Approved"
                ),
                None,
            )
            if existing_inactive_template:
                parser_candidate["activation"] = {
                    "status": "not_activated",
                    "reason": (
                        f"Matching template is {existing_inactive_template.get('lifecycleStatus', 'inactive')}; "
                        "automatic activation will not override its lifecycle state."
                    ),
                }
            else:
                automatic_mappings = _automatic_column_mappings(fingerprint)
                try:
                    automatic_mappings = validate_column_mappings(automatic_mappings)
                except ValueError as exc:
                    parser_candidate["activation"] = {
                        "status": "not_activated",
                        "reason": str(exc),
                    }
                else:
                    try:
                        registered = register_supplier_template(
                            candidate_fingerprint_id=learning["fingerprintId"],
                            supplier_name=_automatic_supplier_name(
                                identity_name,
                                learning["fingerprintId"],
                                text,
                                pdf["metadata"],
                            ),
                            column_mappings=automatic_mappings,
                            automatically_activated=True,
                        )
                    except ValueError as exc:
                        parser_candidate["activation"] = {
                            "status": "failed",
                            "reason": str(exc),
                        }
                    else:
                        auto_activated = True
                        parser_candidate["requiresHumanValidation"] = False
                        parser_candidate["publicationAllowed"] = True
                        parser_candidate["activation"] = {
                            "status": "activated",
                            "automaticallyActivated": True,
                            "supplierId": registered["supplierId"],
                            "supplierName": registered["supplierName"],
                            "parserVersion": registered["parserVersion"],
                            "columnMappings": automatic_mappings,
                        }
                        learning = match_and_observe_fingerprint(
                            fingerprint,
                            identity_name,
                            observe_unknown=False,
                            update_last_seen=record_statistics,
                        )
    learned_template_id = None
    learned_template = None
    if supplier["status"] == "UNKNOWN" and learning and learning["status"] == "registered_match":
        learned_template_id = learning["supplier"]["id"]
        learned_template = next(
            (item for item in get_registry_summary()["suppliers"] if item["id"] == learned_template_id),
            None,
        )
        if learned_template is None:
            raise RuntimeError("The matched learned supplier template is no longer available.")
        supplier = {
            **supplier,
            "supplier": learning["supplier"]["supplierName"],
            "supplierId": learning["supplier"]["supplierId"],
            "parserId": "learned_layout",
            "version": learning["supplier"]["parserVersion"],
            "confidence": learning["similarity"],
            "status": "SUPPORTED",
            "detectionReasons": [
                *supplier["detectionReasons"],
                f"Learned template match: {learning['similarity']}%",
            ],
        }

    if preview_mappings is not None:
        rows = extract_learned_rows(
            file_bytes,
            filename,
            {"columnMappings": preview_mappings},
            pages,
        )
        selected_strategy = "training_preview" if rows else "training_preview_no_rows"
    elif learned_template:
        rows = extract_learned_rows(file_bytes, filename, learned_template, pages)
        selected_strategy = "learned_layout" if rows else "learned_layout_no_rows"
    else:
        rows, selected_strategy = _extract_rows_for_strategy(pages, filename, supplier["parserId"])
    if (
        learned_template
        and learned_template.get("parserMetadata", {}).get("automaticallyActivated")
    ):
        legacy_rows, _legacy_strategy = _extract_rows_for_strategy(pages, filename, None)
        if _row_quality_score(legacy_rows, learned_template["columnMappings"]) > _row_quality_score(
            rows, learned_template["columnMappings"]
        ):
            rows = legacy_rows
            selected_strategy = "generic_heuristic_fallback"
            if parser_candidate and parser_candidate.get("activation"):
                parser_candidate["activation"]["extractionFallback"] = (
                    "The existing parser produced more populated mapped fields than the automatic template."
                )
    if learned_template_id and record_statistics:
        record_template_match(
            learned_template_id,
            selected_strategy == "learned_layout" and bool(rows),
        )
    footer_totals = extract_document_totals([str(page["text"]) for page in pages], rows)
    confidence = _confidence_report(
        supplier, mappings, possible_headers, sample_rows, rows, footer_totals, document_type, ocr_results
    )
    if auto_activated or (
        learned_template
        and learned_template.get("parserMetadata", {}).get("automaticallyActivated")
    ):
        confidence["requiresHumanReview"] = True
    if record_statistics:
        suggested_supplier = (learning or {}).get("suggestedSupplier") or {}
        analytics_supplier_id = (
            (learned_template or {}).get("supplierId")
            or supplier.get("supplierId")
            or (suggested_supplier.get("supplierId") if suggested_supplier.get("registered") else None)
        )
        record_analysis_statistics(
            recognized=supplier["status"] != "UNKNOWN",
            failed=supplier["status"] == "UNKNOWN" or not rows,
            supplier_id=str(analytics_supplier_id or "") or None,
            supplier_name=(
                supplier.get("supplier")
                or (suggested_supplier.get("supplierName") if suggested_supplier.get("registered") else None)
                or fingerprint.get("suggestedName")
            ),
            version=str(supplier.get("version")) if supplier.get("version") else None,
            confidence=float(supplier.get("confidence", 0)),
            result=(
                "unknown_success" if supplier["status"] == "UNKNOWN" and rows
                else "unknown" if supplier["status"] == "UNKNOWN"
                else "recognized_success" if rows
                else "recognized_failed"
            ),
        )
    return {
        "filename": filename,
        "documentType": document_type,
        "pageCount": pdf["page_count"],
        "layout": [
            {
                "page": page["page_number"],
                "wordCount": page["word_count"],
                "textBlockCount": page["block_count"],
                "imageCount": page["image_count"],
                "imageCoverage": round(page["image_area_ratio"], 3),
                "alignedXAnchors": page["aligned_x_anchors"],
            }
            for page in pages
        ],
        "supplier": supplier,
        "parser": {
            "selected": selected_strategy if rows else None,
            "registryVersion": supplier["version"],
            "rowsExtracted": len(rows),
            "fallbackUsed": selected_strategy.endswith("_fallback"),
        },
        "confidence": confidence,
        "extractionConfidence": confidence["columnConfidence"],
        "detectedColumns": mappings,
        "possibleHeaders": possible_headers,
        "sampleRows": sample_rows if supplier["status"] == "UNKNOWN" else [],
        "parserCandidateReport": parser_candidate,
        "fingerprint": fingerprint,
        "learning": learning,
        "purchaseOrderNumber": _find_po_number(text),
        "footerTotals": {key: str(value) for key, value in footer_totals.items()},
        "ocr": {
            "engine": "Tesseract",
            "pages": ocr_results,
            "status": "not_needed" if document_type == "text" else (
                "completed" if any(page.get("ocr_used") for page in pages) else "unavailable_or_empty"
            ),
        },
        "rows": rows,
        "documentMetadata": {
            "title": pdf["metadata"].get("title") or None,
            "author": pdf["metadata"].get("author") or None,
        },
    }
