from __future__ import annotations

import re
from typing import Any

from app.services.file_service import read_document_bytes


def extract_header_fields(text: str) -> dict[str, str]:
    if not text:
        return {}

    lower = text.lower()
    def capture(pattern: str) -> str:
        match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        return match.group(1).strip() if match else ""

    delivery_address = ""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^\s*delivery\s+address\s*:\s*(.*?)\s*$", line, flags=re.IGNORECASE)
        if not match:
            continue
        address_parts = [match.group(1)] if match.group(1) else []
        for following_line in lines[index + 1:]:
            value = " ".join(following_line.split())
            if not value:
                if address_parts:
                    break
                continue
            if re.match(r"^(?:delivery\s+name|contact\s+(?:no|person)|order\s+no|s/l\b|total\s*:)", value, flags=re.IGNORECASE):
                break
            address_parts.append(value)
        delivery_address = " ".join(address_parts)
        break

    basic = {
        "company_name": capture(r"^\s*(?:company\s+name|company)\s*[:\-]\s*([^\r\n]+)"),
        "po_number": capture(r"^\s*(?:purchase\s+order\s+no|order\s*(?:no\.?|number)|po\.?\s*(?:no\.?|number))\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9/.-]*)"),
        "supplier": capture(r"^\s*(?:to|supplier|vendor)\s*[:\-]\s*([^\r\n]+)"),
        "vendor_address": capture(r"^\s*vendor\s+address\s*[:\-]\s*([^\r\n]+)"),
        "contact_no": capture(r"^\s*contact\s+no\s*[:\-]\s*([^\r\n]+)"),
        "contact_person": capture(r"^\s*contact\s+person\s*[:\-]\s*([^\r\n]+)"),
        "delivery_name": capture(r"^\s*delivery\s+name\s*[:\-]\s*([^\r\n]+)"),
        "delivery_address": delivery_address or capture(r"^\s*(?:ship\s+to|address)\s*[:\-]\s*([^\r\n]+)"),
        "po_date": capture(r"^\s*(?:po\s+)?date\s*[:\-]\s*([^\r\n]+)"),
        "delivery_date": capture(r"^\s*del[ei]very\s+date\s*[:\-]\s*([^\r\n]+)"),
    }

    if not any(basic.values()):
        for token in ["VAT Registered Address", "BIN", "Supplier", "Delivery Address", "Purchase Order"]:
            if token.lower() in lower:
                basic["has_common_header"] = "true"
                break

    return basic


def validate_common_header(files: list[dict[str, Any]]) -> dict[str, Any]:
    extracted: list[dict[str, str]] = []
    for item in files:
        payload = read_document_bytes(item)
        import fitz
        with fitz.open(stream=payload, filetype="pdf") as doc:
            text = "\n".join(getattr(page, "get_text")() for page in doc)
        extracted.append(extract_header_fields(text))

    if not extracted:
        return {"valid": False, "reason": "No readable PDF headers were extracted."}

    reference = extracted[0]
    mismatches: list[str] = []
    for key in ["company_name", "po_number", "supplier", "delivery_address", "po_date"]:
        values = {str(item.get(key, "")) for item in extracted if item.get(key)}
        if len(values) > 1:
            mismatches.append(f"Header field mismatch: {key} ({sorted(values)})")

    return {
        "valid": len(mismatches) == 0,
        "reason": "Header fields match across all PDFs." if not mismatches else "; ".join(mismatches),
        "fields": reference,
        "mismatches": mismatches,
    }
