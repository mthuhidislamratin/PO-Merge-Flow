from fastapi import APIRouter

from app.models.schemas import ExtractedRow
from app.services.processor import build_consolidated_rows

router = APIRouter(prefix="/processing", tags=["processing"])


@router.post("/consolidate")
async def consolidate_rows(rows: list[ExtractedRow]):
    return build_consolidated_rows(rows)
