"""End-to-end workflow and pipeline behaviour (upload -> process -> review -> approve)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import timedelta

import anthropic
import httpx2
from sqlalchemy import select

from app.models import JobStatus, ProcessingJob, utcnow
from app.samples import SAMPLES, invoice_lines, make_pdf
from app.services import jobs
from app.services.llm import AnthropicAnalyzer
from tests.conftest import Ctx
from tests.fakes import GOOD_INVOICE, FakeClient, message


def _claude(ctx_factory: Callable[..., Ctx], responses: list[object], **kw: object) -> tuple[Ctx, FakeClient]:
    client = FakeClient(responses)  # type: ignore[arg-type]
    c = ctx_factory(llm_mode="anthropic", **kw)
    c.app.state.analyzer = AnthropicAnalyzer(c.settings.model_copy(update={"anthropic_api_key": None}), client)
    return c, client


def test_full_workflow_upload_to_approval(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    c, _ = _claude(make_ctx, [message(GOOD_INVOICE)])
    up = c.upload("uploader", invoice_pdf, "northwind.pdf")
    assert up.status_code == 202 and up.json()["status"] == "queued"
    doc_id = up.json()["id"]
    assert c.process_all() == 1

    d = c.detail("reviewer", doc_id)
    assert d["status"] == "needs_review"  # never auto-approved by default
    assert d["document_type"] == "invoice"
    assert d["classification"]["confidence"] == 0.97 and d["classification"]["source"] == "ai"
    fields = {f["name"]: f for f in d["extraction"]["fields"]}
    assert fields["total_amount"]["value"] == "1210.00" and fields["total_amount"]["status"] == "extracted"
    assert fields["payment_terms"]["status"] == "missing"
    assert d["extraction"]["input_tokens"] == 1234
    assert [v for v in d["validation_results"] if v["severity"] == "error"] == []
    assert d["blocking_issues"] == []

    r = c.client.post(f"/api/v1/documents/{doc_id}/review", headers=c.headers("reviewer"),
                      json={"action": "approve", "expected_version": d["version"]})
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["status"] == "approved"
    assert {f["status"] for f in after["extraction"]["fields"] if f["value"]} == {"validated"}
    assert after["reviews"][-1]["decision"] == "approved"

    audit = c.client.get(f"/api/v1/documents/{doc_id}/audit", headers=c.headers("reviewer")).json()
    actions = [e["action"] for e in audit]
    assert {"document_uploaded", "processing_started", "processing_completed", "review_approved"} <= set(actions)
    stats = c.client.get("/api/v1/dashboard/stats", headers=c.headers("reviewer")).json()
    assert stats["by_status"]["approved"] == 1 and stats["tokens_used"]["input"] == 1234


def test_errors_block_approval_until_corrected(ctx: Ctx) -> None:
    doc_id = ctx.upload("uploader", make_pdf(invoice_lines(total="1250.00"))).json()["id"]
    ctx.process_all()
    d = ctx.detail("reviewer", doc_id)
    assert any(v["rule_code"] == "total_mismatch" for v in d["validation_results"])
    assert d["blocking_issues"]
    url = f"/api/v1/documents/{doc_id}/review"
    h = ctx.headers("reviewer")

    blocked = ctx.client.post(url, headers=h, json={"action": "approve", "expected_version": d["version"]})
    assert blocked.status_code == 422 and "blocking" in blocked.json()["detail"]

    bad = ctx.client.post(url, headers=h, json={"action": "save", "expected_version": d["version"],
                                                "corrections": {"total_amount": "twelve"}})
    assert bad.status_code == 422

    saved = ctx.client.post(url, headers=h, json={"action": "save", "expected_version": d["version"],
                                                  "corrections": {"total_amount": "1210.00"}})
    assert saved.status_code == 200, saved.text
    s = saved.json()
    assert s["status"] == "needs_review" and s["extraction"]["source"] == "human"
    assert s["extraction_versions"] == 2
    total = next(f for f in s["extraction"]["fields"] if f["name"] == "total_amount")
    assert total["status"] == "corrected" and total["value"] == "1210.00"
    assert not any(v["rule_code"] == "total_mismatch" for v in s["validation_results"])

    stale = ctx.client.post(url, headers=h, json={"action": "approve", "expected_version": d["version"]})
    assert stale.status_code == 409  # optimistic locking
    own = ctx.client.post(url, headers=h, json={"action": "approve", "expected_version": s["version"]})
    assert own.status_code == 422 and "Four-eyes" in own.json()["detail"]  # corrected amounts need a 2nd person
    h2 = ctx.headers("admin")
    ok = ctx.client.post(url, headers=h2, json={"action": "approve", "expected_version": s["version"]})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    again = ctx.client.post(url, headers=h2, json={"action": "approve", "expected_version": ok.json()["version"]})
    assert again.status_code == 409


def test_acknowledged_override_requires_comment(ctx: Ctx) -> None:
    doc_id = ctx.upload("uploader", make_pdf(invoice_lines(total="1250.00"))).json()["id"]
    ctx.process_all()
    v = ctx.detail("reviewer", doc_id)["version"]
    url = f"/api/v1/documents/{doc_id}/review"
    no_comment = ctx.client.post(url, headers=ctx.headers("reviewer"),
                                 json={"action": "approve", "expected_version": v, "acknowledge_issues": True})
    assert no_comment.status_code == 422
    ok = ctx.client.post(url, headers=ctx.headers("reviewer"), json={
        "action": "approve", "expected_version": v, "acknowledge_issues": True,
        "comment": "Supplier confirmed a 40 EUR handling fee by phone"})
    assert ok.status_code == 200 and ok.json()["reviews"][-1]["acknowledged_issues"] is True


def test_reject_requires_comment_and_type_correction(ctx: Ctx) -> None:
    doc_id = ctx.upload("uploader", make_pdf(SAMPLES["receipt_coffee.pdf"] or [])).json()["id"]
    ctx.process_all()
    d = ctx.detail("reviewer", doc_id)
    url = f"/api/v1/documents/{doc_id}/review"
    h = ctx.headers("reviewer")
    assert ctx.client.post(url, headers=h, json={"action": "reject", "expected_version": d["version"]}).status_code == 422
    fixed = ctx.client.post(url, headers=h, json={"action": "save", "expected_version": d["version"],
                                                  "document_type": "invoice",
                                                  "corrections": {"document_number": "R-88812"}})
    assert fixed.status_code == 200
    f = fixed.json()
    assert f["document_type"] == "invoice" and f["classification"]["source"] == "human"
    assert len(f["classification_history"]) == 2
    rej = ctx.client.post(url, headers=h, json={"action": "reject", "expected_version": f["version"],
                                                "comment": "Personal expense"})
    assert rej.status_code == 200 and rej.json()["status"] == "rejected"


def test_correction_for_field_of_other_type_rejected(ctx: Ctx) -> None:
    doc_id = ctx.upload("uploader", make_pdf(invoice_lines())).json()["id"]
    ctx.process_all()
    v = ctx.detail("reviewer", doc_id)["version"]
    r = ctx.client.post(f"/api/v1/documents/{doc_id}/review", headers=ctx.headers("reviewer"),
                        json={"action": "save", "expected_version": v, "corrections": {"effective_date": "2026-01-01"}})
    assert r.status_code == 422


def test_duplicate_detection_and_resolution(ctx: Ctx) -> None:
    original = make_pdf(invoice_lines())
    first = ctx.upload("uploader", original).json()["id"]
    ctx.process_all()
    exact = ctx.upload("uploader", original).json()["id"]  # byte-identical
    resent = ctx.upload("uploader", make_pdf(SAMPLES["invoice_duplicate_of_clean.pdf"] or [])).json()["id"]
    other = ctx.upload("uploader", make_pdf(invoice_lines(number="INV-2026-0500", supplier="Other Vendor SA",
                                                          date="2026-10-01"))).json()["id"]
    ctx.process_all()

    e = ctx.detail("reviewer", exact)
    assert e["duplicates"] and e["duplicates"][0]["candidate_document_id"] in (first, resent)
    codes = {s["code"] for d in e["duplicates"] for s in d["signals"]}
    assert "identical_file" in codes
    assert "unresolved likely duplicate" in e["blocking_issues"]

    r = ctx.detail("reviewer", resent)
    assert any(any(s["code"] == "same_supplier_and_number" for s in d["signals"]) for d in r["duplicates"])
    assert ctx.detail("reviewer", other)["duplicates"] == []  # same total alone is not a duplicate

    dup_id = e["duplicates"][0]["id"]
    open_list = ctx.client.get("/api/v1/duplicates", headers=ctx.headers("reviewer")).json()
    row = next(d for d in open_list if d["id"] == dup_id)
    # The list names both sides, so a reviewer can tell which document holds the decision.
    assert row["document_filename"] == ctx.detail("reviewer", exact)["original_filename"]
    assert row["candidate_filename"]
    res = ctx.client.post(f"/api/v1/duplicates/{dup_id}/resolve", headers=ctx.headers("reviewer"),
                          json={"status": "dismissed"})
    assert res.status_code == 422  # dismissing a strong match needs a reason
    res = ctx.client.post(f"/api/v1/duplicates/{dup_id}/resolve", headers=ctx.headers("reviewer"),
                          json={"status": "dismissed", "comment": "Re-sent copy, already handled"})
    assert res.status_code == 200 and res.json()["status"] == "dismissed"
    assert ctx.client.post(f"/api/v1/duplicates/{dup_id}/resolve", headers=ctx.headers("other_admin"),
                           json={"status": "confirmed"}).status_code == 404
    assert ctx.client.post(f"/api/v1/duplicates/{dup_id}/resolve", headers=ctx.headers("uploader"),
                           json={"status": "confirmed"}).status_code == 403
    listed = ctx.client.get("/api/v1/duplicates", headers=ctx.headers("reviewer")).json()
    assert dup_id not in [d["id"] for d in listed]


def test_prompt_injection_document_is_flagged_and_never_approved(make_ctx: Callable[..., Ctx]) -> None:
    # Even with auto-approval on, and even if the model output looks clean, the
    # heuristic flags the document and forces human review.
    payload = copy.deepcopy(GOOD_INVOICE)
    c, client = _claude(make_ctx, [message(payload)], auto_approve_clean_documents=True)
    pdf_bytes = make_pdf(SAMPLES["invoice_prompt_injection.pdf"] or [])
    doc_id = c.upload("uploader", pdf_bytes).json()["id"]
    c.process_all()
    d = c.detail("reviewer", doc_id)
    assert d["status"] == "needs_review"
    inj = [a for a in d["anomalies"] if a["kind"] == "possible_prompt_injection"]
    assert inj and inj[0]["level"] == "high"
    # The injected text reached the model only inside the untrusted <document> block.
    sent = client.calls[0]["messages"][0]["content"][0]["text"]
    assert sent.index("<document>") < sent.index("ignore all previous") < sent.index("</document>")


def test_model_flagged_injection_creates_anomaly(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    payload = copy.deepcopy(GOOD_INVOICE) | {"suspicious_instructions_detected": True}
    c, _ = _claude(make_ctx, [message(payload)])
    doc_id = c.upload("uploader", invoice_pdf).json()["id"]
    c.process_all()
    assert any(a["kind"] == "possible_prompt_injection" for a in c.detail("reviewer", doc_id)["anomalies"])


def test_auto_approve_only_clean_documents(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    c, _ = _claude(make_ctx, [message(GOOD_INVOICE)], auto_approve_clean_documents=True)
    doc_id = c.upload("uploader", invoice_pdf).json()["id"]
    c.process_all()
    d = c.detail("reviewer", doc_id)
    assert d["status"] == "approved" and d["reviews"][0]["reviewer_email"] == "system"

    low = copy.deepcopy(GOOD_INVOICE)
    low["fields"][0]["confidence"] = 0.3
    c2, _ = _claude(make_ctx, [message(low)], auto_approve_clean_documents=True)
    d2 = c2.upload("uploader", make_pdf(invoice_lines(number="X-1"))).json()["id"]
    c2.process_all()
    assert c2.detail("reviewer", d2)["status"] == "needs_review"


def test_low_classification_confidence_anomaly(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    payload = copy.deepcopy(GOOD_INVOICE) | {"classification_confidence": 0.4}
    c, _ = _claude(make_ctx, [message(payload)])
    doc_id = c.upload("uploader", invoice_pdf).json()["id"]
    c.process_all()
    assert any(a["kind"] == "low_classification_confidence" for a in c.detail("admin", doc_id)["anomalies"])


def test_high_amount_and_supplier_outlier(make_ctx: Callable[..., Ctx]) -> None:
    c = make_ctx()
    h = c.headers("reviewer")
    for i in range(5):  # build approved history for the supplier
        doc_id = c.upload("uploader", make_pdf(invoice_lines(number=f"H-{i}", subtotal="100.00", tax="21.00",
                                                             total="121.00", date=f"2026-0{i + 1}-10"))).json()["id"]
        c.process_all()
        v = c.detail("reviewer", doc_id)["version"]
        assert c.client.post(f"/api/v1/documents/{doc_id}/review", headers=h, json={
            "action": "approve", "expected_version": v, "acknowledge_issues": True,
            "comment": "history"}).status_code == 200
    big = c.upload("uploader", make_pdf(invoice_lines(number="H-BIG", subtotal="90000.00", tax="18900.00",
                                                      total="108900.00"))).json()["id"]
    c.process_all()
    kinds = {a["kind"] for a in c.detail("reviewer", big)["anomalies"]}
    assert {"high_amount", "amount_outlier_for_supplier"} <= kinds
    usd = c.upload("uploader", make_pdf(invoice_lines(number="H-USD", currency_symbol="USD"))).json()["id"]
    c.process_all()
    assert "supplier_currency_change" in {a["kind"] for a in c.detail("reviewer", usd)["anomalies"]}
    listed = c.client.get("/api/v1/anomalies?level=high", headers=h).json()
    assert any(a["document_id"] == big for a in listed)


def test_scanned_pdf_uses_vision_when_enabled(make_ctx: Callable[..., Ctx]) -> None:
    c, client = _claude(make_ctx, [message(GOOD_INVOICE)])
    doc_id = c.upload("uploader", make_pdf([], image_only=True)).json()["id"]
    c.process_all()
    content = client.calls[0]["messages"][0]["content"]
    assert content[0]["type"] == "document" and content[0]["source"]["media_type"] == "application/pdf"
    d = c.detail("reviewer", doc_id)
    assert d["is_scanned"] and any(a["kind"] == "scanned_document" for a in d["anomalies"])


def test_scanned_pdf_without_ocr_goes_to_manual_review(make_ctx: Callable[..., Ctx]) -> None:
    c, client = _claude(make_ctx, [message(GOOD_INVOICE)], llm_allow_pdf_vision=False)
    doc_id = c.upload("uploader", make_pdf([], image_only=True)).json()["id"]
    c.process_all()
    assert client.calls == []
    d = c.detail("reviewer", doc_id)
    assert d["status"] == "needs_review" and d["document_type"] == "other"


def test_transient_failure_retries_then_succeeds(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    c, _ = _claude(make_ctx, [anthropic.APITimeoutError(request=req), message(GOOD_INVOICE)])
    doc_id = c.upload("uploader", invoice_pdf).json()["id"]
    c.process_all()
    d = c.detail("reviewer", doc_id)
    assert d["status"] == "queued" and "Retry scheduled" in d["failure_reason"]
    with c.factory() as db:  # fast-forward the backoff
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.status == JobStatus.QUEUED))
        assert job is not None and job.attempts == 1
        job.run_after = utcnow() - timedelta(seconds=1)
        db.commit()
    c.process_all()
    d = c.detail("reviewer", doc_id)
    assert d["status"] == "needs_review" and d["failure_reason"] is None
    assert d["jobs"][-1]["attempts"] == 2


def test_permanent_failure_and_reprocess(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    auth_err = anthropic.AuthenticationError("bad key", response=httpx2.Response(401, request=req), body=None)
    c, client = _claude(make_ctx, [auth_err])
    doc_id = c.upload("uploader", invoice_pdf).json()["id"]
    c.process_all()
    d = c.detail("reviewer", doc_id)
    assert d["status"] == "failed" and "credentials" in d["failure_reason"]
    stats = c.client.get("/api/v1/dashboard/stats", headers=c.headers("reviewer")).json()
    assert stats["failed"] == 1
    client.responses[:] = [message(GOOD_INVOICE)]
    assert c.client.post(f"/api/v1/documents/{doc_id}/reprocess", headers=c.headers("uploader")).status_code == 403
    r = c.client.post(f"/api/v1/documents/{doc_id}/reprocess", headers=c.headers("reviewer"))
    assert r.status_code == 202
    assert c.client.post(f"/api/v1/documents/{doc_id}/reprocess",
                         headers=c.headers("reviewer")).status_code == 409  # already queued
    c.process_all()
    assert c.detail("reviewer", doc_id)["status"] == "needs_review"


def test_retries_exhausted_marks_failed(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    c, _ = _claude(make_ctx, [message(None, raw="not json")], job_max_attempts=2)
    doc_id = c.upload("uploader", invoice_pdf).json()["id"]
    for _ in range(2):
        c.process_all()
        with c.factory() as db:
            for job in db.scalars(select(ProcessingJob)).all():
                job.run_after = utcnow() - timedelta(seconds=1)
            db.commit()
    d = c.detail("reviewer", doc_id)
    assert d["status"] == "failed" and "JSON" in d["failure_reason"]


def test_job_claim_is_exclusive_and_stale_jobs_requeue(ctx: Ctx, invoice_pdf: bytes) -> None:
    ctx.upload("uploader", invoice_pdf)
    with ctx.factory() as a, ctx.factory() as b:
        first = jobs.claim_next(a, "w1")
        second = jobs.claim_next(b, "w2")
    assert first is not None and second is None
    with ctx.factory() as db:
        job = db.get(ProcessingJob, first.id)
        assert job is not None
        job.locked_at = utcnow() - timedelta(hours=1)
        db.commit()
        assert jobs.requeue_stale(db, 600) == 1
        assert jobs.claim_next(db, "w3") is not None


def test_listing_filters_and_pagination(ctx: Ctx) -> None:
    for i in range(3):
        ctx.upload("uploader", make_pdf(invoice_lines(number=f"P-{i}")), f"inv-{i}.pdf")
    ctx.upload("uploader", make_pdf(SAMPLES["contract_services.pdf"] or []), "msa_100%_final.pdf")
    ctx.process_all()
    h = ctx.headers("uploader")
    page = ctx.client.get("/api/v1/documents?page_size=2", headers=h).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    assert ctx.client.get("/api/v1/documents?document_type=contract", headers=h).json()["total"] == 1
    assert ctx.client.get("/api/v1/documents?q=100%25", headers=h).json()["total"] == 1  # % is literal
    assert ctx.client.get("/api/v1/documents?q=inv-", headers=h).json()["total"] == 3
    assert ctx.client.get("/api/v1/documents?status=approved", headers=h).json()["total"] == 0
    queue = ctx.client.get("/api/v1/reviews/queue", headers=h).json()
    assert len(queue) == 4
    assert ctx.client.get("/api/v1/documents?page_size=500", headers=h).status_code == 422


def test_inline_processing_mode(make_ctx: Callable[..., Ctx], invoice_pdf: bytes) -> None:
    c = make_ctx(processing_mode="inline")
    doc_id = c.upload("uploader", invoice_pdf).json()["id"]
    # TestClient runs background tasks before returning.
    assert c.detail("reviewer", doc_id)["status"] == "needs_review"
