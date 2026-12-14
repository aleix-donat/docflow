"""Sessions that can be ended, password changes, CSV export, document deletion and retention."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import jwt
import pytest
from sqlalchemy import func, select, update

from app.api import documents as documents_api
from app.models import AuditEvent, Document, DocumentStatus, DuplicateCandidate, Extraction, Source, utcnow
from app.samples import invoice_lines, make_pdf
from app.services.retention import purge_documents
from app.services.storage import LocalStorage
from tests.conftest import PASSWORD, Ctx

NEW_PASSWORD = "Another-Secret-77"
API = "/api/v1"


def _login(c: Ctx, email: str, password: str) -> Any:
    return c.client.post(f"{API}/auth/login", json={"email": email, "password": password})


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _token(c: Ctx, who: str) -> str:
    r = _login(c, c.users[who].email, PASSWORD)
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


def _audit_actions(c: Ctx) -> list[str]:
    with c.factory() as db:
        return list(db.scalars(select(AuditEvent.action).order_by(AuditEvent.created_at)).all())


# ---------------------------------------------------------------- logout and token versions
def test_logout_ends_every_session_of_the_user(ctx: Ctx) -> None:
    first, second = _token(ctx, "reviewer"), _token(ctx, "reviewer")
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(first)).status_code == 200
    assert ctx.client.post(f"{API}/auth/logout", headers=_bearer(first)).status_code == 204
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(first)).status_code == 401
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(second)).status_code == 401  # the other device too
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(_token(ctx, "reviewer"))).status_code == 200
    assert "logout" in _audit_actions(ctx)


def test_logout_does_not_affect_other_users(ctx: Ctx) -> None:
    reviewer, uploader = _token(ctx, "reviewer"), _token(ctx, "uploader")
    ctx.client.post(f"{API}/auth/logout", headers=_bearer(reviewer))
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(uploader)).status_code == 200


def test_a_token_issued_before_versions_existed_still_works_until_logout(ctx: Ctx) -> None:
    token = _token(ctx, "reviewer")
    claims = jwt.decode(token, ctx.settings.jwt_secret.get_secret_value(), algorithms=["HS256"])
    claims.pop("tv")
    legacy = jwt.encode(claims, ctx.settings.jwt_secret.get_secret_value(), algorithm="HS256")
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(legacy)).status_code == 200
    ctx.client.post(f"{API}/auth/logout", headers=_bearer(token))
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(legacy)).status_code == 401


def test_a_token_with_a_future_or_garbled_version_is_refused(ctx: Ctx) -> None:
    claims = jwt.decode(_token(ctx, "reviewer"), ctx.settings.jwt_secret.get_secret_value(), algorithms=["HS256"])
    for bad in (5, "abc"):
        forged = jwt.encode({**claims, "tv": bad}, ctx.settings.jwt_secret.get_secret_value(), algorithm="HS256")
        assert ctx.client.get(f"{API}/auth/me", headers=_bearer(forged)).status_code == 401


def test_logout_requires_authentication(ctx: Ctx) -> None:
    assert ctx.client.post(f"{API}/auth/logout").status_code == 401


# ---------------------------------------------------------------- change password
def _change(c: Ctx, token: str, current: str, new: str) -> Any:
    return c.client.post(f"{API}/auth/change-password", headers=_bearer(token),
                         json={"current_password": current, "new_password": new})


def test_change_password_ends_other_sessions_and_keeps_this_one(ctx: Ctx) -> None:
    this_device, other_device = _token(ctx, "reviewer"), _token(ctx, "reviewer")
    r = _change(ctx, this_device, PASSWORD, NEW_PASSWORD)
    assert r.status_code == 200
    fresh = r.json()["access_token"]
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(fresh)).status_code == 200
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(this_device)).status_code == 401
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(other_device)).status_code == 401
    assert _login(ctx, ctx.users["reviewer"].email, PASSWORD).status_code == 401
    assert _login(ctx, ctx.users["reviewer"].email, NEW_PASSWORD).status_code == 200
    assert "password_changed" in _audit_actions(ctx)


def test_wrong_current_password_is_a_validation_error_not_a_logout(ctx: Ctx) -> None:
    token = _token(ctx, "reviewer")
    r = _change(ctx, token, "Not-The-Password-1", NEW_PASSWORD)
    assert r.status_code == 422 and "current password" in r.json()["detail"]  # 422: a 401 would sign the user out
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(token)).status_code == 200
    assert "password_change_failed" in _audit_actions(ctx)


@pytest.mark.parametrize("weak", ["short1A", "alllowercase1234", "ALLUPPERCASE1234", "NoDigitsAtAllHere"])
def test_weak_new_passwords_are_rejected(ctx: Ctx, weak: str) -> None:
    assert _change(ctx, _token(ctx, "reviewer"), PASSWORD, weak).status_code == 422
    assert _login(ctx, ctx.users["reviewer"].email, PASSWORD).status_code == 200  # unchanged


def test_new_password_must_differ(ctx: Ctx) -> None:
    r = _change(ctx, _token(ctx, "reviewer"), PASSWORD, PASSWORD)
    assert r.status_code == 422 and "differ" in r.json()["detail"]


def test_change_password_guessing_is_rate_limited(make_ctx: Callable[..., Ctx]) -> None:
    c = make_ctx(login_max_attempts=3, login_window_seconds=60)
    token = _token(c, "reviewer")
    codes = [_change(c, token, f"Wrong-Guess-{i}-Abc", NEW_PASSWORD).status_code for i in range(5)]
    assert codes[:2] == [422, 422] and 429 in codes
    assert c.client.get(f"{API}/auth/me", headers=_bearer(token)).status_code == 200


def test_change_password_needs_a_session(ctx: Ctx) -> None:
    r = ctx.client.post(f"{API}/auth/change-password", json={"current_password": "x", "new_password": NEW_PASSWORD})
    assert r.status_code == 401


# ---------------------------------------------------------------- admin reset
def _reset(c: Ctx, who: str, target: str, password: str = NEW_PASSWORD) -> Any:
    return c.client.post(f"{API}/users/{c.users[target].id}/reset-password", headers=c.headers(who),
                         json={"new_password": password})


def test_admin_can_reset_a_colleagues_password_and_end_their_sessions(ctx: Ctx) -> None:
    old = _token(ctx, "uploader")
    assert _reset(ctx, "admin", "uploader").status_code == 200
    assert ctx.client.get(f"{API}/auth/me", headers=_bearer(old)).status_code == 401
    assert _login(ctx, ctx.users["uploader"].email, PASSWORD).status_code == 401
    assert _login(ctx, ctx.users["uploader"].email, NEW_PASSWORD).status_code == 200
    assert "password_reset" in _audit_actions(ctx)


def test_reset_password_rules(ctx: Ctx) -> None:
    assert _reset(ctx, "reviewer", "uploader").status_code == 403  # only admins
    assert _reset(ctx, "admin", "admin").status_code == 409  # own account: use change-password
    assert _reset(ctx, "admin", "uploader", "weak").status_code == 422
    assert _reset(ctx, "admin", "other_admin").status_code == 404  # another organisation's user is not revealed
    assert _login(ctx, ctx.users["uploader"].email, PASSWORD).status_code == 200  # nothing changed


# ---------------------------------------------------------------- CSV export
def _upload_processed(c: Ctx, lines: list[str], name: str = "inv.pdf") -> str:
    doc_id = str(c.upload("uploader", make_pdf(lines), name).json()["id"])
    c.process_all()
    return doc_id


def _export(c: Ctx, who: str = "reviewer", **params: str) -> Any:
    return c.client.get(f"{API}/documents/export.csv", headers=c.headers(who), params=params)


def _rows(response: Any) -> list[dict[str, str]]:
    assert response.text.startswith("﻿")
    return list(csv.DictReader(io.StringIO(response.text.lstrip("﻿"))))


def test_export_lists_the_documents_with_their_key_values(ctx: Ctx) -> None:
    doc_id = _upload_processed(ctx, invoice_lines())
    r = _export(ctx)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"].startswith('attachment; filename="docflow-documents-')
    assert r.headers["cache-control"] == "no-store"
    rows = _rows(r)
    assert len(rows) == 1 and rows[0]["id"] == doc_id and rows[0]["status"] == "needs_review"
    assert rows[0]["document_type"] == "invoice" and rows[0]["amount"] == "1210.00" and rows[0]["currency"] == "EUR"
    assert rows[0]["supplier"] == "Northwind Office Supplies Ltd"
    assert list(rows[0]) == list(documents_api._CSV_COLUMNS)


def test_export_follows_the_same_filters_as_the_list(ctx: Ctx) -> None:
    _upload_processed(ctx, invoice_lines(), "keep.pdf")
    other = _upload_processed(ctx, invoice_lines(number="INV-2", supplier="Contoso Parts GmbH", subtotal="500.00",
                                                 tax="105.00", total="605.00", date="2026-10-01", due="2026-10-31"),
                              "other.pdf")
    assert len(_rows(_export(ctx))) == 2
    assert [r["id"] for r in _rows(_export(ctx, q="contoso"))] == [other]
    assert _rows(_export(ctx, status="approved")) == []
    assert [r["file_name"] for r in _rows(_export(ctx, sort="name"))] == ["keep.pdf", "other.pdf"]


def test_export_neutralises_spreadsheet_formulas(ctx: Ctx) -> None:
    _upload_processed(ctx, invoice_lines(supplier="=HYPERLINK(\"http://evil.example\",\"x\")"), "=2+2.pdf")
    row = _rows(_export(ctx))[0]
    assert row["file_name"] == "'=2+2.pdf"
    assert row["supplier"].startswith("'=")
    for cell in ("+1", "-1", "@SUM(A1)", "\tcmd", "\rcmd"):
        assert documents_api._csv_text(cell).startswith("'")
    assert documents_api._csv_text("Normal Ltd") == "Normal Ltd" and documents_api._csv_text(None) == ""


def test_export_is_for_reviewers_and_admins_in_their_own_organisation(ctx: Ctx) -> None:
    _upload_processed(ctx, invoice_lines())
    assert _export(ctx, "uploader").status_code == 403
    assert ctx.client.get(f"{API}/documents/export.csv").status_code == 401
    assert _rows(_export(ctx, "other_admin")) == []  # nothing from another organisation
    assert len(_rows(_export(ctx, "admin"))) == 1


def test_export_refuses_more_rows_than_the_cap_and_records_what_was_exported(
        ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    _upload_processed(ctx, invoice_lines(), "a.pdf")
    _upload_processed(ctx, invoice_lines(number="INV-3", total="605.00", subtotal="500.00", tax="105.00",
                                         supplier="Fjord AS", date="2026-09-01", due="2026-09-30"), "b.pdf")
    monkeypatch.setattr(documents_api, "MAX_EXPORT_ROWS", 1)
    r = _export(ctx)
    assert r.status_code == 422 and "narrow the filters" in r.json()["detail"]
    monkeypatch.setattr(documents_api, "MAX_EXPORT_ROWS", 10)
    assert _export(ctx, q="fjord").status_code == 200
    with ctx.factory() as db:
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "documents_exported")).all()
    assert len(ev) == 1 and ev[0].details["rows"] == 1 and ev[0].details["filtered_by_text"] is True
    assert "fjord" not in str(ev[0].details).lower()  # the search text itself is not stored


# ---------------------------------------------------------------- deletion
def _delete(c: Ctx, doc_id: str, who: str = "admin", reason: str | None = "Requested by the supplier") -> Any:
    params = {"reason": reason} if reason is not None else {}
    return c.client.delete(f"{API}/documents/{doc_id}", headers=c.headers(who), params=params)


def _stored_files(c: Ctx) -> int:
    root = c.settings.storage_dir
    return sum(1 for p in root.rglob("*.pdf") if p.is_file() and ".staging" not in p.parts)


def test_admin_deletes_a_document_and_everything_that_hangs_from_it(ctx: Ctx) -> None:
    keep = _upload_processed(ctx, invoice_lines(number="KEEP-1", supplier="Keep Ltd", date="2026-01-05", due="2026-02-05"))
    gone = _upload_processed(ctx, invoice_lines(number="GONE-1", supplier="Gone Ltd", subtotal="500.00", tax="105.00",
                                                total="605.00", date="2026-02-02", due="2026-03-02"), "secret-name.pdf")
    assert _stored_files(ctx) == 2
    r = _delete(ctx, gone)
    assert r.status_code == 204
    assert ctx.client.get(f"{API}/documents/{gone}", headers=ctx.headers("reviewer")).status_code == 404
    assert ctx.client.get(f"{API}/documents/{keep}", headers=ctx.headers("reviewer")).status_code == 200
    assert _stored_files(ctx) == 1
    with ctx.factory() as db:
        assert db.scalar(select(func.count()).select_from(Extraction).where(Extraction.document_id == uuid.UUID(gone))) == 0
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "document_deleted")).one()
    assert ev.entity_id == uuid.UUID(gone) and ev.details["reason"] == "Requested by the supplier"
    assert set(ev.details) == {"reason", "status", "sha256", "size"}  # no file name, no content
    assert "secret-name" not in str(ev.details) and ev.actor_id == ctx.users["admin"].id


def test_deleting_one_side_of_a_duplicate_pair_removes_the_link_only(ctx: Ctx) -> None:
    first = _upload_processed(ctx, invoice_lines(), "one.pdf")
    second = _upload_processed(ctx, invoice_lines(), "two.pdf")
    with ctx.factory() as db:
        assert db.scalar(select(func.count()).select_from(DuplicateCandidate)) >= 1
    assert _delete(ctx, first).status_code == 204
    with ctx.factory() as db:
        assert db.scalar(select(func.count()).select_from(DuplicateCandidate)) == 0
    assert ctx.client.get(f"{API}/documents/{second}", headers=ctx.headers("reviewer")).status_code == 200


def test_delete_rules(ctx: Ctx) -> None:
    doc = _upload_processed(ctx, invoice_lines())
    assert _delete(ctx, doc, "reviewer").status_code == 403
    assert _delete(ctx, doc, "uploader").status_code == 403
    assert _delete(ctx, doc, "other_admin").status_code == 404
    assert _delete(ctx, doc, reason=None).status_code == 422
    assert _delete(ctx, doc, reason="no").status_code == 422
    assert ctx.client.delete(f"{API}/documents/{doc}").status_code == 401
    assert ctx.client.get(f"{API}/documents/{doc}", headers=ctx.headers("reviewer")).status_code == 200
    assert _delete(ctx, doc).status_code == 204
    assert _delete(ctx, doc).status_code == 404  # already gone


def test_a_document_still_being_processed_cannot_be_deleted(ctx: Ctx) -> None:
    queued = str(ctx.upload("uploader", make_pdf(invoice_lines())).json()["id"])
    r = _delete(ctx, queued)
    assert r.status_code == 409 and "being processed" in r.json()["detail"]
    assert _stored_files(ctx) == 1


def test_a_missing_stored_file_does_not_fail_the_deletion(ctx: Ctx) -> None:
    doc = _upload_processed(ctx, invoice_lines())
    for p in ctx.settings.storage_dir.rglob("*.pdf"):
        p.unlink()
    assert _delete(ctx, doc).status_code == 204


def test_cors_allows_delete(ctx: Ctx) -> None:
    r = ctx.client.options(f"{API}/documents/x", headers={
        "Origin": ctx.settings.cors_origin_list[0], "Access-Control-Request-Method": "DELETE"})
    assert r.status_code == 200 and "DELETE" in r.headers["access-control-allow-methods"]


# ---------------------------------------------------------------- retention
def _age(c: Ctx, doc_id: str, days: int, status: DocumentStatus | None = None) -> None:
    values: dict[str, Any] = {"created_at": utcnow() - timedelta(days=days)}
    if status:
        values["status"] = status
    with c.factory() as db:
        db.execute(update(Document).where(Document.id == uuid.UUID(doc_id)).values(**values))
        db.commit()


def _retention_setup(c: Ctx) -> dict[str, str]:
    def invoice(n: int) -> list[str]:
        return invoice_lines(number=f"RET-{n}", supplier=f"Supplier {n} Ltd", subtotal=f"{100 + n}.00", tax="21.00",
                             total=f"{121 + n}.00", date=f"2026-0{n}-10", due=f"2026-0{n}-25")

    ids = {name: _upload_processed(c, invoice(n), f"{name}.pdf") for n, name in
           enumerate(["old_approved", "old_failed", "old_waiting", "recent_approved"], start=1)}
    _age(c, ids["old_approved"], 400, DocumentStatus.APPROVED)
    _age(c, ids["old_failed"], 400, DocumentStatus.FAILED)
    _age(c, ids["old_waiting"], 400)  # needs_review: never eligible, however old
    _age(c, ids["recent_approved"], 5, DocumentStatus.APPROVED)
    return ids


def test_retention_dry_run_changes_nothing(ctx: Ctx) -> None:
    _retention_setup(ctx)
    with ctx.factory() as db:
        result = purge_documents(db, LocalStorage(ctx.settings.storage_dir), older_than_days=365, dry_run=True)
    assert (result.matched, result.deleted) == (2, 0)
    assert _stored_files(ctx) == 4
    with ctx.factory() as db:
        assert db.scalar(select(func.count()).select_from(Document)) == 4


def test_retention_deletes_only_old_finished_documents(ctx: Ctx) -> None:
    ids = _retention_setup(ctx)
    with ctx.factory() as db:
        result = purge_documents(db, LocalStorage(ctx.settings.storage_dir), older_than_days=365, dry_run=False)
    assert (result.matched, result.deleted, result.files_missing) == (2, 2, 0)
    with ctx.factory() as db:
        left = {str(i) for i in db.scalars(select(Document.id)).all()}
        events = db.scalars(select(AuditEvent).where(AuditEvent.action == "document_deleted")).all()
    assert left == {ids["old_waiting"], ids["recent_approved"]}
    assert _stored_files(ctx) == 2
    assert len(events) == 2 and {e.actor_type for e in events} == {Source.SYSTEM}
    assert all(e.details["reason"].startswith("retention") for e in events)
    # running it again finds nothing left to delete
    with ctx.factory() as db:
        assert purge_documents(db, LocalStorage(ctx.settings.storage_dir), older_than_days=365, dry_run=False).deleted == 0


def test_retention_validates_its_input_and_honours_the_limit(ctx: Ctx) -> None:
    _retention_setup(ctx)
    storage = LocalStorage(ctx.settings.storage_dir)
    with ctx.factory() as db:
        with pytest.raises(ValueError):
            purge_documents(db, storage, older_than_days=0)
        assert purge_documents(db, storage, older_than_days=365, dry_run=False, limit=1).deleted == 1
