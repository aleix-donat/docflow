"""HTTP middleware: correlation IDs, security headers, request-size guard, access log."""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.logging_config import correlation_id_var

logger = logging.getLogger("app.access")
_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, *, max_upload_bytes: int, upload_path_prefix: str) -> None:
        super().__init__(app)
        # Multipart overhead allowance on top of the file limit.
        self.max_body = max_upload_bytes + 64 * 1024
        self.upload_prefix = upload_path_prefix

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get("x-request-id", "")
        cid = incoming if _ID_RE.match(incoming) else uuid.uuid4().hex
        token = correlation_id_var.set(cid)
        start = time.perf_counter()
        try:
            if request.method in ("POST", "PUT", "PATCH"):
                cl = request.headers.get("content-length")
                limit = self.max_body if request.url.path.startswith(self.upload_prefix) else 1024 * 1024
                if cl is None and request.headers.get("transfer-encoding"):
                    return self._finish(JSONResponse({"detail": "Content-Length required"}, status_code=411), cid)
                if cl is not None and (not cl.isdigit() or int(cl) > limit):
                    return self._finish(JSONResponse({"detail": "Request body too large"}, status_code=413), cid)
            response = await call_next(request)
            return self._finish(response, cid, request.url.path)
        finally:
            logger.info("request", extra={"ctx": {
                "method": request.method, "path": request.url.path,
                "ms": round((time.perf_counter() - start) * 1000, 1),
                "user_id": getattr(request.state, "user_id", None)}})
            correlation_id_var.reset(token)

    @staticmethod
    def _finish(response: Response, cid: str, path: str = "") -> Response:
        h = response.headers
        h["X-Request-ID"] = cid
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("Cache-Control", "no-store")
        if not path.startswith("/docs"):  # Swagger UI (dev only) loads its own assets
            h.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response
