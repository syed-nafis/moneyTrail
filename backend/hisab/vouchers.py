"""Draft schema, clarifying questions and deterministic templates from a draft to journal lines.

The parser (rules or LLM) only fills a ParsedDraft. Which accounts get debited and
credited is decided here, never by the language model.
"""
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from .coa import EXPENSE_CATEGORIES

TxType = Literal["sale", "purchase", "expense", "receipt", "payment", "capital", "drawing", "other_income",
                 "transfer", "sales_return", "purchase_return", "loan_received", "loan_repayment",
                 "asset_purchase", "vat_payment", "unknown"]
Method = Literal["cash", "bank", "bkash", "nagad", "rocket", "credit"]
MONEY_METHODS = ["cash", "bank", "bkash", "nagad", "rocket"]

TYPE_LABELS = {
    "sale": ("বিক্রি", "Sale"), "purchase": ("মাল ক্রয়", "Purchase"), "expense": ("খরচ", "Expense"),
    "receipt": ("বাকি আদায়", "Collection from customer"), "payment": ("দেনা পরিশোধ", "Payment to supplier"),
    "capital": ("মূলধন জমা", "Owner capital"), "drawing": ("মালিকের উত্তোলন", "Owner drawing"),
    "other_income": ("অন্যান্য আয়", "Other income"), "transfer": ("টাকা স্থানান্তর", "Transfer"),
    "sales_return": ("বিক্রয় ফেরত", "Sales return"), "purchase_return": ("ক্রয় ফেরত", "Purchase return"),
    "loan_received": ("ঋণ গ্রহণ", "Loan received"), "loan_repayment": ("ঋণ পরিশোধ", "Loan repayment"),
    "asset_purchase": ("সম্পদ ক্রয়", "Equipment purchase"), "vat_payment": ("ভ্যাট জমা", "VAT payment"),
    "unknown": ("অজানা", "Unknown"),
}
METHOD_LABELS = {"cash": "ক্যাশ", "bank": "ব্যাংক", "bkash": "বিকাশ", "nagad": "নগদ", "rocket": "রকেট", "credit": "বাকি"}

# Money comes in for these types (the payment method is where it arrived).
INCOMING = {"sale", "receipt", "capital", "other_income", "loan_received", "purchase_return"}
# Types that may be on credit (বাকি) instead of paid now; credit needs a party.
CREDIT_OK = {"sale", "purchase", "expense", "sales_return", "purchase_return", "asset_purchase"}
# Secondary amounts and the types they belong to. A fee is a bank/MFS charge on any money movement.
EXTRAS = {"discount": {"receipt", "payment"}, "vat": {"sale"}, "interest": {"loan_repayment"}}
EXTRA_LABELS = {"discount": "ছাড়", "vat": "ভ্যাট", "interest": "সুদ", "fee": "চার্জ"}
CENT = Decimal("0.01")


class Question(BaseModel):
    field: str
    text: str
    options: list[dict] = Field(default_factory=list)   # [{value, label}]


class ProposedLine(BaseModel):
    role: str
    debit: Decimal = Decimal(0)
    credit: Decimal = Decimal(0)
    party: str | None = None


class Payment(BaseModel):
    """One part of how a transaction was settled: ৳5,000 cash, ৳3,000 on credit (বাকি)."""
    method: Method
    amount: Decimal


class Flag(BaseModel):
    """Something a person must look at before posting. A `block` flag needs an explicit yes."""
    code: str
    level: Literal["block", "warn"]
    message: str
    detail: dict = Field(default_factory=dict)


class ParsedDraft(BaseModel):
    transaction_type: TxType = "unknown"
    amount: Decimal | None = None              # money that moved; for a receipt/payment, the cash part
    entry_date: date
    payment_method: Method | None = None
    payments: list[Payment] = Field(default_factory=list)   # two or more parts; replaces payment_method
    transfer_to: Method | None = None        # for transfers: payment_method is the source
    party: str | None = None
    expense_category: str | None = None
    discount: Decimal | None = None          # receipt: discount allowed; payment: discount received
    vat: Decimal | None = None               # sale: output VAT included in amount
    interest: Decimal | None = None          # loan repayment: interest part of amount
    fee: Decimal | None = None               # bank/MFS charge taken from the money account
    description: str = ""
    confidence: float = 0.0
    notes: list[str] = Field(default_factory=list)
    corrections: list[str] = Field(default_factory=list)   # what the speaker corrected mid-note
    flags: list[Flag] = Field(default_factory=list)        # set by capture (needs the database)
    # derived
    missing: list[str] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    lines: list[ProposedLine] = Field(default_factory=list)
    summary: str = ""


