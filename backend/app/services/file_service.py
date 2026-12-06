from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from app.core.config import MAX_BATCH_FILES, MAX_BATCH_UPLOAD_BYTES, MAX_UPLOAD_BYTES, TEMP_DIR

logger = logging.getLogger(__name__)
UPLOAD_CHUNK_BYTES = 1024 * 1024


def _read_upload_bytes(file: UploadFile) -> bytes:
    if file.file is None:
        raise ValueError(f"Upload file {file.filename or 'unknown'} is unreadable.")

    file.file.seek(0)
    data = file.file.read()
    file.file.seek(0)
    return data


def validate_upload_files(
    files: list[UploadFile],
    *,
    stream_to_disk: bool = False,
) -> list[dict[str, Any]]:
    if not files:
        raise ValueError("At least one PDF file is required.")
    if stream_to_disk and len(files) > MAX_BATCH_FILES:
        raise ValueError(f"A batch can contain at most {MAX_BATCH_FILES} PDF files.")

    validated: list[dict[str, Any]] = []
    temporary_paths: list[str] = []
    total_size = 0
    try:
        for file in files:
            filename = file.filename or "unnamed.pdf"
            if not filename.lower().endswith(".pdf"):
                raise ValueError(f"File '{filename}' is not a PDF file.")

            if not stream_to_disk:
                content = _read_upload_bytes(file)
                size = len(content)
                if not content:
                    raise ValueError(f"File '{filename}' is empty.")
                if size > MAX_UPLOAD_BYTES:
                    raise ValueError(
                        f"File '{filename}' is too large. Maximum allowed size is {MAX_UPLOAD_BYTES / (1024 * 1024):.1f} MB."
                    )
                total_size += size
                validated.append({
                    "filename": filename,
                    "content_type": file.content_type or "application/pdf",
                    "size_bytes": size,
                    "content": content,
                    "temp_path": None,
                })
                continue

            file_path: str | None = None
            size = 0
            signature = bytearray()
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    prefix="po-mergeflow-",
                    suffix=".pdf",
                    dir=TEMP_DIR,
                    delete=False,
                ) as staged:
                    file_path = staged.name
                    temporary_paths.append(file_path)
                    if file.file is None:
                        raise ValueError(f"Upload file {filename} is unreadable.")
                    file.file.seek(0)
                    while chunk := file.file.read(UPLOAD_CHUNK_BYTES):
                        size += len(chunk)
                        total_size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise ValueError(
                                f"File '{filename}' is too large. Maximum allowed size is {MAX_UPLOAD_BYTES / (1024 * 1024):.1f} MB."
                            )
                        if total_size > MAX_BATCH_UPLOAD_BYTES:
                            raise ValueError(
                                f"The batch exceeds the {MAX_BATCH_UPLOAD_BYTES // (1024 * 1024)} MB total upload limit."
                            )
                        if len(signature) < 1024:
                            signature.extend(chunk[:1024 - len(signature)])
                        staged.write(chunk)
            finally:
                if file.file is not None:
                    file.file.seek(0)

            if size == 0:
                raise ValueError(f"File '{filename}' is empty.")
            if b"%PDF-" not in signature:
                raise ValueError(f"File '{filename}' does not have a valid PDF signature.")

            validated.append({
                "filename": filename,
                "content_type": file.content_type or "application/pdf",
                "size_bytes": size,
                "temp_path": file_path,
            })
    except Exception:
        cleanup_temp_files(temporary_paths)
        raise
    return validated


def read_document_bytes(item: dict[str, Any]) -> bytes:
    content = item.get("content")
    if isinstance(content, bytes):
        return content
    temp_path = item.get("temp_path")
    if not isinstance(temp_path, str):
        raise ValueError(f"Staged upload for '{item.get('filename', 'unknown')}' is unavailable.")
    path = Path(temp_path)
    if path.parent.resolve() != Path(TEMP_DIR).resolve():
        raise ValueError("Staged upload path is outside the configured temporary directory.")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError(f"Could not read staged PDF '{item.get('filename', 'unknown')}': {exc}") from exc


def cleanup_temp_files(paths: list[str]) -> None:
    for path in paths:
        try:
            file_path = Path(path)
            if file_path.exists():
                file_path.unlink()
        except OSError:
            logger.warning("Could not remove temporary upload file %s.", path, exc_info=True)
            continue
