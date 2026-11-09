"""Draft schema, clarifying questions and deterministic templates from a draft to journal lines.

The parser (rules or LLM) only fills a ParsedDraft. Which accounts get debited and
credited is decided here, never by the language model.
"""
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from .coa import EXPENSE_CATEGORIES

TxType = Literal["sale", "purchase", "expense", "receipt", "payment", "capital", "drawing",
                 "other_income", "transfer", "unknown"]
Method = Literal["cash", "bank", "bkash", "nagad", "rocket", "credit"]
MONEY_METHODS = ["cash", "bank", "bkash", "nagad", "rocket"]

TYPE_LABELS = {
    "sale": ("বিক্রি", "Sale"), "purchase": ("মাল ক্রয়", "Purchase"), "expense": ("খরচ", "Expense"),
    "receipt": ("বাকি আদায়", "Collection from customer"), "payment": ("দেনা পরিশোধ", "Payment to supplier"),
    "capital": ("মূলধন জমা", "Owner capital"), "drawing": ("মালিকের উত্তোলন", "Owner drawing"),
    "other_income": ("অন্যান্য আয়", "Other income"), "transfer": ("টাকা স্থানান্তর", "Transfer"),
    "unknown": ("অজানা", "Unknown"),
}
METHOD_LABELS = {"cash": "ক্যাশ", "bank": "ব্যাংক", "bkash": "বিকাশ", "nagad": "নগদ", "rocket": "রকেট", "credit": "বাকি"}


class Question(BaseModel):
    field: str
    text: str
    options: list[dict] = Field(default_factory=list)   # [{value, label}]


class ProposedLine(BaseModel):
    role: str
    debit: Decimal = Decimal(0)
    credit: Decimal = Decimal(0)
    party: str | None = None


class ParsedDraft(BaseModel):
    transaction_type: TxType = "unknown"
    amount: Decimal | None = None
    entry_date: date
    payment_method: Method | None = None
    transfer_to: Method | None = None        # for transfers: payment_method is the source
    party: str | None = None
    expense_category: str | None = None
    description: str = ""
    confidence: float = 0.0
    notes: list[str] = Field(default_factory=list)
    # derived
    missing: list[str] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    lines: list[ProposedLine] = Field(default_factory=list)
    summary: str = ""


def needs_party(d: ParsedDraft) -> bool:
    return d.transaction_type in ("receipt", "payment") or d.payment_method == "credit"


def method_question(d: ParsedDraft) -> Question:
    incoming = d.transaction_type in ("sale", "receipt", "capital", "other_income")
    allowed = MONEY_METHODS + (["credit"] if d.transaction_type in ("sale", "purchase", "expense") else [])
    return Question(
        field="payment_method",
        text="টাকাটা কীভাবে পেয়েছেন?" if incoming else "টাকাটা কোথা থেকে দিয়েছেন?",
        options=[{"value": m, "label": METHOD_LABELS[m]} for m in allowed],
    )


def complete(d: ParsedDraft) -> ParsedDraft:
    """Compute missing fields, questions, proposed lines and a plain-language summary."""
    d = d.model_copy(deep=True)
    if d.transaction_type == "expense" and d.expense_category not in EXPENSE_CATEGORIES:
        d.expense_category = "misc"
    if d.transaction_type in ("receipt", "payment", "capital", "drawing", "other_income") and d.payment_method == "credit":
        d.payment_method = None
    missing, qs = [], []
    if d.transaction_type == "unknown":
        missing.append("transaction_type")
        qs.append(Question(field="transaction_type", text="এটা কী ধরনের লেনদেন?",
                           options=[{"value": k, "label": v[0]} for k, v in TYPE_LABELS.items() if k != "unknown"]))
    if d.amount is None or d.amount <= 0:
        missing.append("amount")
        qs.append(Question(field="amount", text="কত টাকা?"))
    if d.transaction_type != "unknown" and d.payment_method is None:
        missing.append("payment_method")
        qs.append(method_question(d))
    if d.transaction_type == "transfer" and d.transfer_to is None:
        missing.append("transfer_to")
        qs.append(Question(field="transfer_to", text="টাকাটা কোথায় গেছে?",
                           options=[{"value": m, "label": METHOD_LABELS[m]} for m in MONEY_METHODS if m != d.payment_method]))
    if needs_party(d) and not d.party:
        missing.append("party")
        who = "কার কাছ থেকে?" if d.transaction_type in ("sale", "receipt") else "কাকে?"
        qs.append(Question(field="party", text=f"{who} নামটা বলুন।"))
    d.missing, d.questions = missing, qs
    d.lines = template_lines(d) if not missing else []
    d.summary = summarize(d)
    return d


def template_lines(d: ParsedDraft) -> list[ProposedLine]:
    a = d.amount
    m = d.payment_method
    t = d.transaction_type
    money = m if m != "credit" else None
    party = d.party

    def dr(role, p=None):
        return ProposedLine(role=role, debit=a, party=p)

    def cr(role, p=None):
        return ProposedLine(role=role, credit=a, party=p)

    if t == "sale":
        return [dr(money) if money else dr("ar", party), cr("sales")]
    if t == "purchase":
        return [dr("purchases"), cr(money) if money else cr("ap", party)]
    if t == "expense":
        return [dr(f"expense:{d.expense_category}"), cr(money) if money else cr("ap", party)]
    if t == "receipt":
        return [dr(money), cr("ar", party)]
    if t == "payment":
        return [dr("ap", party), cr(money)]
    if t == "capital":
        return [dr(money), cr("capital")]
    if t == "drawing":
        return [dr("drawings"), cr(money)]
    if t == "other_income":
        return [dr(money), cr("other_income")]
    if t == "transfer":
        return [dr(d.transfer_to), cr(money)]
    return []


def bn_money(v: Decimal | None) -> str:
    if v is None:
        return "?"
    n = int(v)
    s = str(n)
    if len(s) > 3:   # Indian grouping 12,34,567
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(([head] if head else []) + parts + [tail])
    paisa = v - n
    return "৳" + s + (f".{int(paisa * 100):02d}" if paisa else "")


def summarize(d: ParsedDraft) -> str:
    label = TYPE_LABELS[d.transaction_type][0]
    parts = [f"{bn_money(d.amount)} {label}"]
    if d.party:
        parts.append(d.party)
    if d.transaction_type == "transfer" and d.payment_method and d.transfer_to:
        parts.append(f"{METHOD_LABELS[d.payment_method]} → {METHOD_LABELS[d.transfer_to]}")
    elif d.payment_method:
        parts.append(METHOD_LABELS[d.payment_method])
    return " · ".join(parts)
