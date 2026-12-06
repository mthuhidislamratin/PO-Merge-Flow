from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes.batches import router as batches_router
from app.api.routes.jobs import router as jobs_router
from app.api.routes.processing import router as processing_router
from app.api.routes.upload import router as upload_router
from app.services.registry_store import RegistryWriteConflict

app = FastAPI(
    title="PDF Product Merger and Quantity Calculator",
    description="Upload multiple purchase order PDFs, review extracted rows, merge by Article code, and export the consolidated result.",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"detail": exc.errors(), "message": "Request validation failed."},
    )


@app.exception_handler(RegistryWriteConflict)
async def registry_write_conflict_handler(request: Request, exc: RegistryWriteConflict):
    return JSONResponse(
        status_code=409,
        content={"detail": str(exc), "message": "The supplier registry changed. Refresh and retry."},
    )


@app.exception_handler(Exception)
async def unexpected_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"detail": str(exc), "message": "An unexpected server error occurred."},
    )


app.include_router(upload_router, prefix="/api")
app.include_router(processing_router, prefix="/api")
app.include_router(jobs_router)
app.include_router(batches_router)


@app.get("/health")
def health_check() -> dict:
    return {"status": "ok", "service": "pdf-merger-api"}
