from decimal import Decimal
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class StatusEnum(str, Enum):
    SINGLE = "Single"
    MERGED = "Merged"


class WarningType(str, Enum):
    MISSING_VALUE = "missing_value"
    LOW_OCR_CONFIDENCE = "low_ocr_confidence"
    ARITHMETIC_INCONSISTENCY = "arithmetic_inconsistency"
    DESCRIPTION_CONFLICT = "description_conflict"
    PRICE_DIFFERENCE = "price_difference"
    OCR_CORRECTION = "ocr_correction"


class SourceDocument(BaseModel):
    document_id: str
    source_file: str
    display_name: str
    po_number: str
    po_date: Optional[str] = None
    supplier_name: Optional[str] = None
    delivery_address: Optional[str] = None
    currency: str = "BDT"
    total_pages: int = 0
    processed: bool = False
    extracted_row_count: int = 0
    created_at: Optional[str] = None


class ExtractedRow(BaseModel):
    row_id: str
    document_id: str
    source_file: str
    source_page: int
    po_number: str
    article_code: str
    article_code_normalized: str
    article_description_original: str
    article_description_normalized: str
    quantity: Decimal
    uom: str
    purchase_price: Decimal
    unit_vat: Decimal
    net_price: Decimal
    total_vat: Decimal
    total_amount: Decimal
    mrp: Decimal = Decimal("0")
    confidence: float = 1.0
    warnings: list[str] = Field(default_factory=list)
    is_manually_edited: bool = False
    raw_values: dict[str, Any] = Field(default_factory=dict)


class WarningRecord(BaseModel):
    warning_id: str
    row_id: Optional[str] = None
    article_code: Optional[str] = None
    warning_type: WarningType
    message: str
    severity: str = "warning"
    source_file: Optional[str] = None
    source_page: Optional[int] = None
    created_at: Optional[str] = None


class ConsolidatedArticle(BaseModel):
    article_code: str
    article_code_normalized: str
    article_description: str
    total_qty: Decimal
    uom: str
    unit_price: Decimal
    unit_vat: Decimal
    net_price: Decimal
    total_vat: Decimal
    total_amount: Decimal
    mrp: Decimal = Decimal("0")
    source_count: int
    status: StatusEnum = StatusEnum.SINGLE
    source_files: list[str] = Field(default_factory=list)
    source_po_numbers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    source_row_ids: list[str] = Field(default_factory=list)


class ConsolidatedReport(BaseModel):
    report_id: str
    generated_at: str
    currency: str = "BDT"
    source_documents: list[str] = Field(default_factory=list)
    unique_products: int
    total_quantity: Decimal
    total_vat: Decimal
    total_amount: Decimal
    source_pdf_count: int
    source_po_count: int
    rows: list[ConsolidatedArticle] = Field(default_factory=list)


class ReviewRow(BaseModel):
    row_id: str
    article_code: str
    article_description: str
    quantity: Decimal
    uom: str
    purchase_price: Decimal
    unit_vat: Decimal
    net_price: Decimal
    total_vat: Decimal
    total_amount: Decimal
    source_file: str
    source_page: int
    source_po_number: str
    confidence: float
    is_valid: bool = True
    warnings: list[str] = Field(default_factory=list)
    edited_by_user: bool = False


class AuditEvent(BaseModel):
    audit_id: str
    event_type: str
    article_code: Optional[str] = None
    row_id: Optional[str] = None
    source_file: Optional[str] = None
    message: str
    before: Optional[dict[str, Any]] = None
    after: Optional[dict[str, Any]] = None
    created_at: Optional[str] = None


class UploadResponse(BaseModel):
    message: str
    files_received: list[str]