def sides(d: ParsedDraft) -> list[tuple[str, Decimal]]:
    """How the transaction was settled: [(method, amount)]. One part unless `payments` is set."""
    if d.payments:
        return [(p.method, p.amount) for p in d.payments]
    return [(d.payment_method, d.amount)]


def on_credit(d: ParsedDraft) -> bool:
    return any(m == "credit" for m, _ in sides(d))


def needs_party(d: ParsedDraft) -> bool:
    return d.transaction_type in ("receipt", "payment") or \
        (on_credit(d) and d.transaction_type in CREDIT_OK)


def method_question(d: ParsedDraft) -> Question:
    incoming = d.transaction_type in INCOMING
    allowed = MONEY_METHODS + (["credit"] if d.transaction_type in CREDIT_OK else [])
    return Question(
        field="payment_method",
        text="টাকাটা কীভাবে পেয়েছেন?" if incoming else "টাকাটা কোথা থেকে দিয়েছেন?",
        options=[{"value": m, "label": METHOD_LABELS[m]} for m in allowed],
    )


def _bad_cents(v: Decimal | None) -> bool:
    return v is not None and v != v.quantize(CENT)


def complete(d: ParsedDraft) -> ParsedDraft:
    """Compute missing fields, questions, proposed lines and a plain-language summary."""
    d = d.model_copy(deep=True)
    t = d.transaction_type
    if t == "expense" and d.expense_category not in EXPENSE_CATEGORIES:
        d.expense_category = "misc"
    if t != "expense":
        d.expense_category = None
    if t != "transfer":
        d.transfer_to = None
    if d.payment_method == "credit" and t not in CREDIT_OK and t != "unknown":
        d.payment_method = None
    # Split payments: merge repeated methods, drop empty parts; a single part is a plain payment method.
    merged: dict[str, Decimal] = {}
    for p in d.payments:
        if p.amount and p.amount > 0:
            merged[p.method] = merged.get(p.method, Decimal(0)) + p.amount
    d.payments = [Payment(method=m, amount=v) for m, v in merged.items()]
    if t == "transfer":
        d.payments = []
    if len(d.payments) == 1:
        d.payment_method = d.payment_method or d.payments[0].method
        d.payments = []
    if d.payments:
        d.payment_method = None
    # A transfer moves money between two different money accounts; never to "credit" or to itself.
    if t == "transfer" and (d.transfer_to == "credit" or d.transfer_to == d.payment_method):
        d.transfer_to = None
    missing, qs = [], []

    # Secondary amounts: drop ones that do not apply, ask again for impossible ones.
    for name, types in EXTRAS.items():
        v = getattr(d, name)
        if v is not None and (v <= 0 or (t != "unknown" and t not in types)):
            setattr(d, name, None)
    if d.fee is not None and (d.fee <= 0 or all(m == "credit" for m, _ in sides(d))):
        d.fee = None
    for name in ("vat", "interest"):
        v = getattr(d, name)
        if v is not None and d.amount is not None and v >= d.amount:
            missing.append(name)
            qs.append(Question(field=name, text=f"{EXTRA_LABELS[name]} মোট টাকার চেয়ে কম হবে। {EXTRA_LABELS[name]} কত?"))
    for name in ("discount", "vat", "interest", "fee"):
        if _bad_cents(getattr(d, name)) and name not in missing:
            missing.append(name)
            qs.append(Question(field=name, text=f"{EXTRA_LABELS[name]} পয়সা পর্যন্ত (২ ঘর দশমিক) লিখুন।"))

    if t == "unknown":
        missing.append("transaction_type")
        qs.append(Question(field="transaction_type", text="এটা কী ধরনের লেনদেন?",
                           options=[{"value": k, "label": v[0]} for k, v in TYPE_LABELS.items() if k != "unknown"]))
    if d.amount is None or d.amount <= 0 or _bad_cents(d.amount):
        missing.append("amount")
        qs.append(Question(field="amount", text="কত টাকা?"))
    if t != "unknown" and d.payment_method is None and not d.payments:
        missing.append("payment_method")
        qs.append(method_question(d))
    if d.payments and "amount" not in missing:
        parts = sum((p.amount for p in d.payments), Decimal(0))
        bad_credit = t != "unknown" and t not in CREDIT_OK and on_credit(d)
        if parts != d.amount or bad_credit or any(_bad_cents(p.amount) for p in d.payments):
            missing.append("payments")
            said = ", ".join(f"{METHOD_LABELS[p.method]} {bn_money(p.amount)}" for p in d.payments)
            why = "এই লেনদেনে বাকি হয় না।" if bad_credit else f"ভাগগুলোর যোগফল ({bn_money(parts)}) মোট টাকার ({bn_money(d.amount)}) সমান নয়।"
            qs.append(Question(field="payment_method", text=f"{why} ({said}) টাকাটা কীভাবে লেনদেন হয়েছে?",
                               options=method_question(d).options))
    if t == "transfer" and d.transfer_to is None:
        missing.append("transfer_to")
        qs.append(Question(field="transfer_to", text="টাকাটা কোথায় গেছে?",
                           options=[{"value": m, "label": METHOD_LABELS[m]} for m in MONEY_METHODS if m != d.payment_method]))
    if needs_party(d) and not d.party:
        missing.append("party")
        who = "কার কাছ থেকে?" if t in ("sale", "receipt", "sales_return") else "কাকে?"
        qs.append(Question(field="party", text=f"{who} নামটা বলুন।"))
    d.missing, d.questions = missing, qs
    d.lines = template_lines(d) if not missing else []
    d.summary = summarize(d)
    return d


