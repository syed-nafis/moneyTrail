"""Find money amounts in Bangla, Banglish and English text.

Handles Bangla digits, Indian grouping (12,34,567), number words 1–99,
multipliers (শো/হাজার/লাখ/কোটি, hundred/thousand/lakh/crore, k) and
fractions (সাড়ে, দেড়, আড়াই, সোয়া, পৌনে).
"""
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_BN_1_99 = nfc("""
এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ
এগারো বারো তেরো চোদ্দ পনেরো ষোলো সতেরো আঠারো উনিশ বিশ
একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আটাশ উনত্রিশ ত্রিশ
একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ উনচল্লিশ চল্লিশ
একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ উনপঞ্চাশ পঞ্চাশ
একান্ন বায়ান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন উনষাট ষাট
একষট্টি বাষট্টি তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি উনসত্তর সত্তর
একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর উনআশি আশি
একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি আটাশি উননব্বই নব্বই
একানব্বই বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই
""").split()

WORDS: dict[str, Decimal] = {w: Decimal(i) for i, w in enumerate(_BN_1_99, start=1)}
WORDS.update({nfc(k): Decimal(v) for k, v in {
    "দু": 2, "চৌদ্দ": 14, "এগার": 11, "তের": 13, "পনের": 15, "ষোল": 16, "সতের": 17, "আঠার": 18,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "ek": 1, "dui": 2, "tin": 3, "char": 4, "pach": 5, "panch": 5, "choy": 6, "sat": 7, "dosh": 10,
    "twenty": 20, "fifty": 50,
}.items()})

# Fraction words that stand alone as a number.
FRACTION_NUMBERS = {nfc("দেড়"): Decimal("1.5"), nfc("আড়াই"): Decimal("2.5"), "der": Decimal("1.5"), "arai": Decimal("2.5")}
# Fraction words that modify the next number.
FRACTION_PREFIX = {nfc("সাড়ে"): Decimal("0.5"), "sare": Decimal("0.5"), "share": Decimal("0.5"),
                   nfc("সোয়া"): Decimal("0.25"), "soya": Decimal("0.25"),
                   nfc("পৌনে"): Decimal("-0.25"), "poune": Decimal("-0.25")}

MULTIPLIERS = [  # matched by prefix so suffixed forms (হাজারের, লাখ্টাকা) still work
    (nfc("শত"), 100), (nfc("শো"), 100), (nfc("শ"), 100), ("hundred", 100), ("sho", 100), ("shoto", 100),
    (nfc("হাজার"), 1000), ("hajar", 1000), ("hazar", 1000), ("thousand", 1000), ("k", 1000),
    (nfc("লাখ"), 100_000), (nfc("লক্ষ"), 100_000), ("lakh", 100_000), ("lac", 100_000), ("lak", 100_000),
    (nfc("কোটি"), 10_000_000), ("koti", 10_000_000), ("crore", 10_000_000), ("cr", 10_000_000),
    ("million", 1_000_000),
]
_EXACT_ONLY = {"k", "cr", "lak", "lac", nfc("শ"), "sho"}

TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[^\s\d.,!?।:;()\-/৳]+")


@dataclass
class Amount:
    value: Decimal
    start: int
    end: int


def _multiplier(tok: str) -> int | None:
    for word, m in MULTIPLIERS:
        if tok == word or (word not in _EXACT_ONLY and tok.startswith(word)):
            return m
    return None


def _number_word(tok: str) -> Decimal | None:
    if tok in WORDS:
        return WORDS[tok]
    if tok in FRACTION_NUMBERS:
        return FRACTION_NUMBERS[tok]
    # Compound like পাঁচশো / দুশো / তিনশ
    for suffix in (nfc("শো"), nfc("শত"), nfc("শ")):
        if tok.endswith(suffix) and tok[: -len(suffix)] in WORDS:
            return WORDS[tok[: -len(suffix)]] * 100
    return None


def _digits(tok: str) -> Decimal | None:
    if not tok[0].isdigit():
        return None
    if len(tok) >= 10 and tok.startswith("0"):
        return None  # phone number, not money
    if "," in tok:
        return Decimal(tok.replace(",", ""))
    return Decimal(tok)


def prep(text: str) -> str:
    """The normalized text that Amount.start/end index into."""
    s = nfc(text).translate(BN_DIGITS).lower()
    # split glued forms: 25k, ২৫হাজার, 500tk
    return re.sub(r"(\d)([^\d\s.,])", r"\1 \2", s)


def find_amounts(text: str) -> list[Amount]:
    """Return every money-like amount in order of appearance."""
    s = prep(text)
    toks = [(m.group(), m.start(), m.end()) for m in TOKEN.finditer(s)]
    out: list[Amount] = []
    total = current = None
    start = end = 0
    frac = Decimal(0)

    def flush():
        nonlocal total, current, frac
        if total is not None or current is not None:
            out.append(Amount((total or 0) + (current or 0), start, end))
        total = current = None
        frac = Decimal(0)

    for tok, a, b in toks:
        if tok in FRACTION_PREFIX:
            flush()
            frac = FRACTION_PREFIX[tok]
            start = a
            continue
        n = _digits(tok)
        if n is None:
            n = _number_word(tok)
        if n is not None:
            if current is not None and total is None and current >= 100 and n < 100 and not frac:
                current += n          # "পাঁচশো পঞ্চাশ" -> 550
            elif current is not None:
                flush()
                current = n
                start = a
            else:
                if total is None:
                    start = start if frac else a
                current = n + frac
                frac = Decimal(0)
            end = b
            continue
        m = _multiplier(tok)
        if m is not None and (current is not None or total is not None):
            if m == 100:
                current = (current or Decimal(1)) * m
            else:
                if total is not None and current is None:
                    # "২ লাখ হাজার" is not meaningful; treat as end of number
                    flush()
                    continue
                total = (total or 0) + (current or Decimal(1)) * m
                current = None
            end = b
            continue
        flush()
    flush()
    return [Amount(x.value.quantize(Decimal("0.01")), x.start, x.end) for x in out if x.value > 0]


def main_amount(text: str) -> Decimal | None:
    """The amount a transaction is most likely about: the largest one mentioned."""
    found = find_amounts(text)
    return max((a.value for a in found), default=None)
