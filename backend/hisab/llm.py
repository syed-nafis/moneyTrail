"""LLM parser: used when the rule parser is unsure. Returns the same ParsedDraft shape.

The model only classifies and extracts fields. It never chooses account IDs or
journal lines; vouchers.template_lines does that deterministically.
"""
import logging
import os
from datetime import date
from decimal import Decimal
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

from .coa import EXPENSE_CATEGORIES
from .vouchers import ParsedDraft

log = logging.getLogger(__name__)

MODEL = os.environ.get("HISAB_LLM_MODEL", "claude-opus-5-5")

SYSTEM = f"""You read short notes from Bangladeshi shop owners about money that moved in their business.
Notes are in Bangla, Banglish (Bangla in Latin letters) or English, often from speech-to-text, so expect typos.

Extract one transaction. Rules:
- transaction_type:
  sale = goods/services sold; purchase = stock/goods bought for resale;
  expense = running cost (rent, salary, bills, transport...); receipt = customer pays an old due (বাকি আদায়);
  payment = paying a supplier's old due; capital = owner puts money in; drawing = owner takes money out for personal use;
  other_income; transfer = money moved between cash, bank and mobile wallets; unknown if you cannot tell.
- amount in BDT as a number. হাজার=1,000, লাখ=100,000, কোটি=10,000,000, দেড়=1.5, আড়াই=2.5, সাড়ে X = X+0.5.
- payment_method: cash, bank, bkash, nagad, rocket, or credit (বাকি, not paid now). null if not said.
  "নগদ" usually means cash unless the note clearly means the Nagad wallet.
- For transfer, payment_method is where money left and transfer_to where it went.
- party: person or business name exactly as written (customer or supplier), null if none.
- expense_category one of: {", ".join(EXPENSE_CATEGORIES)}.
- days_ago: 0 for today/no date, 1 for yesterday (গতকাল), etc.
- Never guess missing facts; leave them null. confidence is your probability that all filled fields are right.
"""


class LLMDraft(BaseModel):
    transaction_type: Literal["sale", "purchase", "expense", "receipt", "payment", "capital", "drawing",
                              "other_income", "transfer", "unknown"]
    amount: float | None
    payment_method: Literal["cash", "bank", "bkash", "nagad", "rocket", "credit"] | None
    transfer_to: Literal["cash", "bank", "bkash", "nagad", "rocket"] | None
    party: str | None
    expense_category: str | None
    days_ago: int = Field(ge=0, le=60)
    confidence: float = Field(ge=0, le=1)


def enabled() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")) \
        and os.environ.get("HISAB_LLM", "on") != "off"


def parse(text: str, today: date, known_parties: list[str] = ()) -> ParsedDraft | None:
    """Return a draft, or None if the call fails or is refused (caller keeps the rule result)."""
    from datetime import timedelta
    client = anthropic.Anthropic()
    parties = ", ".join(known_parties[:200]) or "(none yet)"
    try:
        resp = client.messages.parse(
            model=MODEL,
            max_tokens=2000,
            system=SYSTEM,
            messages=[{"role": "user", "content": f"Known parties of this business: {parties}\n\nNote: {text}"}],
            output_format=LLMDraft,
        )
    except anthropic.APIError as e:
        log.warning("LLM parse failed: %s", e)
        return None
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        log.warning("LLM parse returned no output (stop_reason=%s)", resp.stop_reason)
        return None
    out: LLMDraft = resp.parsed_output
    amount = Decimal(str(round(out.amount, 2))) if out.amount else None
    return ParsedDraft(
        transaction_type=out.transaction_type,
        amount=amount,
        entry_date=today - timedelta(days=out.days_ago),
        payment_method=out.payment_method,
        transfer_to=out.transfer_to,
        party=out.party,
        expense_category=out.expense_category,
        description=text.strip(),
        confidence=round(out.confidence, 2),
    )
