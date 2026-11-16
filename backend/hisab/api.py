"""HTTP API. Run: uvicorn hisab.api:app --reload"""
import logging
import time
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Iterator
from uuid import uuid4

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import adjust, capture, checks, db, ledger, llm, log, reports
from .coa import create_organization
from .ledger import LedgerError
from .log import event

log.setup()
QUIET_PATHS = {"/api/health", "/api/events"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    with db.connect() as c:
        db.migrate(c)
    event("app.started", llm=llm.enabled(), llm_model=llm.MODEL if llm.enabled() else None)
    yield
    event("app.stopped")


app = FastAPI(title="Hisab AI", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def log_requests(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid4().hex[:12]
    token = log.request_id.set(rid)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        event("http.error", logging.ERROR, method=request.method, path=request.url.path, exc_info=True)
        response = JSONResponse({"detail": "internal error", "request_id": rid}, status_code=500)
    ms = round((time.perf_counter() - started) * 1000, 1)
    status = response.status_code
    level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
    if request.url.path in QUIET_PATHS and status < 400:
        level = logging.DEBUG
    event("http.request", level, method=request.method, path=request.url.path, status=status, ms=ms,
          org_id=request.scope.get("path_params", {}).get("org"))
    response.headers["x-request-id"] = rid
    log.request_id.reset(token)
    return response


@app.exception_handler(LedgerError)
def _ledger_error(request: Request, e: LedgerError):
    event("request.rejected", logging.WARNING, method=request.method, path=request.url.path, reason=str(e))
    return JSONResponse({"detail": str(e)}, status_code=400)


def conn() -> Iterator[psycopg.Connection]:
    with db.connect() as c:
        yield c


def org_id(org: str, c: psycopg.Connection = Depends(conn)) -> str:
    if not c.execute("SELECT 1 FROM organizations WHERE id::text = %s", (org,)).fetchone():
        raise HTTPException(404, "organization not found")
    return org


class OrgIn(BaseModel):
    name: str


class CaptureIn(BaseModel):
    text: str
    source: str = "text"
    entry_date: date | None = None


class AnswerIn(BaseModel):
    field: str
    value: str


class BatchIn(BaseModel):
    ids: list[str]


class ReverseIn(BaseModel):
    on: date | None = None


class OpeningItem(BaseModel):
    role: str
    amount: str
    party: str | None = None


class OpeningIn(BaseModel):
    on: date
    items: list[OpeningItem]


class StockIn(BaseModel):
    on: date | None = None
    value: str


class DepreciationIn(BaseModel):
    on: date | None = None
    amount: str


class ClientEvent(BaseModel):
    name: str = Field(max_length=64, pattern=r"^[a-z][a-z0-9_.]*$")
    at: datetime | None = None
    page: str | None = Field(None, max_length=200)
    session: str | None = Field(None, max_length=64)
    fields: dict = Field(default_factory=dict)


RESERVED = {"ts", "level", "event", "logger", "request_id", "source", "client_ts", "page", "session", "exc"}


def _client_fields(fields: dict) -> dict:
    out = {}
    for k, v in list(fields.items())[:20]:
        k = str(k)[:40]
        if k in RESERVED:
            k = "f_" + k
        if not isinstance(v, (bool, int, float, type(None))):
            v = str(v)[:300]
        out[k] = v
    return out


@app.get("/api/health")
def health():
    return {"ok": True, "llm": llm.enabled()}


@app.post("/api/events", status_code=204)
def client_events(events: list[ClientEvent]):
    """Events from the web app (page views, mic, clicks, client errors), written to the same log."""
    if len(events) > 100:
        raise HTTPException(413, "at most 100 events per batch")
    for e in events:
        level = logging.WARNING if e.name.endswith("error") else logging.INFO
        event(f"client.{e.name}", level, source="web", client_ts=e.at, page=e.page, session=e.session,
              **_client_fields(e.fields))


@app.get("/api/orgs")
def list_orgs(c=Depends(conn)):
    return c.execute("SELECT id, name, created_at FROM organizations ORDER BY created_at").fetchall()


@app.post("/api/orgs")
def new_org(body: OrgIn, c=Depends(conn)):
    return create_organization(c, body.name)["organization"]


@app.post("/api/demo")
def demo(c=Depends(conn)):
    """Create the Green Grocery pilot org with a week of sample transactions (idempotent)."""
    row = c.execute("SELECT * FROM organizations WHERE name = 'Green Grocery' LIMIT 1").fetchone()
    if row:
        return row
    from datetime import timedelta
    today = date.today()
    # Books start six days ago (the fiscal year containing that day; later years open automatically).
    org = create_organization(c, "Green Grocery", "Rafiq (Owner)", "Nusrat (Accountant)",
                              today=today - timedelta(days=6))["organization"]
    adjust.opening_balances(c, org["id"], today - timedelta(days=6), [
        {"role": "bank", "amount": 450000}, {"role": "cash", "amount": 20000}, {"role": "inventory", "amount": 85000},
        {"role": "fixed_assets", "amount": 60000}, {"role": "ar", "amount": 4500, "party": "সুমন"},
        {"role": "ap", "amount": 30000, "party": "করিম ট্রেডার্স"},
    ])
    samples = [
        (6, "করিম ট্রেডার্স থেকে ৬০ হাজার টাকার চাল ডাল বাকিতে কিনলাম"),
        (5, "আজ ১৮ হাজার টাকার সবজি বিক্রি ক্যাশে"),
        (5, "দোকান ভাড়া ২৫ হাজার টাকা ব্যাংক থেকে দিলাম"),
        (4, "২২ হাজার ৫০০ টাকা বিক্রি, বিকাশে পেয়েছি"),
        (4, "সুমনের কাছে ৬ হাজার টাকার মাল বাকিতে বিক্রি"),
        (3, "বিদ্যুৎ বিল ৩২০০ টাকা বিকাশে দিলাম"),
        (3, "৩১ হাজার টাকা বিক্রি ক্যাশে"),
        (2, "করিম ট্রেডার্সকে আগের বাকি ৩০ হাজার টাকা ব্যাংক থেকে দিলাম"),
        (2, "ভ্যান ভাড়া ৬০০ টাকা ক্যাশে"),
        (1, "২৭ হাজার টাকা বিক্রি নগদে"),
        (1, "সুমন আগের বাকি ৩ হাজার টাকা বিকাশে দিয়েছে"),
        (0, "কর্মচারীদের বেতন ১৮ হাজার টাকা ক্যাশে দিলাম"),
        (0, "আজ সকালে ১৪ হাজার ৮০০ টাকার সবজি বিক্রি, ক্যাশে"),
    ]
    for days, text in samples:
        d = capture.capture(c, org["id"], text, today=today - timedelta(days=days), use_llm=False)
        if d["status"] == "ready_for_review":
            capture.approve(c, org["id"], d["id"])
    for text in ["আজ রহিমকে ১৫ হাজার টাকা দিলাম, আগের মাল কেনার বাকি টাকা।", "আজকে ১২ হাজার টাকার ফল বিক্রি বিকাশে"]:
        capture.capture(c, org["id"], text, use_llm=False)
    # Counted stock at today's close: 85k opening + 60k bought - 62k left = 83k cost of goods sold.
    adjust.stock_count(c, org["id"], today, 62000)
    event("demo.seeded", org_id=org["id"], samples=len(samples))
    return org


@app.get("/api/orgs/{org}/dashboard")
def get_dashboard(org=Depends(org_id), c=Depends(conn), today: date | None = None):
    return reports.dashboard(c, org, today or date.today())


@app.post("/api/orgs/{org}/capture")
def post_capture(body: CaptureIn, org=Depends(org_id), c=Depends(conn)):
    if not body.text.strip():
        raise HTTPException(400, "empty text")
    return capture.capture(c, org, body.text, body.source, today=body.entry_date or date.today())


@app.get("/api/orgs/{org}/drafts")
def list_drafts(org=Depends(org_id), c=Depends(conn), status: str = "needs_clarification,ready_for_review"):
    return capture.queue(c, org, tuple(status.split(",")))


@app.post("/api/orgs/{org}/drafts/{draft_id}/answer")
def post_answer(draft_id: str, body: AnswerIn, org=Depends(org_id), c=Depends(conn)):
    return capture.answer(c, org, draft_id, body.field, body.value)


@app.patch("/api/orgs/{org}/drafts/{draft_id}")
def patch_draft(draft_id: str, body: dict, org=Depends(org_id), c=Depends(conn)):
    return capture.edit(c, org, draft_id, body)


@app.post("/api/orgs/{org}/drafts/{draft_id}/approve")
def post_approve(draft_id: str, org=Depends(org_id), c=Depends(conn)):
    return capture.approve(c, org, draft_id)


@app.post("/api/orgs/{org}/drafts/approve-batch")
def post_approve_batch(body: BatchIn, org=Depends(org_id), c=Depends(conn)):
    done, failed = [], []
    for i in body.ids:
        try:
            done.append(capture.approve(c, org, i)["id"])
        except LedgerError as e:
            failed.append({"id": i, "error": str(e)})
    event("draft.batch_approved", logging.WARNING if failed else logging.INFO, org_id=org, requested=len(body.ids),
          posted=len(done), failed=failed or None)
    return {"posted": done, "failed": failed}


@app.post("/api/orgs/{org}/drafts/{draft_id}/reject")
def post_reject(draft_id: str, org=Depends(org_id), c=Depends(conn)):
    return capture.reject(c, org, draft_id)


@app.get("/api/orgs/{org}/journal")
def get_journal(org=Depends(org_id), c=Depends(conn), start: date | None = None, end: date | None = None):
    return reports.journal(c, org, start, end)


@app.post("/api/orgs/{org}/journal/{entry_id}/reverse")
def post_reverse(entry_id: str, body: ReverseIn, org=Depends(org_id), c=Depends(conn)):
    return ledger.reverse(c, org, entry_id, body.on or date.today())


@app.get("/api/orgs/{org}/accounts")
def get_accounts(org=Depends(org_id), c=Depends(conn)):
    return c.execute("SELECT * FROM accounts WHERE organization_id = %s ORDER BY code", (org,)).fetchall()


@app.get("/api/orgs/{org}/ledger/{account_id}")
def get_ledger(account_id: str, org=Depends(org_id), c=Depends(conn), start: date | None = None, end: date | None = None):
    out = reports.account_ledger(c, org, account_id, start, end)
    if out is None:
        raise HTTPException(404, "account not found")
    return out


@app.get("/api/orgs/{org}/trial-balance")
def get_tb(org=Depends(org_id), c=Depends(conn), as_of: date | None = None):
    return reports.trial_balance(c, org, as_of or date.today())


@app.get("/api/orgs/{org}/profit-loss")
def get_pl(org=Depends(org_id), c=Depends(conn), start: date | None = None, end: date | None = None):
    end = end or date.today()
    return reports.profit_and_loss(c, org, start or end.replace(day=1), end)


@app.get("/api/orgs/{org}/balance-sheet")
def get_bs(org=Depends(org_id), c=Depends(conn), as_of: date | None = None):
    return reports.balance_sheet(c, org, as_of or date.today())


@app.post("/api/orgs/{org}/opening-balances")
def post_opening(body: OpeningIn, org=Depends(org_id), c=Depends(conn)):
    with c.transaction():
        return adjust.opening_balances(c, org, body.on, [i.model_dump() for i in body.items])


@app.get("/api/orgs/{org}/stock")
def get_stock(org=Depends(org_id), c=Depends(conn), as_of: date | None = None):
    as_of = as_of or date.today()
    book = next((r["balance"] for r in reports.trial_balance(c, org, as_of)["rows"] if r["role"] == "inventory"), 0)
    pl = reports.profit_and_loss(c, org, reports.fiscal_year_start(c, org, as_of), as_of)
    return {"as_of": as_of, "book_value": book, "last_stock_count": pl["last_stock_count"],
            "stock_count_needed": pl["stock_count_needed"]}


@app.post("/api/orgs/{org}/stock-count")
def post_stock_count(body: StockIn, org=Depends(org_id), c=Depends(conn)):
    with c.transaction():
        je = adjust.stock_count(c, org, body.on or date.today(), body.value)
    return {"entry": je}


@app.post("/api/orgs/{org}/depreciation")
def post_depreciation(body: DepreciationIn, org=Depends(org_id), c=Depends(conn)):
    with c.transaction():
        return adjust.depreciation(c, org, body.on or date.today(), body.amount)


@app.get("/api/orgs/{org}/periods")
def get_periods(org=Depends(org_id), c=Depends(conn)):
    return adjust.periods(c, org)


@app.post("/api/orgs/{org}/periods/{period_id}/close")
def post_close(period_id: str, org=Depends(org_id), c=Depends(conn)):
    return adjust.close_year(c, org, period_id)


@app.post("/api/orgs/{org}/periods/{period_id}/reopen")
def post_reopen(period_id: str, org=Depends(org_id), c=Depends(conn)):
    return adjust.reopen_year(c, org, period_id)


@app.get("/api/orgs/{org}/checks")
def get_checks(org=Depends(org_id), c=Depends(conn)):
    return checks.run_all(c, org, date.today())


@app.get("/api/orgs/{org}/parties")
def get_parties(org=Depends(org_id), c=Depends(conn)):
    return reports.party_balances(c, org)
