"""Parser evaluation against a gold set. No database needed.

    python -m hisab.eval                      # rule parser only
    python -m hisab.eval anthropic gemini     # compare providers (needs their API keys; costs money)
    python -m hisab.eval gemini --model gemini-2.5-flash-lite -v

Each gold case is a note and the journal entries it must produce, as net amounts per account
role (debit positive, credit negative), or "ask" when the right behaviour is to ask a question
(or demand confirmation) instead of drafting. A case passes only if every entry matches exactly.
Prints accuracy, tokens, latency and estimated cost per call for each provider.
"""
import json
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import ai, rules
from .ai import extract
from .capture import _flag_multiple_amounts
from .numbers import nfc
from .vouchers import ParsedDraft, complete

GOLD = Path(__file__).resolve().parents[1] / "evals" / "gold.jsonl"


def net_lines(d: ParsedDraft) -> dict:
    """{(role, party): debit - credit}; the party only matters on receivable/payable/loan lines."""
    out: dict = defaultdict(Decimal)
    for l in d.lines:
        out[(l.role, nfc(l.party.lower()) if l.party else None)] += l.debit - l.credit
    return {k: v for k, v in out.items() if v}


def expected_entry(lines: list) -> dict:
    return {(role, nfc(party.lower()) if party else None): Decimal(str(amount)) for role, amount, party in lines}


def grade(expect, drafts: list[ParsedDraft]) -> tuple[bool, str]:
    asks = [d for d in drafts if d.missing or any(f.level == "block" for f in d.flags)]
    if expect == "ask":
        ok = not drafts or bool(asks)
        return ok, "asked" if ok else "drafted an entry instead of asking: " + "; ".join(d.summary for d in drafts)
    if asks:
        return False, "asked instead of drafting: " + "; ".join(",".join(d.missing) or d.flags[0].code for d in asks)
    want = [expected_entry(e) for e in expect]
    got = [net_lines(d) for d in drafts]
    if len(got) != len(want):
        return False, f"{len(got)} transaction(s) drafted, expected {len(want)}"
    left = list(got)
    for w in want:
        if w not in left:
            show = lambda e: ", ".join(f"{r}{'/' + p if p else ''} {v:+}" for (r, p), v in sorted(e.items(), key=str))
            return False, f"missing entry [{show(w)}]; drafted " + " | ".join(f"[{show(g)}]" for g in got)
        left.remove(w)
    return True, "exact"


def run_rules(case: dict, today: date) -> tuple[list[ParsedDraft], None]:
    d = rules.parse(case["text"], today, case["known_parties"])
    if f := _flag_multiple_amounts(case["text"], d):
        d.flags.append(f)
    return [complete(d)], None


def run_llm(client, case: dict, today: date):
    result, drafts, _ = extract.run(client, case["text"], [], today, case["known_parties"])
    return [complete(d) for d in drafts], result


def evaluate(provider: str, cases: list[dict], model: str | None = None, verbose: bool = False) -> dict | None:
    client = None
    if provider != "rules":
        client = ai.llm(provider)
        if client is None:
            print(f"{provider}: not configured (set its API key and HISAB_LLM=on); skipped")
            return None
        if model:
            client.model = model
    name = "rules" if client is None else f"{client.provider}:{client.model}"
    passed, failures, calls, tokens_in, tokens_out, ms, cost, priced = 0, [], 0, 0, 0, 0, Decimal(0), True
    for case in cases:
        today = date.fromisoformat(case["today"])
        drafts, result = run_rules(case, today) if client is None else run_llm(client, case, today)
        if result is not None:
            calls += 1
            tokens_in += result.input_tokens or 0
            tokens_out += result.output_tokens or 0
            ms += result.ms
            # The Claude Code CLI runs on a subscription; price it as the same model on the API would cost.
            priced_as = "anthropic" if result.provider == "claude-code" else result.provider
            c = ai.cost_usd(priced_as, result.model, result.input_tokens, result.output_tokens)
            priced = priced and c is not None
            cost += c or 0
        ok, why = (False, f"call failed: {result.error}") if result is not None and not result.ok else grade(case["expect"], drafts)
        passed += ok
        if not ok:
            failures.append((case["id"], why))
        if verbose:
            print(f"  {'PASS' if ok else 'FAIL'} {case['id']}: {why}")
    print(f"{name}: {passed}/{len(cases)} correct ({passed * 100 // len(cases)}%)", end="")
    if calls:
        price = f"${cost / calls:.5f}/call, ${cost:.4f} total" if priced else "price unknown for this model"
        if priced and client.provider == "claude-code":
            price += " (API price of this model; paid by your subscription)"
        print(f" | {tokens_in // calls} in + {tokens_out // calls} out tokens/call | {ms // calls} ms/call | {price}", end="")
    print()
    if not verbose:
        for cid, why in failures:
            print(f"  FAIL {cid}: {why}")
    return {"provider": name, "passed": passed, "total": len(cases), "failures": failures,
            "cost_per_call": (cost / calls) if calls and priced else None}


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("-")]
    model = None
    if "--model" in argv:
        model = argv[argv.index("--model") + 1]
        args.remove(model)
    cases = [json.loads(line) for line in GOLD.read_text().splitlines() if line.strip()]
    unreviewed = sum(1 for c in cases if not c.get("reviewed_by_accountant"))
    print(f"{len(cases)} gold cases ({unreviewed} not yet reviewed by an accountant)")
    for provider in args or ["rules"]:
        evaluate(provider, cases, model, verbose="-v" in argv)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
