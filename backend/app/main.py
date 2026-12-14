"""FastAPI application factory."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api import auth, dashboard, documents
from app.config import Settings, get_settings
from app.db import get_sessionmaker
from app.logging_config import configure_logging, correlation_id_var
from app.middleware import RequestContextMiddleware
from app.services.llm import Analyzer, get_analyzer
from app.services.storage import LocalStorage, StorageError

logger = logging.getLogger(__name__)
API_PREFIX = "/api/v1"


def create_app(
    settings: Settings | None = None,
    *,
    session_factory: Callable[[], Session] | None = None,
    analyzer: Analyzer | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    is_prod = settings.environment == "production"
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Upload business documents, extract and validate data with Claude, and review results.",
        docs_url=None if is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/openapi.json",
    )
    app.state.settings = settings
    app.state.storage = LocalStorage(settings.storage_dir)
    app.state.analyzer = analyzer or get_analyzer(settings)
    app.state.session_factory = session_factory or get_sessionmaker()

    def run_job_inline(job_id: uuid.UUID) -> None:
        """Process a job inside the API process (PROCESSING_MODE=inline, for single-process demos)."""
        from app.services import jobs
        from app.services.pipeline import process_job

        with app.state.session_factory() as db:
            job = jobs.claim_next(db, "inline")
        if job is not None:
            process_job(app.state.session_factory, job.id, settings, app.state.analyzer, app.state.storage)

    app.state.run_job_inline = run_job_inline

    app.add_middleware(RequestContextMiddleware, max_upload_bytes=settings.max_upload_bytes,
                       upload_path_prefix=f"{API_PREFIX}/documents")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,  # bearer tokens, no cookies
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"],
        expose_headers=["X-Request-ID", "Idempotent-Replayed"],
    )

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Report locations and messages, not the submitted input values.
        errors = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.exception_handler(StorageError)
    async def _storage(_: Request, exc: StorageError) -> JSONResponse:
        logger.error("storage error", extra={"ctx": {"error": type(exc).__name__}})
        return JSONResponse({"detail": "Stored file is unavailable"}, status_code=404)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error")
        return JSONResponse({"detail": "Internal server error", "request_id": correlation_id_var.get()},
                            status_code=500)

    app.include_router(dashboard.health_router)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(documents.router, prefix=API_PREFIX)
    app.include_router(documents.dup_router, prefix=API_PREFIX)
    app.include_router(dashboard.router, prefix=API_PREFIX)
    return app
