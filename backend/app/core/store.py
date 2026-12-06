from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

BATCH_STORE: dict[str, dict[str, Any]] = {}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_batch(files: list[dict[str, Any]]) -> dict[str, Any]:
    batch_id = str(uuid4())
    batch = {
        "batch_id": batch_id,
        "files": files,
        "status": "uploaded",
        "progress": 0,
        "header_template_index": 0,
        "header_template_valid": False,
        "header_template_fields": {},
        "source_rows": [],
        "consolidated_rows": [],
        "intelligence_results": [],
        "file_results": [],
        "warnings": [],
        "summary": {},
        "error": None,
        "created_at": utc_now(),
        "updated_at": utc_now(),
    }
    BATCH_STORE[batch_id] = batch
    return batch


def get_batch(batch_id: str) -> dict[str, Any]:
    batch = BATCH_STORE.get(batch_id)
    if batch is None:
        raise KeyError(batch_id)
    return batch


def update_batch(batch_id: str, **changes: Any) -> dict[str, Any]:
    batch = get_batch(batch_id)
    batch.update(changes)
    batch["updated_at"] = utc_now()
    return batch


def clear_batches() -> int:
    cleared_count = len(BATCH_STORE)
    BATCH_STORE.clear()
    return cleared_count
