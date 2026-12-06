import re
from decimal import Decimal


def normalize_article_code(value: str) -> str:
    if value is None:
        return ""
    cleaned = str(value).strip()
    cleaned = cleaned.replace(",", "")
    cleaned = cleaned.replace("\n", "")
    cleaned = cleaned.replace("\r", "")
    cleaned = re.sub(r"\s+", "", cleaned)
    cleaned = cleaned.replace("\u00a0", "")
    return cleaned


def normalize_description(value: str) -> str:
    if value is None:
        return ""
    text = str(value)
    text = text.replace("\r", " ")
    text = text.replace("\n", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def decimal_value(value) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))
