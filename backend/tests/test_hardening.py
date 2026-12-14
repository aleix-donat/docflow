"""Regression tests for the issues found in the independent security review."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.config import Settings
from app.models import Document, DocumentStatus, Extraction, JobStatus, ProcessingJob, utcnow
from app.samples import SAMPLES, invoice_lines, make_pdf
from app.services import jobs
from app.services.llm import AnalysisResult, MockAnalyzer
from tests.conftest import Ctx
from tests.fakes import GOOD_INVOICE, message
from tests.test_workflow import _claude


def _review(ctx: Ctx, who: str, doc_id: str, **body: Any) -> Any:
    v = ctx.detail(who, doc_id)["version"]
    return ctx.client.post(f"/api/v1/documents/{doc_id}/review", headers=ctx.headers(who),
                           json={"expected_version": v, **body})


def test_late_worker_cannot_overwrite_newer_result(ctx: Ctx, invoice_pdf: bytes) -> None:
    """A run whose job was re-queued as stale and re-claimed must write nothing."""
    doc_id = ctx.upload("uploader", invoice_pdf).json()["id"]
    inner = MockAnalyzer()

    class SlowAnalyzer:
        def analyze(self, text: str, pdf_path: Path | None = None) -> AnalysisResult:
            # While this run is "stuck", the job is declared stale and another worker claims it.
            with ctx.factory() as db:
                jobs.requeue_stale(db, 600, now=utcnow() + timedelta(hours=1))
            with ctx.factory() as db:
                assert jobs.claim_next(db, "worker-b", now=utcnow() + timedelta(hours=2)) is not None
            return inner.analyze(text, pdf_path)

    with ctx.factory() as db:
        job = jobs.claim_next(db, "worker-a")
    assert job is not None
    from app.services.pipeline import process_job
    process_job(ctx.factory, job.id, ctx.settings, SlowAnalyzer(), ctx.app.state.storage)  # type: ignore[arg-type]
    with ctx.factory() as db:
        assert db.scalars(select(Extraction).where(Extraction.document_id == uuid.UUID(doc_id))).all() == []
        j = db.get(ProcessingJob, job.id)
        assert j is not None and j.status is JobStatus.RUNNING and j.locked_by == "worker-b"
    # worker B's own run then completes normally
    process_job(ctx.factory, job.id, ctx.settings, inner, ctx.app.state.storage)
    assert ctx.detail("reviewer", doc_id)["status"] == "needs_review"


def test_stale_job_out_of_attempts_fails_instead_of_looping(ctx: Ctx, invoice_pdf: bytes) -> None:
    doc_id = ctx.upload("uploader", invoice_pdf).json()["id"]
    with ctx.factory() as db:
        job = jobs.claim_next(db, "w1")
        assert job is not None
        db.get(ProcessingJob, job.id).attempts = job.max_attempts  # type: ignore[union-attr]
        db.commit()
    with ctx.factory() as db:
        assert jobs.requeue_stale(db, 600, now=utcnow() + timedelta(hours=1)) == 1
    with ctx.factory() as db:
        assert db.get(ProcessingJob, job.id).status is JobStatus.FAILED  # type: ignore[union-attr]
        assert db.get(Document, uuid.UUID(doc_id)).status is DocumentStatus.FAILED  # type: ignore[union-attr]
        assert jobs.claim_next(db, "w2") is None


def test_uploader_cannot_approve_own_document(ctx: Ctx, invoice_pdf: bytes) -> None:
    doc_id = ctx.upload("reviewer", invoice_pdf).json()["id"]  # reviewers may upload too
    ctx.process_all()
    own = _review(ctx, "reviewer", doc_id, action="approve")
    assert own.status_code == 422 and "Separation of duties" in own.json()["detail"]
    # rejecting or correcting your own upload is allowed; approval by another reviewer is too
    assert _review(ctx, "admin", doc_id, action="approve").status_code == 200


def test_self_approval_can_be_enabled(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    c = make_ctx(allow_self_approval=True)
    doc_id = c.upload("reviewer", invoice_pdf).json()["id"]
    c.process_all()
    assert _review(c, "reviewer", doc_id, action="approve").status_code == 200


def test_confirmed_duplicate_blocks_approval(ctx: Ctx) -> None:
    original = make_pdf(invoice_lines())
    ctx.upload("uploader", original)
    ctx.process_all()
    resent = ctx.upload("uploader", original).json()["id"]
    ctx.process_all()
    dup = ctx.detail("reviewer", resent)["duplicates"][0]
    r = ctx.client.post(f"/api/v1/duplicates/{dup['id']}/resolve", headers=ctx.headers("reviewer"),
                        json={"status": "confirmed"})
    assert r.status_code == 200
    d = ctx.detail("reviewer", resent)
    assert any("confirmed duplicate" in i for i in d["blocking_issues"])
    assert _review(ctx, "reviewer", resent, action="approve").status_code == 422


def test_duplicates_only_resolvable_while_in_review(ctx: Ctx) -> None:
    original = make_pdf(invoice_lines())
    ctx.upload("uploader", original)
    ctx.process_all()
    resent = ctx.upload("uploader", original).json()["id"]
    ctx.process_all()
    dup = ctx.detail("reviewer", resent)["duplicates"][0]
    assert _review(ctx, "reviewer", resent, action="reject", comment="duplicate").status_code == 200
    r = ctx.client.post(f"/api/v1/duplicates/{dup['id']}/resolve", headers=ctx.headers("reviewer"),
                        json={"status": "dismissed", "comment": "x"})
    assert r.status_code == 409


def test_high_severity_anomaly_blocks_approval(ctx: Ctx) -> None:
    doc_id = ctx.upload("uploader", make_pdf(SAMPLES["invoice_prompt_injection.pdf"] or [])).json()["id"]
    ctx.process_all()
    d = ctx.detail("reviewer", doc_id)
    assert any("possible_prompt_injection" in i for i in d["blocking_issues"])
    assert _review(ctx, "reviewer", doc_id, action="approve").status_code == 422
    ok = _review(ctx, "reviewer", doc_id, action="approve", acknowledge_issues=True,
                 comment="Checked every value against the original PDF")
    assert ok.status_code == 200, ok.text


def test_corrections_rerun_duplicate_and_anomaly_checks(ctx: Ctx) -> None:
    first = ctx.upload("uploader", make_pdf(invoice_lines(number="INV-A-1"))).json()["id"]
    ctx.process_all()
    second = ctx.upload("uploader", make_pdf(invoice_lines(number="INV-B-2", total="1210.00",
                                                           extra=["Different delivery"]))).json()["id"]
    ctx.process_all()
    before = ctx.detail("reviewer", second)
    assert not any(any(s["code"] == "same_supplier_and_number" for s in d["signals"]) for d in before["duplicates"])

    saved = _review(ctx, "reviewer", second, action="save", corrections={"document_number": "INV-A-1"})
    assert saved.status_code == 200, saved.text
    after = saved.json()
    assert any(d["candidate_document_id"] == first and any(s["code"] == "same_supplier_and_number"
                                                            for s in d["signals"]) for d in after["duplicates"])
    assert "unresolved likely duplicate" in after["blocking_issues"]

    big = _review(ctx, "reviewer", second, action="save",
                  corrections={"subtotal": "90000.00", "tax_amount": "18900.00", "total_amount": "108900.00"})
    assert big.status_code == 200, big.text
    assert any(a["kind"] == "high_amount" for a in big.json()["anomalies"])


def test_financial_text_classified_as_other_type_is_flagged(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    payload = copy.deepcopy(GOOD_INVOICE) | {"document_type": "report", "fields": []}
    c, _ = _claude(make_ctx, [message(payload)], auto_approve_clean_documents=True)
    doc_id = c.upload("uploader", invoice_pdf).json()["id"]
    c.process_all()
    d = c.detail("reviewer", doc_id)
    assert d["status"] == "needs_review"
    assert any(a["kind"] == "financial_terms_in_non_financial_document" for a in d["anomalies"])


def test_login_ip_limit_counts_only_failures(make_ctx: Callable[..., Ctx]) -> None:
    c = make_ctx(login_max_attempts=2)
    creds = {"email": c.users["reviewer"].email, "password": "Correct-Horse-42"}
    for _ in range(12):  # many successful logins from one address never lock anyone out
        assert c.client.post("/api/v1/auth/login", json=creds).status_code == 200
    for i in range(8):  # 4 x login_max_attempts failures from one address
        bad = {"email": f"nobody{i}@test.local", "password": "Wrong-Password-1"}
        assert c.client.post("/api/v1/auth/login", json=bad).status_code == 401
    assert c.client.post("/api/v1/auth/login", json=creds).status_code == 429


def test_activity_hides_login_ips_from_non_admins(ctx: Ctx) -> None:
    ctx.headers("uploader")  # produces a login event with an IP
    for who, sees_ip in (("uploader", False), ("reviewer", False), ("admin", True)):
        events = ctx.client.get("/api/v1/dashboard/activity", headers=ctx.headers(who)).json()
        logins = [e for e in events if e["action"] == "login_succeeded"]
        assert logins
        assert any("ip" in e["details"] for e in logins) is sees_ip


# ---- second review round ---------------------------------------------------------------------------


@pytest.mark.parametrize("ack", [True, False])
def test_approval_cannot_be_combined_with_corrections(ctx: Ctx, ack: bool) -> None:
    doc_id = ctx.upload("uploader", make_pdf(invoice_lines(total="1250.00"))).json()["id"]
    ctx.process_all()
    r = _review(ctx, "reviewer", doc_id, action="approve", acknowledge_issues=ack, comment="ok",
                corrections={"customer_name": "Other Customer"})
    assert r.status_code == 422 and "Save corrections first" in r.json()["detail"]
    with ctx.factory() as db:  # nothing was stored
        assert db.scalar(select(Extraction).where(Extraction.document_id == uuid.UUID(doc_id),
                                                  Extraction.source == "human")) is None


def test_duplicate_that_became_strong_counts_as_new_at_approval(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import review as review_module

    doc_id = ctx.upload("uploader", make_pdf(invoice_lines())).json()["id"]
    ctx.process_all()
    seen = {(uuid.uuid4(), False)}
    calls = iter([seen, seen | {(next(iter(seen))[0], True)}])
    monkeypatch.setattr(review_module, "_open_candidates", lambda *_: next(calls))
    r = _review(ctx, "admin", doc_id, action="approve")
    assert r.status_code == 409 and "new possible duplicate" in r.json()["detail"]


def test_confirmed_duplicate_cannot_be_acknowledged_away(ctx: Ctx) -> None:
    original = make_pdf(invoice_lines())
    ctx.upload("uploader", original)
    ctx.process_all()
    resent = ctx.upload("uploader", original).json()["id"]
    ctx.process_all()
    dup = ctx.detail("reviewer", resent)["duplicates"][0]
    ctx.client.post(f"/api/v1/duplicates/{dup['id']}/resolve", headers=ctx.headers("reviewer"),
                    json={"status": "confirmed"})
    r = _review(ctx, "reviewer", resent, action="approve", acknowledge_issues=True, comment="pay it anyway")
    assert r.status_code == 422 and "confirmed duplicate" in r.json()["detail"]
    again = ctx.client.post(f"/api/v1/duplicates/{dup['id']}/resolve", headers=ctx.headers("reviewer"),
                            json={"status": "dismissed", "comment": "changed my mind"})
    assert again.status_code == 409  # only open candidates can be resolved


def test_duplicates_rechecked_at_approval(ctx: Ctx) -> None:
    """The first copy had no candidate when it was processed; approving it must still see the second."""
    original = make_pdf(invoice_lines())
    first = ctx.upload("uploader", original).json()["id"]
    ctx.process_all()
    assert ctx.detail("reviewer", first)["duplicates"] == []
    ctx.upload("uploader", original)
    ctx.process_all()
    # Even an acknowledgement does not cover a duplicate the reviewer has not seen yet.
    r = _review(ctx, "reviewer", first, action="approve", acknowledge_issues=True, comment="looks fine")
    assert r.status_code == 409 and "new possible duplicate" in r.json()["detail"]
    d = ctx.detail("reviewer", first)  # the candidate was kept, so the reviewer now sees it
    assert d["duplicates"] and "unresolved likely duplicate" in d["blocking_issues"]
    assert _review(ctx, "reviewer", first, action="approve").status_code == 422


def test_any_dismissal_needs_a_reason(ctx: Ctx) -> None:
    original = make_pdf(invoice_lines())
    ctx.upload("uploader", original)
    ctx.process_all()
    resent = ctx.upload("uploader", original).json()["id"]
    ctx.process_all()
    dup = ctx.detail("reviewer", resent)["duplicates"][0]
    r = ctx.client.post(f"/api/v1/duplicates/{dup['id']}/resolve", headers=ctx.headers("reviewer"),
                        json={"status": "dismissed", "comment": "   "})
    assert r.status_code == 422


def test_reviewer_moving_invoice_out_of_financial_types_is_blocking(ctx: Ctx) -> None:
    doc_id = ctx.upload("uploader", make_pdf(invoice_lines())).json()["id"]
    ctx.process_all()
    saved = _review(ctx, "reviewer", doc_id, action="save", document_type="report")
    assert saved.status_code == 200, saved.text
    d = saved.json()
    assert any(a["kind"] == "financial_type_removed" and a["level"] == "high" for a in d["anomalies"])
    assert any("financial_type_removed" in i for i in d["blocking_issues"])
    assert _review(ctx, "admin", doc_id, action="approve").status_code == 422
    # the reviewer who changed the type cannot approve it alone, even acknowledging
    own = _review(ctx, "reviewer", doc_id, action="approve", acknowledge_issues=True, comment="it is a report")
    assert own.status_code == 422 and "Four-eyes" in own.json()["detail"]
    # changing it back removes the now-false warning (and never stacks a second one)
    back = _review(ctx, "reviewer", doc_id, action="save", document_type="invoice")
    assert back.status_code == 200
    assert not any(a["kind"] == "financial_type_removed" for a in back.json()["anomalies"])


def test_document_row_lock_does_not_block_duplicate_fk_checks(ctx: Ctx) -> None:
    """Regression for a deadlock: a locked document must not block inserting a candidate that points at it."""
    from sqlalchemy import text

    from app.models import DuplicateCandidate, DuplicateStatus

    with ctx.factory() as probe:
        if probe.get_bind().dialect.name != "postgresql":
            pytest.skip("row-lock semantics are PostgreSQL-specific")
    a = ctx.upload("uploader", make_pdf(invoice_lines(number="LOCK-A"))).json()["id"]
    b = ctx.upload("uploader", make_pdf(invoice_lines(number="LOCK-B"))).json()["id"]
    with ctx.factory() as holder, ctx.factory() as other:
        holder.get(Document, uuid.UUID(a), with_for_update={"key_share": True})  # same lock as _owned / reviews
        other.execute(text("SET LOCAL lock_timeout = '2s'"))
        other.add(DuplicateCandidate(document_id=uuid.UUID(b), candidate_document_id=uuid.UUID(a), score=1.0,
                                     signals=[], reason="test", status=DuplicateStatus.OPEN))
        other.flush()  # would raise LockNotAvailable with FOR UPDATE
        other.rollback()
        holder.rollback()


def test_weakly_dismissed_duplicate_reopens_when_evidence_becomes_strong(ctx: Ctx) -> None:
    from app.models import DuplicateCandidate, DuplicateStatus
    from app.services.normalize import NormalizedField
    from app.services.pipeline import store_duplicates

    first = ctx.upload("uploader", make_pdf(invoice_lines(number="REOPEN-1"))).json()["id"]
    second = ctx.upload("uploader", make_pdf(invoice_lines(number="REOPEN-2"))).json()["id"]
    ctx.process_all()
    with ctx.factory() as db:
        doc = db.get(Document, uuid.UUID(second))
        assert doc is not None
        db.query(DuplicateCandidate).filter(DuplicateCandidate.document_id == doc.id).delete()
        db.add(DuplicateCandidate(document_id=doc.id, candidate_document_id=uuid.UUID(first), score=0.4,
                                  signals=[{"code": "similar_text", "strength": "medium"}], reason="weak",
                                  status=DuplicateStatus.DISMISSED))
        db.commit()
        ext = db.scalar(select(Extraction).where(Extraction.document_id == doc.id, Extraction.is_current))
        assert ext is not None
        fields = {f.name: NormalizedField(f.name, f.value, f.raw_value, f.confidence, f.status, f.note)
                  for f in ext.fields}
        fields["document_number"] = NormalizedField("document_number", "REOPEN-1", "REOPEN-1", 1.0,
                                                    fields["document_number"].status)
        store_duplicates(db, doc, fields)
        db.commit()
        row = db.scalar(select(DuplicateCandidate).where(DuplicateCandidate.document_id == doc.id))
        assert row is not None and row.status is DuplicateStatus.OPEN
        assert any(s.get("strength") == "strong" for s in row.signals)


def test_identity_field_corrections_need_a_second_person(ctx: Ctx) -> None:
    doc_id = ctx.upload("uploader", make_pdf(invoice_lines())).json()["id"]
    ctx.process_all()
    assert _review(ctx, "reviewer", doc_id, action="save",
                   corrections={"document_number": "INV-OTHER-1"}).status_code == 200
    r = _review(ctx, "reviewer", doc_id, action="approve")
    assert r.status_code == 422 and "Four-eyes" in r.json()["detail"]
    assert _review(ctx, "admin", doc_id, action="approve").status_code == 200


def test_failure_while_saving_results_does_not_leave_job_stuck(ctx: Ctx, invoice_pdf: bytes,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import pipeline

    def boom(*_: Any, **__: Any) -> int:
        raise RuntimeError("bug in duplicate detection")

    monkeypatch.setattr(pipeline, "store_duplicates", boom)
    doc_id = ctx.upload("uploader", invoice_pdf).json()["id"]
    ctx.process_all()
    d = ctx.detail("reviewer", doc_id)
    assert d["status"] == "failed" and "saving results" in d["failure_reason"]
    with ctx.factory() as db:
        assert db.scalars(select(Extraction).where(Extraction.document_id == uuid.UUID(doc_id))).all() == []
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == uuid.UUID(doc_id)))
        assert job is not None and job.status is JobStatus.FAILED


def test_stale_threshold_must_cover_worst_case_runtime() -> None:
    with pytest.raises(ValidationError, match="JOB_STALE_AFTER_SECONDS"):
        Settings(_env_file=None, llm_timeout_seconds=300)  # type: ignore[call-arg]


def test_upload_rejected_with_503_when_parser_slots_are_busy(ctx: Ctx, invoice_pdf: bytes) -> None:
    import threading

    from app.api import documents

    busy = threading.BoundedSemaphore(1)
    busy.acquire()
    documents._inspection_slots[ctx.settings.max_concurrent_pdf_inspections] = busy
    try:
        assert ctx.upload("uploader", invoice_pdf).status_code == 503
    finally:
        busy.release()
        documents._inspection_slots.pop(ctx.settings.max_concurrent_pdf_inspections, None)


def test_parser_process_gets_no_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import pdf as pdf_module

    monkeypatch.setenv("JWT_SECRET", "s" * 40)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    fake = tmp_path / "child.py"
    fake.write_text("import json, os\n"
                    "leak = any(k in os.environ for k in ('JWT_SECRET', 'ANTHROPIC_API_KEY'))\n"
                    "print(json.dumps({'ok': True, 'page_count': 99 if leak else 1}))\n")
    monkeypatch.setattr(pdf_module, "_CHILD", fake)
    pdf_path = tmp_path / "x.pdf"
    pdf_path.write_bytes(make_pdf(invoice_lines()))
    assert pdf_module.inspect_pdf(pdf_path, 5).page_count == 1


def test_oversized_parser_output_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import pdf as pdf_module

    fake = tmp_path / "child.py"
    fake.write_text("import sys; sys.stdout.write('{\"ok\": true, \"page_count\": 1, \"x\": \"' + 'a' * 100000 + '\"}')")
    monkeypatch.setattr(pdf_module, "_CHILD", fake)
    pdf_path = tmp_path / "x.pdf"
    pdf_path.write_bytes(make_pdf(invoice_lines()))
    with pytest.raises(pdf_module.PdfValidationError):
        pdf_module.inspect_pdf(pdf_path, 5)


@pytest.mark.parametrize("secret",["change-me-to-at-least-32-random-characters", "x" * 31])
def test_production_rejects_placeholder_secrets(secret: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production", jwt_secret=secret)  # type: ignore[call-arg]


def test_production_rejects_placeholder_db_password() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production", jwt_secret="k" * 40,  # type: ignore[call-arg]
                 database_url="postgresql+psycopg://app_user:change-me-too@db/docautomation")
    ok = Settings(_env_file=None, environment="production", jwt_secret="k" * 40,  # type: ignore[call-arg]
                  database_url="postgresql+psycopg://app_user:s3cr3t-Value@db/docautomation")
    assert ok.environment == "production"