def template_lines(d: ParsedDraft) -> list[ProposedLine]:
    """Deterministic debit/credit lines for a complete draft."""
    a = d.amount
    t = d.transaction_type
    money = d.payment_method if d.payment_method != "credit" else None
    party = d.party
    zero = Decimal(0)

    def dr(role, amt=None, p=None):
        return ProposedLine(role=role, debit=a if amt is None else amt, party=p)

    def cr(role, amt=None, p=None):
        return ProposedLine(role=role, credit=a if amt is None else amt, party=p)

    parts = sides(d)
    first_money = next((m for m, _ in parts if m != "credit"), None)

    def money_in(credit_role=None):    # debit each money account; the part on credit goes to the party's account
        return [dr(m, amt) if m != "credit" else dr(credit_role, amt, party) for m, amt in parts]

    def money_out(credit_role=None):   # credit each money account; the part on credit goes to the party's account
        return [cr(m, amt) if m != "credit" else cr(credit_role, amt, party) for m, amt in parts]

    disc, vat, interest = d.discount or zero, d.vat or zero, d.interest or zero
    if t == "sale":
        lines = money_in("ar") + [cr("sales", a - vat)]
        if vat:
            lines.append(cr("vat_payable", vat))
    elif t == "purchase":
        lines = [dr("purchases")] + money_out("ap")
    elif t == "expense":
        lines = [dr(f"expense:{d.expense_category}")] + money_out("ap")
    elif t == "receipt":
        lines = money_in() + ([dr("discount_allowed", disc)] if disc else []) + [cr("ar", a + disc, party)]
    elif t == "payment":
        lines = [dr("ap", a + disc, party)] + money_out() + ([cr("discount_received", disc)] if disc else [])
    elif t == "capital":
        lines = money_in() + [cr("capital")]
    elif t == "drawing":
        lines = [dr("drawings")] + money_out()
    elif t == "other_income":
        lines = money_in() + [cr("other_income")]
    elif t == "transfer":
        lines = [dr(d.transfer_to), cr(money)]
    elif t == "sales_return":       # goods come back from a customer: refund, or reduce what they owe
        lines = [dr("sales_returns")] + money_out("ar")
    elif t == "purchase_return":    # goods go back to a supplier: refund, or reduce what we owe
        lines = money_in("ap") + [cr("purchase_returns")]
    elif t == "loan_received":
        lines = money_in() + [cr("loan", p=party)]
    elif t == "loan_repayment":
        lines = [dr("loan", a - interest, party)] + ([dr("expense:interest", interest)] if interest else []) + money_out()
    elif t == "asset_purchase":
        lines = [dr("fixed_assets")] + money_out("ap")
    elif t == "vat_payment":
        lines = [dr("vat_payable")] + money_out()
    else:
        return []
    if d.fee and first_money:
        lines += [dr("expense:charges", d.fee), cr(first_money, d.fee)]
    return lines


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
    elif d.payments:
        parts.append(" + ".join(f"{METHOD_LABELS[p.method]} {bn_money(p.amount)}" for p in d.payments))
    elif d.payment_method:
        parts.append(METHOD_LABELS[d.payment_method])
    for name, label in EXTRA_LABELS.items():
        if getattr(d, name):
            parts.append(f"{label} {bn_money(getattr(d, name))}")
    return " · ".join(parts)
