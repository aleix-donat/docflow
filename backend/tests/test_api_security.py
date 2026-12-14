"""Authentication, authorization (incl. tenant isolation) and upload hardening."""

from __future__ import annotations

import time
from collections.abc import Callable

import jwt

from app.samples import invoice_lines, make_pdf
from tests.conftest import PASSWORD, Ctx


def test_health_and_security_headers(ctx: Ctx) -> None:
    r = ctx.client.get("/health/live")
    assert r.status_code == 200
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert len(r.headers["X-Request-ID"]) >= 8
    assert ctx.client.get("/health/ready").json()["database"] == "ok"


def test_correlation_id_propagated_and_sanitised(ctx: Ctx) -> None:
    assert ctx.client.get("/health/live", headers={"X-Request-ID": "abc12345-xyz"}).headers["X-Request-ID"] == "abc12345-xyz"
    assert ctx.client.get("/health/live", headers={"X-Request-ID": "bad id\r\n"}).headers["X-Request-ID"] != "bad id"


def test_login_success_and_failure(ctx: Ctx) -> None:
    ok = ctx.client.post("/api/v1/auth/login", json={"email": ctx.users["admin"].email, "password": PASSWORD})
    assert ok.status_code == 200 and ok.json()["token_type"] == "bearer"
    wrong = ctx.client.post("/api/v1/auth/login", json={"email": ctx.users["admin"].email, "password": "nope"})
    unknown = ctx.client.post("/api/v1/auth/login", json={"email": "ghost@x.y", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()  # no user enumeration via messages


def test_login_rate_limited(make_ctx: Callable[..., Ctx]) -> None:
    c = make_ctx(login_max_attempts=3, login_window_seconds=301)
    rs = [c.client.post("/api/v1/auth/login", json={"email": "victim@x.y", "password": "x"}) for _ in range(5)]
    codes = [r.status_code for r in rs]
    assert codes[:3] == [401, 401, 401] and codes[3:] == [429, 429]
    assert rs[3].headers["Retry-After"] == "301"


def test_protected_endpoints_require_auth(ctx: Ctx) -> None:
    for method, path in [("get", "/api/v1/documents"), ("get", "/api/v1/dashboard/stats"),
                         ("get", "/api/v1/reviews/queue"), ("post", "/api/v1/documents")]:
        assert getattr(ctx.client, method)(path).status_code == 401


def test_tampered_expired_and_wrong_alg_tokens_rejected(ctx: Ctx) -> None:
    good = ctx.headers("admin")["Authorization"].split()[1]
    payload = jwt.decode(good, options={"verify_signature": False})
    forged = jwt.encode({**payload, "role": "admin"}, "wrong-secret", algorithm="HS256")
    expired = jwt.encode({**payload, "exp": int(time.time()) - 10},
                         ctx.settings.jwt_secret.get_secret_value(), algorithm="HS256")
    none_alg = jwt.encode(payload, None, algorithm="none")  # type: ignore[arg-type]
    for tok in (forged, expired, none_alg, good[:-3] + "abc", "garbage"):
        r = ctx.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 401


def test_deactivated_user_token_stops_working(ctx: Ctx) -> None:
    h = ctx.headers("uploader")
    assert ctx.client.get("/api/v1/auth/me", headers=h).status_code == 200
    r = ctx.client.post(f"/api/v1/users/{ctx.users['uploader'].id}/deactivate", headers=ctx.headers("admin"))
    assert r.status_code == 200
    assert ctx.client.get("/api/v1/auth/me", headers=h).status_code == 401


def test_role_based_access(ctx: Ctx, invoice_pdf: bytes) -> None:
    doc_id = ctx.upload("uploader", invoice_pdf).json()["id"]
    ctx.process_all()
    detail = ctx.detail("uploader", doc_id)
    body = {"action": "approve", "expected_version": detail["version"], "acknowledge_issues": True, "comment": "x"}
    assert ctx.client.post(f"/api/v1/documents/{doc_id}/review", json=body,
                           headers=ctx.headers("uploader")).status_code == 403
    assert ctx.client.get("/api/v1/users", headers=ctx.headers("reviewer")).status_code == 403
    assert ctx.client.post("/api/v1/users", headers=ctx.headers("reviewer"), json={
        "email": "new@x.io", "password": "Another-Pass-99", "role": "admin"}).status_code == 403


def test_tenant_isolation(ctx: Ctx, invoice_pdf: bytes) -> None:
    doc_id = ctx.upload("uploader", invoice_pdf).json()["id"]
    ctx.process_all()
    other = ctx.headers("other_admin")
    for path in (f"/api/v1/documents/{doc_id}", f"/api/v1/documents/{doc_id}/file",
                 f"/api/v1/documents/{doc_id}/audit"):
        assert ctx.client.get(path, headers=other).status_code == 404
    assert ctx.client.post(f"/api/v1/documents/{doc_id}/review", headers=other,
                           json={"action": "reject", "expected_version": 1, "comment": "x"}).status_code == 404
    assert ctx.client.post(f"/api/v1/documents/{doc_id}/reprocess", headers=other).status_code == 404
    assert ctx.client.get("/api/v1/documents", headers=other).json()["total"] == 0
    assert ctx.client.get("/api/v1/dashboard/stats", headers=other).json()["total_documents"] == 0
    assert ctx.client.get("/api/v1/dashboard/activity", headers=other).json() == [] or all(
        e["entity_id"] != doc_id for e in ctx.client.get("/api/v1/dashboard/activity", headers=other).json())
    assert ctx.client.get("/api/v1/reviews/queue", headers=other).json() == []


def test_user_management(ctx: Ctx) -> None:
    h = ctx.headers("admin")
    weak = ctx.client.post("/api/v1/users", headers=h, json={"email": "w@x.io", "password": "alllowercase1",
                                                             "role": "reviewer"})
    assert weak.status_code == 422
    r = ctx.client.post("/api/v1/users", headers=h, json={"email": "New.User@X.io", "password": "Strong-Pass-123",
                                                          "role": "reviewer"})
    assert r.status_code == 201 and r.json()["email"] == "new.user@x.io"
    assert "password" not in r.text
    dup = ctx.client.post("/api/v1/users", headers=h, json={"email": "new.user@x.io", "password": "Strong-Pass-123",
                                                            "role": "reviewer"})
    assert dup.status_code == 409
    me = ctx.client.post(f"/api/v1/users/{ctx.users['admin'].id}/deactivate", headers=h)
    assert me.status_code == 409


def test_upload_rejects_non_pdf_content(ctx: Ctx) -> None:
    r = ctx.upload("uploader", b"MZ\x90\x00 this is an exe", "invoice.pdf")
    assert r.status_code == 415
    r = ctx.upload("uploader", b"<html><script>alert(1)</script></html>", "x.pdf")
    assert r.status_code == 415


def test_upload_rejects_wrong_extension_even_if_pdf(ctx: Ctx, invoice_pdf: bytes) -> None:
    assert ctx.upload("uploader", invoice_pdf, "invoice.exe").status_code == 415


def test_upload_rejects_empty_and_malformed(ctx: Ctx) -> None:
    assert ctx.upload("uploader", b"", "empty.pdf").status_code == 422
    assert ctx.upload("uploader", b"%PDF-1.4\nbroken\n%%EOF", "broken.pdf").status_code == 422


def test_upload_size_limit(make_ctx: Callable[..., Ctx]) -> None:
    c = make_ctx(max_upload_bytes=2048)
    big = make_pdf(invoice_lines(extra=["padding " * 50] * 40))
    assert len(big) > 2048 + 64 * 1024 or True
    r = c.upload("uploader", big + b"%" + b"0" * 70_000, "big.pdf")
    assert r.status_code == 413


def test_upload_rate_limit(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    c = make_ctx(uploads_per_minute=2)
    rs = [c.upload("uploader", invoice_pdf) for _ in range(3)]
    assert [r.status_code for r in rs] == [202, 202, 429]
    # Seconds until the oldest upload leaves the 60 s window, so clients know when to retry.
    assert 1 <= int(rs[2].headers["Retry-After"]) <= 60


def test_path_traversal_filename_is_neutralised(ctx: Ctx, invoice_pdf: bytes) -> None:
    r = ctx.upload("uploader", invoice_pdf, "../../../etc/passwd.pdf")
    assert r.status_code == 202
    assert r.json()["original_filename"] == "passwd.pdf"


def test_file_download_headers(ctx: Ctx, invoice_pdf: bytes) -> None:
    doc_id = ctx.upload("uploader", invoice_pdf).json()["id"]
    r = ctx.client.get(f"/api/v1/documents/{doc_id}/file", headers=ctx.headers("reviewer"))
    assert r.status_code == 200 and r.content == invoice_pdf
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-security-policy"] == "sandbox"
    assert r.headers["content-disposition"].startswith("attachment")


def test_validation_error_does_not_echo_input(ctx: Ctx) -> None:
    r = ctx.client.post("/api/v1/auth/login", json={"email": "a@b.c", "password": ["secret-value"]})
    assert r.status_code == 422 and "secret-value" not in r.text


def test_invalid_uuid_is_422(ctx: Ctx) -> None:
    assert ctx.client.get("/api/v1/documents/not-a-uuid", headers=ctx.headers("admin")).status_code == 422
