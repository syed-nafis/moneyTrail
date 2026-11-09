"""HTTP API. Run: uvicorn hisab.api:app --reload"""
from contextlib import asynccontextmanager
from datetime import date
from typing import Iterator

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import capture, db, ledger, llm, reports
from .coa import create_organization
from .ledger import LedgerError

@asynccontextmanager
async def lifespan(_: FastAPI):
    with db.connect() as c:
        db.migrate(c)
    yield


app = FastAPI(title="Hisab AI", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000"], allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(LedgerError)
def _ledger_error(_: Request, e: LedgerError):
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


@app.get("/api/health")
def health():
    return {"ok": True, "llm": llm.enabled()}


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
    org = create_organization(c, "Green Grocery", "Rafiq (Owner)", "Nusrat (Accountant)")["organization"]
    today = date.today()
    samples = [
        (6, "মূলধন ৫ লাখ টাকা ব্যাংকে জমা দিলাম মূলধন হিসেবে"),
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


@app.get("/api/orgs/{org}/parties")
def get_parties(org=Depends(org_id), c=Depends(conn)):
    return reports.party_balances(c, org)
