"""Deterministic parser for everyday Bangla / Banglish / English transactions.

Fast, free and offline. Handles the common shop-floor sentences; anything it is
unsure about gets a low confidence so the LLM parser (if configured) can take over.
"""
import re
from datetime import date, timedelta

from .numbers import main_amount, nfc
from .vouchers import ParsedDraft


def _kw(*words: str) -> list[str]:
    return [nfc(w.lower()) for w in words]


SALE = _kw("বিক্রি", "বিক্রয়", "বেচা", "বেচলাম", "বেচেছি", "sale", "sold", "sell", "bikri", "bikroy", "becha")
PURCHASE = _kw("কিনলাম", "কিনেছি", "কেনা", "ক্রয়", "মাল আনলাম", "মাল এনেছি", "purchase", "bought", "buy",
               "kinlam", "kinechi", "kena", "mal anlam")
CAPITAL = _kw("মূলধন", "পুঁজি", "বিনিয়োগ", "capital", "invest", "puji")
DRAWING = _kw("নিজের জন্য", "বাসার জন্য", "বাসায় নিলাম", "ব্যক্তিগত", "উত্তোলন", "personal", "drawing", "nijer jonno")
OTHER_INCOME = _kw("কমিশন পেলাম", "সুদ পেলাম", "interest received", "commission received", "অন্যান্য আয়")
WITHDRAW = _kw("তুললাম", "তুলেছি", "উঠালাম", "ক্যাশ আউট", "cash out", "withdraw", "tullam")
DEPOSIT = _kw("জমা দিলাম", "জমা করলাম", "জমা দিয়েছি", "ক্যাশ ইন", "cash in", "deposit", "joma dilam")

CREDIT_MARKERS = _kw("বাকিতে", "বাকি রইল", "বাকি রাখল", "বাকি রাখলাম", "বাকি থাকল", "on credit", "baki te", "bakite",
                     "বাকিতে", "due রইল", "ধারে", "credit e")
SETTLEMENT = _kw("বাকি টাকা", "বাকির টাকা", "আগের বাকি", "বাকি পরিশোধ", "বাকি আদায়", "পাওনা", "পরিশোধ", "আদায়",
                 "due payment", "settle", "clear", "baki taka", "ager baki", "dena")
PAY_VERBS = _kw("দিলাম", "দিয়েছি", "দিছি", "পরিশোধ", "পাঠালাম", "paid", "pay", "dilam", "diyechi", "pathalam")
RECEIVE_VERBS = _kw("পেলাম", "পেয়েছি", "পাইছি", "আদায়", "দিয়ে গেছে", "দিয়ে গেল", "দিল", "received", "collected",
                    "got", "pelam", "peyechi", "দিয়েছে", "dise", "dilo")

EXPENSE_CATEGORIES = [  # order matters: more specific first
    ("transport", _kw("রিকশা", "ভ্যান ভাড়া", "গাড়ি ভাড়া", "ট্রাক", "পরিবহন", "কুরিয়ার", "transport", "truck", "rickshaw",
                       "courier", "delivery")),
    ("salary", _kw("বেতন", "মজুরি", "salary", "wage", "beton")),
    ("rent", _kw("ভাড়া", "rent", "vara", "bhara")),
    ("utilities", _kw("বিদ্যুৎ", "কারেন্ট বিল", "গ্যাস বিল", "পানির বিল", "electric", "current bill", "gas bill",
                       "water bill", "utility")),
    ("telecom", _kw("রিচার্জ", "ইন্টারনেট", "ওয়াইফাই", "মোবাইল বিল", "recharge", "internet", "wifi")),
    ("marketing", _kw("বিজ্ঞাপন", "বুস্ট", "পোস্টার", "marketing", "advert", "boost", "ads")),
    ("repairs", _kw("মেরামত", "সারাই", "repair", "fix")),
    ("charges", _kw("চার্জ", "ফি", "charge", "fee")),
    ("misc", _kw("খরচ", "expense", "khoroch", "বিল", "bill")),
]

METHODS = [  # order matters
    ("bkash", _kw("বিকাশ", "bkash", "bikash")),
    ("rocket", _kw("রকেট", "rocket")),
    ("nagad", _kw("nagad", "নগদ একাউন্ট", "নগদ অ্যাকাউন্ট", "নগদ অ্যাপ", "নগদে পাঠা", "নগদ নম্বর")),
    ("bank", _kw("ব্যাংক", "ব্যাঙ্ক", "চেক", "bank", "cheque", "check", "card", "কার্ড", "transfer")),
    ("cash", _kw("ক্যাশ", "নগদ", "হাতে", "cash", "nogod", "hate")),
]

DATE_WORDS = [(-2, _kw("পরশু", "porshu")), (-1, _kw("গতকাল", "কাল", "yesterday", "gotokal", "kal")),
              (0, _kw("আজকে", "আজ", "today", "aj", "ajke"))]

NOT_NAMES = set(_kw(
    "আগের", "মালের", "বিক্রির", "কেনার", "টাকার", "আজকে", "তাকে", "বাকির", "বিলের", "দোকানের", "মাসের", "বাসার",
    "সবজির", "চালের", "ভাড়ার", "বেতনের", "নিজের", "ব্যাংকের", "বিকাশের", "আমাকে", "ওকে", "এর", "কালকে", "সকালে",
    "রাতের", "দিনের", "হাজারের", "লাখের", "ক্যাশের", "কারেন্টের", "গ্যাসের", "পানির", "মোবাইলের", "দোকানে", "কাছে",
    "জন্য", "ধরে", "কে", "ের", "সবকে", "সবাইকে", "কাস্টমারকে", "কাস্টমারের",
))
NOT_STEMS = set(_kw("ব্যাংক", "বিকাশ", "নগদ", "রকেট", "ক্যাশ", "হাত", "দোকান", "বাজার", "থে", "কাস্টমার", "সাপ্লায়ার",
                     "মহাজন", "আজ", "কাল", "তা", "ও", "আমা", "সবাই", "এখান", "সেখান", "মাল", "বাসা", "নিজ", "ভাই"))
