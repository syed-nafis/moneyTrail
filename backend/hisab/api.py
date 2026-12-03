"""HTTP API. Run: uvicorn hisab.api:app --reload"""
import logging
import os
import time
import traceback
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Iterator
from uuid import uuid4

import psycopg
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import adjust, ai, capture, checks, clock, db, issues, ledger, log, reports, storage
from .coa import create_organization
from .ledger import Entry, LedgerError, Line, NeedsAction
from .log import event

log.setup()
QUIET_PATHS = {"/api/health", "/api/events"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    with db.connect() as c:
        db.migrate(c)
        event("app.started", **_ai_status(c))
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
    except Exception as e:
        event("http.error", logging.ERROR, method=request.method, path=request.url.path, exc_info=True)
        issues.record_safely(request.scope.get("path_params", {}).get("org"), "http",
                             f"{request.method} {request.url.path}: {type(e).__name__}: {str(e)[:500]}",
                             context={"traceback": traceback.format_exc()[-6000:]})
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
    if isinstance(e, NeedsAction):      # a person has to do something first; not a fault
        return JSONResponse({"detail": str(e), "flags": getattr(e, "flags", [])}, status_code=409)
    if isinstance(e, capture.CaptureError):     # the capture pipeline logs its own failures, with the source attached
        return JSONResponse({"detail": str(e)}, status_code=422)
    # A refused request is logged as an issue so the cause can be checked later.
    params = request.scope.get("path_params", {})
    issues.record_safely(params.get("org"), "capture" if "capture" in request.url.path else "post",
                         f"{request.method} {request.url.path}: {e}", draft_id=params.get("draft_id"),
                         entry_id=params.get("entry_id"))
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(storage.StorageError)
def _storage_error(request: Request, e: storage.StorageError):
    return JSONResponse({"detail": str(e)}, status_code=400)


def _ai_status(c) -> dict:
    llm, stt = ai.llm(conn=c), ai.stt(conn=c)
    return {"llm": llm is not None, "llm_model": f"{llm.provider}:{llm.model}" if llm else None,
            "stt": stt is not None, "stt_model": f"{stt.provider}:{stt.model}" if stt else None,
            "cap_reached": ai.settings.load(c)["cap_reached"]}


def conn() -> Iterator[psycopg.Connection]:
    with db.connect() as c:
        yield c


def org_id(org: str, c: psycopg.Connection = Depends(conn)) -> str:
    if not c.execute("SELECT 1 FROM organizations WHERE id::text = %s", (org,)).fetchone():
        raise HTTPException(404, "organization not found")
    return org


def actor(org=Depends(org_id), c: psycopg.Connection = Depends(conn), x_user_id: str | None = Header(None)) -> str | None:
    """Who is acting. Until login exists: the X-User-Id header if it names a member of this
    organization, else the organization's accountant (else its owner). Never anonymous."""
    if x_user_id:
        row = c.execute("SELECT user_id FROM memberships WHERE organization_id = %s AND user_id::text = %s",
                        (org, x_user_id)).fetchone()
        if row is None:
            raise HTTPException(403, "this user is not a member of the organization")
        return row["user_id"]
    row = c.execute("""SELECT user_id FROM memberships WHERE organization_id = %s
                        ORDER BY (role = 'accountant') DESC, (role = 'owner') DESC LIMIT 1""", (org,)).fetchone()
    return row["user_id"] if row else None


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


class ApproveIn(BaseModel):
    acknowledge: list[str] = Field(default_factory=list)    # codes of blocking flags the person confirmed


class VoucherLine(BaseModel):
    account_id: str
    debit: str = "0"
    credit: str = "0"
    party: str | None = None
    memo: str | None = None


class VoucherIn(BaseModel):
    entry_date: date
    memo: str = Field(min_length=3, max_length=500)
    lines: list[VoucherLine] = Field(min_length=2)


class IssueIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    draft_id: str | None = None
    entry_id: str | None = None
    page: str | None = Field(None, max_length=200)


class ResolveIn(BaseModel):
    resolution: str = ""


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
def health(c=Depends(conn)):
    return {"ok": True, **_ai_status(c)}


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
    today = clock.today()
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
            capture.approve(c, org["id"], d["id"], acknowledge="all")
    for text in ["আজ রহিমকে ১৫ হাজার টাকা দিলাম, আগের মাল কেনার বাকি টাকা।", "আজকে ১২ হাজার টাকার ফল বিক্রি বিকাশে"]:
        capture.capture(c, org["id"], text, use_llm=False)
    # Counted stock at today's close: 85k opening + 60k bought - 62k left = 83k cost of goods sold.
    adjust.stock_count(c, org["id"], today, 62000)
    event("demo.seeded", org_id=org["id"], samples=len(samples))
    return org


@app.get("/api/orgs/{org}/dashboard")
def get_dashboard(org=Depends(org_id), c=Depends(conn), today: date | None = None):
    return reports.dashboard(c, org, today or clock.today())


@app.post("/api/orgs/{org}/capture")
def post_capture(body: CaptureIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    """A typed note. Returns {source, drafts}: one draft per transaction found in the note."""
    if not body.text.strip():
        raise HTTPException(400, "empty text")
    return capture.capture_text(c, org, body.text, body.source, user_id=user, today=body.entry_date or clock.today())


@app.post("/api/orgs/{org}/capture/voice")
async def post_capture_voice(file: UploadFile = File(...), transcript: str | None = Form(None),
                             org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    """A voice clip. The clip is stored, transcribed, and drafted. `transcript` is the browser's own
    recognition, used only when no speech-to-text provider is available."""
    return capture.capture_voice(c, org, await file.read(), file.content_type or "", browser_transcript=transcript,
                                 user_id=user)


@app.post("/api/orgs/{org}/capture/image")
async def post_capture_image(file: UploadFile = File(...), note: str | None = Form(None),
                             org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    """A photo of a receipt, invoice, memo or wallet screen."""
    return capture.capture_image(c, org, await file.read(), file.content_type or "", note=note, user_id=user)


@app.get("/api/orgs/{org}/sources/{source_id}")
def get_source(source_id: str, org=Depends(org_id), c=Depends(conn)):
    row = c.execute("SELECT * FROM sources WHERE organization_id = %s AND id::text = %s", (org, source_id)).fetchone()
    if row is None:
        raise HTTPException(404, "source not found")
    return row


@app.get("/api/orgs/{org}/sources/{source_id}/file")
def get_source_file(source_id: str, org=Depends(org_id), c=Depends(conn)):
    """The original voice clip or photo."""
    row = c.execute("SELECT file_path, mime FROM sources WHERE organization_id = %s AND id::text = %s",
                    (org, source_id)).fetchone()
    if row is None or not row["file_path"]:
        raise HTTPException(404, "no file for this source")
    return FileResponse(storage.path(row["file_path"]), media_type=row["mime"])


@app.get("/api/orgs/{org}/drafts")
def list_drafts(org=Depends(org_id), c=Depends(conn), status: str = "needs_clarification,ready_for_review"):
    return capture.queue(c, org, tuple(status.split(",")))


@app.post("/api/orgs/{org}/drafts/{draft_id}/answer")
def post_answer(draft_id: str, body: AnswerIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    return capture.answer(c, org, draft_id, body.field, body.value, user_id=user)


@app.patch("/api/orgs/{org}/drafts/{draft_id}")
def patch_draft(draft_id: str, body: dict, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    return capture.edit(c, org, draft_id, body, user_id=user)


@app.post("/api/orgs/{org}/drafts/{draft_id}/approve")
def post_approve(draft_id: str, body: ApproveIn | None = None, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    """Post a draft. Blocking flags must be listed in `acknowledge`, else 409 with the flags."""
    return capture.approve(c, org, draft_id, user_id=user, acknowledge=tuple(body.acknowledge) if body else ())


@app.post("/api/orgs/{org}/drafts/approve-batch")
def post_approve_batch(body: BatchIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    """Approve several drafts. A draft with a blocking flag is never posted in a batch: it needs its own yes."""
    done, failed = [], []
    for i in body.ids:
        try:
            done.append(capture.approve(c, org, i, user_id=user)["id"])
        except NeedsAction as e:
            failed.append({"id": i, "error": str(e), "needs_confirmation": bool(getattr(e, "flags", None))})
        except LedgerError as e:
            failed.append({"id": i, "error": str(e)})
            issues.record(c, org, "system_error", "post", f"batch approve: {e}", draft_id=i, user_id=user)
    event("draft.batch_approved", logging.WARNING if failed else logging.INFO, org_id=org, requested=len(body.ids),
          posted=len(done), failed=failed or None)
    return {"posted": done, "failed": failed}


@app.post("/api/orgs/{org}/drafts/{draft_id}/reject")
def post_reject(draft_id: str, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    return capture.reject(c, org, draft_id, user_id=user)


@app.get("/api/orgs/{org}/journal")
def get_journal(org=Depends(org_id), c=Depends(conn), start: date | None = None, end: date | None = None):
    return reports.journal(c, org, start, end)


@app.post("/api/orgs/{org}/journal/{entry_id}/reverse")
def post_reverse(entry_id: str, body: ReverseIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    return ledger.reverse(c, org, entry_id, body.on or clock.today(), user_id=user)


@app.post("/api/orgs/{org}/journal")
def post_voucher(body: VoucherIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    """A manual journal voucher: the accountant chooses the accounts and amounts directly.
    It goes through the same ledger engine, so it must balance and use this organization's accounts."""
    with c.transaction():
        lines = [Line(account_id=l.account_id, debit=l.debit, credit=l.credit, memo=l.memo,
                      party_id=capture._party_id(c, org, l.party, "manual")) for l in body.lines]
        return ledger.post(c, org, Entry(body.entry_date, "manual", lines, body.memo), posted_by=user)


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
    return reports.trial_balance(c, org, as_of or clock.today())


@app.get("/api/orgs/{org}/profit-loss")
def get_pl(org=Depends(org_id), c=Depends(conn), start: date | None = None, end: date | None = None):
    end = end or clock.today()
    return reports.profit_and_loss(c, org, start or end.replace(day=1), end)


@app.get("/api/orgs/{org}/balance-sheet")
def get_bs(org=Depends(org_id), c=Depends(conn), as_of: date | None = None):
    return reports.balance_sheet(c, org, as_of or clock.today())


@app.post("/api/orgs/{org}/opening-balances")
def post_opening(body: OpeningIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    with c.transaction():
        return adjust.opening_balances(c, org, body.on, [i.model_dump() for i in body.items], user_id=user)


@app.get("/api/orgs/{org}/stock")
def get_stock(org=Depends(org_id), c=Depends(conn), as_of: date | None = None):
    as_of = as_of or clock.today()
    book = next((r["balance"] for r in reports.trial_balance(c, org, as_of)["rows"] if r["role"] == "inventory"), 0)
    pl = reports.profit_and_loss(c, org, reports.fiscal_year_start(c, org, as_of), as_of)
    return {"as_of": as_of, "book_value": book, "last_stock_count": pl["last_stock_count"],
            "stock_count_needed": pl["stock_count_needed"]}


@app.post("/api/orgs/{org}/stock-count")
def post_stock_count(body: StockIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    with c.transaction():
        je = adjust.stock_count(c, org, body.on or clock.today(), body.value, user_id=user)
    return {"entry": je}


@app.post("/api/orgs/{org}/depreciation")
def post_depreciation(body: DepreciationIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    with c.transaction():
        return adjust.depreciation(c, org, body.on or clock.today(), body.amount, user_id=user)


@app.get("/api/orgs/{org}/periods")
def get_periods(org=Depends(org_id), c=Depends(conn)):
    return adjust.periods(c, org)


@app.post("/api/orgs/{org}/periods/{period_id}/close")
def post_close(period_id: str, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    return adjust.close_year(c, org, period_id, user_id=user)


@app.post("/api/orgs/{org}/periods/{period_id}/reopen")
def post_reopen(period_id: str, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    return adjust.reopen_year(c, org, period_id, user_id=user)


@app.get("/api/orgs/{org}/checks")
def get_checks(org=Depends(org_id), c=Depends(conn)):
    return checks.run_all(c, org, clock.today())


@app.get("/api/orgs/{org}/parties")
def get_parties(org=Depends(org_id), c=Depends(conn)):
    return reports.party_balances(c, org)


# --- Issue log: problems reported by users or raised by the system ---------------------------

@app.post("/api/orgs/{org}/issues")
def post_issue(body: IssueIn, org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    """A typed problem report, optionally about one draft or journal entry."""
    return issues.record(c, org, "user_report", "ui", body.message, draft_id=body.draft_id, entry_id=body.entry_id,
                         context={"page": body.page}, user_id=user)


@app.post("/api/orgs/{org}/issues/voice")
async def post_issue_voice(file: UploadFile = File(...), transcript: str | None = Form(None),
                           draft_id: str | None = Form(None), entry_id: str | None = Form(None),
                           page: str | None = Form(None), org=Depends(org_id), c=Depends(conn), user=Depends(actor)):
    """A spoken problem report. The clip is kept even when it cannot be transcribed."""
    data = await file.read()
    saved = storage.save(org, data, file.content_type or "")
    src = capture.new_source(c, org, "report", file=saved, user_id=user)
    text = capture.transcribe(c, org, src, data, transcript)
    return issues.record(c, org, "user_report", "ui", text or "(ভয়েস রিপোর্ট — লেখায় রূপান্তর হয়নি, ক্লিপ শুনুন)",
                         draft_id=draft_id or None, entry_id=entry_id or None, report_source_id=src["id"],
                         context={"page": page, "transcribed": bool(text)}, user_id=user)


@app.get("/api/orgs/{org}/issues")
def get_org_issues(org=Depends(org_id), c=Depends(conn), status: str | None = "open"):
    return issues.listing(c, org, status or None)


@app.get("/api/issues")
def get_all_issues(c=Depends(conn), status: str | None = "open"):
    """Every organization's issues, for the developer."""
    return issues.listing(c, None, status or None)


@app.post("/api/issues/{issue_id}/resolve")
def post_resolve_issue(issue_id: str, body: ResolveIn, c=Depends(conn)):
    row = issues.resolve(c, issue_id, body.resolution)
    if row is None:
        raise HTTPException(404, "issue not found")
    return row


# --- AI usage and cost ----------------------------------------------------------------------------

class AiSettingsIn(BaseModel):
    llm_provider: str | None = None
    llm_model: str | None = None
    stt_provider: str | None = None
    stt_model: str | None = None
    daily_cap_usd: Decimal | None = Field(None, ge=0)
    monthly_cap_usd: Decimal | None = Field(None, ge=0)


def _ai_settings_view(c) -> dict:
    s = ai.settings.load(c)
    llm, stt = ai.llm(conn=c), ai.stt(conn=c)
    return {
        "settings": {k: s.get(k) for k in ai.settings.FIELDS}, "updated_at": s.get("updated_at"),
        "spend": s["spend"], "cap_reached": s["cap_reached"],
        "active": {"llm": f"{llm.provider}:{llm.model}" if llm else None, "stt": f"{stt.provider}:{stt.model}" if stt else None},
        "llm_providers": [{"name": k, **v, "available": ai.llm_available(k)} for k, v in ai.LLM_PROVIDERS.items()],
        "stt_providers": [{"name": k, **v, "available": ai.stt_available(k)} for k, v in ai.STT_PROVIDERS.items()],
        "prices": {"llm": {k: {"input_per_m": a, "output_per_m": b} for k, (a, b) in ai.LLM_PRICES.items()},
                   "stt_per_hour": ai.STT_PRICES_PER_HOUR},
        "llm_off_by_env": os.environ.get("HISAB_LLM", "on") == "off",
    }


@app.get("/api/settings/ai")
def get_ai_settings(c=Depends(conn)):
    return _ai_settings_view(c)


@app.put("/api/settings/ai")
def put_ai_settings(body: AiSettingsIn, c=Depends(conn), x_user_id: str | None = Header(None)):
    """Fields sent replace the saved ones; send null to go back to the environment default or remove a cap."""
    try:
        ai.settings.save(c, body.model_dump(exclude_unset=True), user=x_user_id)
    except ai.settings.SettingsError as e:
        raise HTTPException(400, str(e)) from None
    return _ai_settings_view(c)


@app.get("/api/ai-usage/daily")
def get_ai_usage_daily(c=Depends(conn), days: int = 30):
    """Spend and calls per day (Dhaka time), for the Settings chart."""
    return c.execute(
        """SELECT (at AT TIME ZONE 'Asia/Dhaka')::date AS day, count(*) AS calls,
                  count(*) FILTER (WHERE NOT ok) AS failed, coalesce(sum(cost_usd), 0) AS cost_usd
             FROM llm_calls WHERE at > now() - make_interval(days => %s)
            GROUP BY 1 ORDER BY 1""", (days,)).fetchall()


@app.get("/api/ai-usage")
def get_ai_usage(c=Depends(conn), days: int = 30):
    """Calls, tokens, latency and estimated cost per provider, model and task."""
    return c.execute(
        """SELECT provider, model, task, count(*) AS calls, count(*) FILTER (WHERE NOT ok) AS failed,
                  sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
                  sum(audio_seconds) AS audio_seconds, sum(cost_usd) AS cost_usd,
                  round(avg(cost_usd), 6) AS cost_per_call, round(avg(ms)) AS avg_ms
             FROM llm_calls WHERE at > now() - make_interval(days => %s)
            GROUP BY provider, model, task ORDER BY provider, model, task""", (days,)).fetchall()
