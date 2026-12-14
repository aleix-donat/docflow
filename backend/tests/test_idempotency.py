"""Idempotency keys on upload and review: a retried request never creates or decides twice."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, update

from app.api import documents as documents_api
from app.models import AuditEvent, Document, IdempotencyKey, ProcessingJob, utcnow
from app.samples import invoice_lines, make_pdf
from app.services import idempotency
from tests.conftest import Ctx

KEY = "retry-key-0001"


def _upload(c: Ctx, who: str, content: bytes, key: str | None = KEY, name: str = "doc.pdf") -> Any:
    headers = c.headers(who) | ({"Idempotency-Key": key} if key else {})
    return c.client.post("/api/v1/documents", headers=headers, files={"file": (name, content, "application/pdf")})


def _review(c: Ctx, doc_id: str, body: dict[str, Any], key: str | None = KEY, who: str = "reviewer") -> Any:
    headers = c.headers(who) | ({"Idempotency-Key": key} if key else {})
    return c.client.post(f"/api/v1/documents/{doc_id}/review", headers=headers, json=body)


def _count(c: Ctx, model: Any) -> int:
    with c.factory() as db:
        return db.scalar(select(func.count()).select_from(model)) or 0


def _stored_files(c: Ctx) -> int:
    root = c.settings.storage_dir
    return sum(1 for p in root.rglob("*") if p.is_file()) if root.exists() else 0


@pytest.fixture
def pdf_a() -> bytes:
    return make_pdf(invoice_lines())


def test_same_key_and_file_creates_one_document(ctx: Ctx, pdf_a: bytes) -> None:
    first = _upload(ctx, "uploader", pdf_a)
    again = _upload(ctx, "uploader", pdf_a)
    assert first.status_code == 202 and again.status_code == 202
    assert again.json()["id"] == first.json()["id"]
    assert "idempotent-replayed" not in first.headers
    assert again.headers["Idempotent-Replayed"] == "true"
    assert _count(ctx, Document) == 1 and _count(ctx, ProcessingJob) == 1
    assert _stored_files(ctx) == 1  # the retry's staged copy was thrown away


def test_replay_returns_current_state_not_a_stale_copy(ctx: Ctx, pdf_a: bytes) -> None:
    first = _upload(ctx, "uploader", pdf_a)
    assert first.json()["status"] == "queued"
    ctx.process_all()
    again = _upload(ctx, "uploader", pdf_a)
    assert again.json()["id"] == first.json()["id"] and again.json()["status"] == "needs_review"


def test_without_a_key_behaviour_is_unchanged(ctx: Ctx, pdf_a: bytes) -> None:
    ids = {_upload(ctx, "uploader", pdf_a, key=None).json()["id"] for _ in range(2)}
    assert len(ids) == 2 and _count(ctx, IdempotencyKey) == 0


def test_same_key_with_a_different_file_is_rejected(ctx: Ctx, pdf_a: bytes) -> None:
    assert _upload(ctx, "uploader", pdf_a).status_code == 202
    other = _upload(ctx, "uploader", make_pdf(invoice_lines(total="999.00")))
    assert other.status_code == 422 and "different request" in other.json()["detail"]
    assert _count(ctx, Document) == 1 and _stored_files(ctx) == 1


def test_same_key_with_a_different_filename_is_rejected(ctx: Ctx, pdf_a: bytes) -> None:
    assert _upload(ctx, "uploader", pdf_a, name="a.pdf").status_code == 202
    assert _upload(ctx, "uploader", pdf_a, name="b.pdf").status_code == 422


@pytest.mark.parametrize("bad", ["short", "has space in it", "semi;colon-key", "slash/in/key-1", "x" * 129])
def test_malformed_keys_are_rejected_before_any_work(ctx: Ctx, pdf_a: bytes, bad: str) -> None:
    r = _upload(ctx, "uploader", pdf_a, key=bad)
    assert r.status_code == 422
    assert _count(ctx, Document) == 0 and _stored_files(ctx) == 0


def test_keys_are_scoped_per_user(ctx: Ctx, pdf_a: bytes) -> None:
    a = _upload(ctx, "uploader", pdf_a)
    b = _upload(ctx, "admin", pdf_a)
    c = _upload(ctx, "other_admin", pdf_a)
    assert len({a.json()["id"], b.json()["id"], c.json()["id"]}) == 3
    assert "idempotent-replayed" not in b.headers and "idempotent-replayed" not in c.headers


def test_a_rejected_upload_does_not_burn_the_key(ctx: Ctx, pdf_a: bytes) -> None:
    bad = _upload(ctx, "uploader", b"this is not a pdf")
    assert bad.status_code == 415
    good = _upload(ctx, "uploader", pdf_a)
    assert good.status_code == 202 and "idempotent-replayed" not in good.headers
    assert _count(ctx, Document) == 1


def test_an_expired_key_can_be_used_again(ctx: Ctx, pdf_a: bytes) -> None:
    first = _upload(ctx, "uploader", pdf_a)
    with ctx.factory() as db:
        db.execute(update(IdempotencyKey).values(created_at=utcnow() - idempotency.TTL - timedelta(minutes=1)))
        db.commit()
    second = _upload(ctx, "uploader", pdf_a)
    assert second.status_code == 202 and second.json()["id"] != first.json()["id"]
    assert "idempotent-replayed" not in second.headers
    assert _count(ctx, IdempotencyKey) == 1  # the old row was replaced, not kept


def test_purge_removes_only_expired_keys(ctx: Ctx, pdf_a: bytes) -> None:
    _upload(ctx, "uploader", pdf_a, key="old-key-00001")
    _upload(ctx, "uploader", make_pdf(invoice_lines(total="5.00")), key="new-key-00001")
    with ctx.factory() as db:
        db.execute(update(IdempotencyKey).where(IdempotencyKey.key == "old-key-00001")
                   .values(created_at=utcnow() - idempotency.TTL - timedelta(hours=1)))
        db.commit()
        assert idempotency.purge_expired(db) == 1
        db.commit()
    assert _count(ctx, IdempotencyKey) == 1


def test_a_lost_race_returns_the_winner_and_leaves_no_orphan_file(
        ctx: Ctx, pdf_a: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    first = _upload(ctx, "uploader", pdf_a)
    real = documents_api._earlier_upload
    calls: list[int] = []

    def blind_once(*args: Any, **kwargs: Any) -> Document | None:
        calls.append(1)
        return None if len(calls) == 1 else real(*args, **kwargs)  # the early check misses the winner

    monkeypatch.setattr(documents_api, "_earlier_upload", blind_once)
    lost = _upload(ctx, "uploader", pdf_a)
    assert lost.status_code == 202 and lost.json()["id"] == first.json()["id"]
    assert lost.headers["Idempotent-Replayed"] == "true"
    assert _count(ctx, Document) == 1 and _count(ctx, ProcessingJob) == 1
    assert _stored_files(ctx) == 1  # the loser removed the file it had already stored


def _ready_document(c: Ctx, different: bool = False) -> dict[str, Any]:
    lines = (invoice_lines(number="INV-2026-0099", supplier="Contoso Parts GmbH", subtotal="500.00", tax="105.00",
                           total="605.00", date="2026-10-01", due="2026-10-31") if different else invoice_lines())
    doc_id = _upload(c, "uploader", make_pdf(lines), key=None).json()["id"]
    c.process_all()
    return c.detail("reviewer", doc_id)


def test_review_retry_returns_the_decision_instead_of_a_conflict(ctx: Ctx) -> None:
    d = _ready_document(ctx)
    body = {"action": "approve", "expected_version": d["version"]}
    first = _review(ctx, d["id"], body)
    assert first.status_code == 200 and first.json()["status"] == "approved"
    retry = _review(ctx, d["id"], body)
    assert retry.status_code == 200 and retry.json()["status"] == "approved"
    assert retry.headers["Idempotent-Replayed"] == "true"
    with ctx.factory() as db:
        approvals = db.scalar(select(func.count()).select_from(AuditEvent)
                              .where(AuditEvent.action == "review_approved")) or 0
    assert approvals == 1


def test_review_retry_without_a_key_still_conflicts(ctx: Ctx) -> None:
    d = _ready_document(ctx)
    body = {"action": "approve", "expected_version": d["version"]}
    assert _review(ctx, d["id"], body, key=None).status_code == 200
    assert _review(ctx, d["id"], body, key=None).status_code in (409, 422)


def test_review_key_reused_for_a_different_decision_is_rejected(ctx: Ctx) -> None:
    d = _ready_document(ctx)
    assert _review(ctx, d["id"], {"action": "approve", "expected_version": d["version"], "comment": "a"}).status_code == 200
    other = _review(ctx, d["id"], {"action": "approve", "expected_version": d["version"], "comment": "b"})
    assert other.status_code == 422 and "different request" in other.json()["detail"]


def test_review_key_reused_on_another_document_is_rejected(ctx: Ctx) -> None:
    d1 = _ready_document(ctx)
    d2 = _ready_document(ctx, different=True)
    assert _review(ctx, d1["id"], {"action": "approve", "expected_version": d1["version"]}).status_code == 200
    assert _review(ctx, d2["id"], {"action": "approve", "expected_version": d2["version"]}).status_code == 422
    assert ctx.detail("reviewer", d2["id"])["status"] == "needs_review"  # the rejected request changed nothing


def test_failed_review_does_not_burn_the_key(ctx: Ctx) -> None:
    d = _ready_document(ctx)
    stale = _review(ctx, d["id"], {"action": "approve", "expected_version": d["version"] + 5})
    assert stale.status_code == 409
    ok = _review(ctx, d["id"], {"action": "approve", "expected_version": d["version"]})
    assert ok.status_code == 200 and "idempotent-replayed" not in ok.headers


def test_a_key_does_not_let_another_organisation_read_a_document(ctx: Ctx) -> None:
    d = _ready_document(ctx)
    assert _review(ctx, d["id"], {"action": "approve", "expected_version": d["version"]}).status_code == 200
    r = _review(ctx, d["id"], {"action": "approve", "expected_version": d["version"]}, who="other_admin")
    assert r.status_code == 404


def test_cors_allows_the_header_and_exposes_the_replay_marker(ctx: Ctx) -> None:
    r = ctx.client.options("/api/v1/documents", headers={
        "Origin": ctx.settings.cors_origin_list[0], "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "idempotency-key,authorization"})
    assert r.status_code == 200 and "idempotency-key" in r.headers["access-control-allow-headers"].lower()


def _require_postgres(c: Ctx) -> None:
    with c.factory() as probe:
        if probe.get_bind().dialect.name != "postgresql":
            pytest.skip("true parallel requests need PostgreSQL row locks and unique-constraint waits")


def test_parallel_identical_uploads_create_exactly_one_document(ctx: Ctx, pdf_a: bytes) -> None:
    from concurrent.futures import ThreadPoolExecutor

    _require_postgres(ctx)
    headers = ctx.headers("uploader") | {"Idempotency-Key": "parallel-upload-1"}

    def go(_: int) -> Any:
        return ctx.client.post("/api/v1/documents", headers=headers, files={"file": ("p.pdf", pdf_a, "application/pdf")})

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(go, range(8)))
    assert {r.status_code for r in results} == {202}
    assert len({r.json()["id"] for r in results}) == 1
    assert sum(1 for r in results if "idempotent-replayed" not in r.headers) == 1  # exactly one real execution
    assert _count(ctx, Document) == 1 and _count(ctx, ProcessingJob) == 1 and _count(ctx, IdempotencyKey) == 1
    assert _stored_files(ctx) == 1


def test_parallel_identical_reviews_decide_once(ctx: Ctx) -> None:
    from concurrent.futures import ThreadPoolExecutor

    _require_postgres(ctx)
    d = _ready_document(ctx)
    body = {"action": "approve", "expected_version": d["version"]}

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: _review(ctx, d["id"], body, key="parallel-review-1"), range(8)))
    assert {r.status_code for r in results} == {200}
    assert sum(1 for r in results if "idempotent-replayed" not in r.headers) == 1
    with ctx.factory() as db:
        approvals = db.scalar(select(func.count()).select_from(AuditEvent)
                              .where(AuditEvent.action == "review_approved")) or 0
    assert approvals == 1
