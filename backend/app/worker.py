"""Background worker: ``python -m app.worker``.

Polls the job table, claims one job at a time and runs the pipeline. Several
workers can run concurrently; claiming is atomic. SIGINT/SIGTERM finish the
current job and then exit.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
import uuid

from app.config import get_settings
from app.db import get_sessionmaker
from app.logging_config import configure_logging, correlation_id_var
from app.services import idempotency, jobs
from app.services.llm import get_analyzer
from app.services.pipeline import process_job
from app.services.storage import LocalStorage

logger = logging.getLogger("app.worker")
_stop = False


def _handle(signum: int, _frame: object) -> None:
    global _stop
    _stop = True
    logger.info("shutdown requested", extra={"ctx": {"signal": signum}})


def run(once: bool = False) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    factory = get_sessionmaker()
    analyzer = get_analyzer(settings)
    storage = LocalStorage(settings.storage_dir)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    signal.signal(signal.SIGINT, _handle)
    signal.signal(signal.SIGTERM, _handle)
    logger.info("worker started", extra={"ctx": {"worker": worker_id, "llm_mode": settings.llm_mode}})
    processed = 0
    last_stale_check = 0.0
    last_key_purge = -3600.0  # purge on the first pass, then hourly
    while not _stop:
        try:
            with factory() as db:
                if time.monotonic() - last_stale_check > 60:
                    jobs.requeue_stale(db, settings.job_stale_after_seconds)
                    last_stale_check = time.monotonic()
                if time.monotonic() - last_key_purge > 3600:
                    idempotency.purge_expired(db)
                    db.commit()
                    last_key_purge = time.monotonic()
                job = jobs.claim_next(db, worker_id)
            if job is None:
                if once:
                    break
                time.sleep(settings.worker_poll_seconds)
                continue
            token = correlation_id_var.set(f"job-{uuid.uuid4().hex[:12]}")
            try:
                process_job(factory, job.id, settings, analyzer, storage)
                processed += 1
            finally:
                correlation_id_var.reset(token)
        except Exception:
            logger.exception("worker loop error")
            time.sleep(settings.worker_poll_seconds)
    logger.info("worker stopped", extra={"ctx": {"processed": processed}})
    return processed


if __name__ == "__main__":
    import sys

    run(once="--once" in sys.argv)
