"""List-view fields used by the redesigned interface: key values, sorting, supplier search, date filters, totals."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.models import ExtractedField
from app.samples import invoice_lines, make_pdf
from tests.conftest import Ctx


def _list(ctx: Ctx, **params: Any) -> dict[str, Any]:
    r = ctx.client.get("/api/v1/documents", headers=ctx.headers("reviewer"), params=params)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def _three_invoices(ctx: Ctx) -> None:
    for number, supplier, sub, tax, total in [
        ("L-1", "Alpha Paper Co", "100.00", "21.00", "121.00"),
        ("L-2", "Beta Logistics SL", "1000.00", "210.00", "1210.00"),
        ("L-3", "Gamma Tools GmbH", "50.00", "10.50", "60.50"),
    ]:
        ctx.upload("uploader", make_pdf(invoice_lines(number=number, supplier=supplier, subtotal=sub, tax=tax,
                                                      total=total)))
    ctx.process_all()


def test_list_items_carry_key_values(ctx: Ctx) -> None:
    _three_invoices(ctx)
    items = _list(ctx)["items"]
    beta = next(i for i in items if i["supplier_name"] == "Beta Logistics SL")
    assert beta["total_amount"] == "1210.00" and beta["currency"] == "EUR" and beta["document_date"] == "2026-11-03"


def test_sort_by_amount_and_name(ctx: Ctx) -> None:
    _three_invoices(ctx)
    desc = [i["total_amount"] for i in _list(ctx, sort="amount_desc")["items"]]
    assert [Decimal(a) for a in desc] == sorted((Decimal(a) for a in desc), reverse=True)
    asc = [i["total_amount"] for i in _list(ctx, sort="amount_asc")["items"]]
    assert asc == list(reversed(desc))
    names = [i["original_filename"].lower() for i in _list(ctx, sort="name")["items"]]
    assert names == sorted(names)
    assert ctx.client.get("/api/v1/documents?sort=drop_table", headers=ctx.headers("reviewer")).status_code == 422


def test_search_matches_supplier_as_well_as_file_name(ctx: Ctx) -> None:
    _three_invoices(ctx)
    found = _list(ctx, q="gamma")["items"]
    assert [i["supplier_name"] for i in found] == ["Gamma Tools GmbH"]
    assert _list(ctx, q="100%_")["total"] == 0  # wildcards are literal


def test_date_filters(ctx: Ctx) -> None:
    _three_invoices(ctx)
    today = date.today()
    assert _list(ctx, date_from=str(today - timedelta(days=1)), date_to=str(today + timedelta(days=1)))["total"] == 3
    assert _list(ctx, date_from=str(today + timedelta(days=2)))["total"] == 0


def test_queue_items_carry_key_values(ctx: Ctx) -> None:
    _three_invoices(ctx)
    q = ctx.client.get("/api/v1/reviews/queue", headers=ctx.headers("reviewer")).json()
    assert q and all("supplier_name" in i and "total_amount" in i for i in q)


def test_stats_report_value_by_currency_and_decisions(ctx: Ctx) -> None:
    _three_invoices(ctx)
    s = ctx.client.get("/api/v1/dashboard/stats", headers=ctx.headers("reviewer")).json()
    pending = [v for v in s["value_by_currency"] if v["status"] == "needs_review" and v["currency"] == "EUR"]
    assert pending and Decimal(pending[0]["total"]) == Decimal("1391.50") and pending[0]["count"] == 3
    assert len(s["decisions_last_14_days"]) == 14
    assert all(set(d) == {"date", "approved", "rejected"} for d in s["decisions_last_14_days"])


def test_extreme_paging_and_dates_are_handled(ctx: Ctx) -> None:
    _three_invoices(ctx)
    assert _list(ctx, date_to="9999-12-31")["total"] == 3  # no overflow on the last representable day
    r = ctx.client.get("/api/v1/documents", headers=ctx.headers("reviewer"), params={"page": 10**20})
    assert r.status_code == 422


def test_malformed_stored_amount_does_not_break_other_organisations(ctx: Ctx) -> None:
    # Values are normalised before storage; this simulates a bad row from some other path (a manual fix).
    _three_invoices(ctx)
    with ctx.factory() as db:
        field = db.scalars(select(ExtractedField).where(ExtractedField.name == "total_amount")).first()
        assert field is not None
        field.value = "12,50 EUR"
        db.commit()
    other = ctx.client.get("/api/v1/dashboard/stats", headers=ctx.headers("other_admin"))
    mine = ctx.client.get("/api/v1/dashboard/stats", headers=ctx.headers("reviewer"))
    by_amount = ctx.client.get("/api/v1/documents", headers=ctx.headers("reviewer"), params={"sort": "amount_desc"})
    assert other.status_code == mine.status_code == by_amount.status_code == 200
    assert other.json()["value_by_currency"] == []
