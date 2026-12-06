from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.core.store import BATCH_STORE, get_batch

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}")
async def get_job(job_id: str) -> dict[str, Any]:
    try:
        batch = get_batch(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Job not found.") from exc

    return {
        "job_id": job_id,
        "status": batch.get("status"),
        "progress": batch.get("progress", 0),
        "summary": batch.get("summary"),
        "message": batch.get("error") or "Processing in progress.",
        "source_rows": len(batch.get("source_rows", [])),
        "consolidated_rows": len(batch.get("consolidated_rows", [])),
    }


@router.get("/health")
async def jobs_health() -> dict[str, str]:
    return {"status": "ok", "service": "jobs-api"}