_BN_NAME = re.compile(nfc(r"(?<![\u0980-\u09FF])([ঀ-৿]{2,}?)(?:কে|ের|এর|র কাছে|র থেকে| থেকে| ভাইকে| ভাইয়ের| ভাই)(?=[\s,।]|$)"))
_EN_NAME = re.compile(r"\b(?:to|from)\s+([a-z][a-z]+)|\b([a-z][a-z]+)\s+(?:ke|er|theke|bhai)\b")
EN_STOP = {"bank", "cash", "bkash", "nagad", "rocket", "supplier", "customer", "the", "my", "shop", "ager", "mal", "today",
           "aj", "kal", "taka", "tk"}


def _has(text: str, words: list[str]) -> bool:
    return any(w in text for w in words)


def _first(text: str, table) -> str | None:
    for key, words in table:
        if _has(text, words):
            return key
    return None


def _date(text: str, today: date) -> date:
    toks = set(re.findall(r"[^\s,।]+", text))
    for offset, words in DATE_WORDS:
        if any(w in toks for w in words):
            return today + timedelta(days=offset)
    return today


def _party(text: str, known: list[str]) -> tuple[str | None, bool]:
    """Return (party name, is_known)."""
    for name in sorted(known, key=len, reverse=True):
        if nfc(name.lower()) in text:
            return name, True
    for m in _BN_NAME.finditer(text):
        stem = m.group(1)
        if m.group(0).endswith(nfc("দের")):
            continue  # plural (কর্মচারীদের), not a name
        if stem not in NOT_STEMS and stem not in NOT_NAMES and nfc(stem + "ের") not in NOT_NAMES and nfc(stem + "কে") not in NOT_NAMES:
            return stem, False
    for m in _EN_NAME.finditer(text):
        name = m.group(1) or m.group(2)
        if name not in EN_STOP:
            return name.title(), False
    return None, False


ALL_KEYWORDS = [w for group in (SALE, PURCHASE, CAPITAL, DRAWING, CREDIT_MARKERS, SETTLEMENT, PAY_VERBS, RECEIVE_VERBS)
                for w in group] + [w for _, ws in METHODS + EXPENSE_CATEGORIES for w in ws]


def _leading_name(text: str) -> str | None:
    """Bangla puts the subject first: "সুমন আগের বাকি দিয়েছে" -> সুমন."""
    first = re.match(r"\s*([\u0980-\u09FF]{2,})(?=\s)", text)
    if not first:
        return None
    w = first.group(1)
    if w in NOT_STEMS or w in NOT_NAMES or any(w == k or w.startswith(k) for k in ALL_KEYWORDS) \
            or any(w in ws for _, ws in DATE_WORDS) or main_amount(w) is not None:
        return None
    return w


def parse(text: str, today: date, known_parties: list[str] = ()) -> ParsedDraft:
    t = nfc(text.lower())
    amount = main_amount(text)
    method = _first(t, METHODS)
    party, party_known = _party(t, list(known_parties))
    credit = _has(t, CREDIT_MARKERS)
    # "বাকি" without a credit marker (বাকিতে, বাকি রইল) means an old due is being settled.
    settle = _has(t, SETTLEMENT) or (not credit and _has(t, _kw("বাকি", "baki", "due")))
    pays, gets = _has(t, PAY_VERBS), _has(t, RECEIVE_VERBS)
    notes: list[str] = []

    category = None
    if _has(t, CAPITAL):
        typ, source, dest = "capital", None, None
    elif _has(t, WITHDRAW) and method in ("bank", "bkash", "nagad", "rocket", None):
        typ, source, dest = "transfer", method or "bank", "cash"
    elif _has(t, DEPOSIT) and method in ("bank", "bkash", "nagad", "rocket"):
        typ, source, dest = "transfer", "cash", method
    else:
        source = dest = None
        if settle and pays and not _has(t, SALE):
            typ = "payment"
        elif settle and gets and not _has(t, PURCHASE):
            typ = "receipt"
        elif _has(t, DRAWING):
            typ = "drawing"
        elif _has(t, OTHER_INCOME):
            typ = "other_income"
        elif _has(t, SALE):
            typ = "sale"
        elif _has(t, PURCHASE):
            typ = "purchase"
        else:
            category = _first(t, EXPENSE_CATEGORIES)
            typ = "expense" if category else "unknown"
    if typ == "receipt" and not party:
        party = _leading_name(t)
    if typ in ("sale", "purchase", "expense") and credit:
        method = "credit"

    confidence = 0.9
    if typ == "unknown":
        confidence = 0.2
    if amount is None:
        confidence -= 0.2
    if party and not party_known:
        confidence -= 0.1
        notes.append(f"নতুন পার্টি: {party}")
    if typ == "expense" and category == "misc":
        confidence -= 0.15

    return ParsedDraft(
        transaction_type=typ,
        amount=amount,
        entry_date=_date(t, today),
        payment_method=source if typ == "transfer" else method,
        transfer_to=dest,
        party=party if typ != "transfer" else None,
        expense_category=category,
        description=text.strip(),
        confidence=round(max(confidence, 0.05), 2),
        notes=notes,
    )
