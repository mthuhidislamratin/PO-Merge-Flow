from fastapi import APIRouter, File, HTTPException, UploadFile

from app.models.schemas import UploadResponse
from app.services.file_service import validate_upload_files

router = APIRouter(prefix="/upload", tags=["upload"])


@router.post("", response_model=UploadResponse)
async def upload_pdfs(files: list[UploadFile] = File(...)):
    try:
        validated = validate_upload_files(files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    received = [item["filename"] for item in validated]
    return {
        "message": "Files received successfully.",
        "files_received": received,
    }
