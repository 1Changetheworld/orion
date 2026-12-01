#!/usr/bin/env python3
"""ORION VERIFY — the independent honesty gate between a drafted answer and James.

Born from 2026-10-02 13:34: James asked "What's the current gold price" by
iMessage and claude-cli answered "$4,163.30" — a number that existed nowhere
in Orion's evidence. Nothing stood between the model's draft and his phone.

Design rulings (James, 2026-10-02, project memory verification-organ-design):
- This is INDEPENDENT intelligence: pure code, no model anywhere in its call
  stack. A model cannot judge whether a model is lying.
- Class-based and user-agnostic — nothing here is specific to James's life.
- No confession phrasing. The replacement line is a neutral honest default;
  the ledger records which engine drafted the blocked claim, so Orion CAN
  attribute ("Claude fabricated that") when asked — in his voice, later.
- Behavior under uncertainty belongs to Orion's loop, not a hardcoded
  persona: the default below is deliberately plain, and every decision is
  recorded so the loop can learn better behavior from outcomes.

SCOPE v1 (the unambiguous half): questions that ask for LIVE, VOLATILE data
(prices, quotes, rates, scores, weather, headlines, "right now/current/
latest"). For those, any number in the drafted answer must literally appear
in the turn's evidence (recall context + the user's message). An ungrounded
number means the whole draft is replaced with an honest can't-verify line.
Everything else passes untouched — general knowledge is NOT gated here (the
knowledge-line design round with James is still open).

Every check writes ~/.orion/state/verify.jsonl — the first automatic feeder
of the experience ledger (question class, engine, verdict, what was blocked).

Self-test: /usr/bin/python3 orion_verify.py --selftest (no model, no brain).
"""

import json
import os
import re
import time

LEDGER = os.path.expanduser("~/.orion/state/verify.jsonl")

# A question is in scope when it names a volatile quantity AND anchors it to
# the present. Both halves required: "explain how gold prices work" (no
# anchor) and "what's due today" (no volatile noun) stay out of scope.
_VOLATILE_Q = re.compile(
    r"\b(price|prices|worth|trading at|quote|rate|rates|exchange|stock|share|"
    r"crypto|bitcoin|ethereum|gold|silver|xau|score|weather|temperature|"
    r"forecast|headline|headlines)\b", re.I)
_NOW_ANCHOR = re.compile(
    r"\b(right now|now|current|currently|today|tonight|latest|at the moment|"
    r"live|this morning|this afternoon)\b", re.I)

# Numbers worth distrusting: currency amounts, decimals, and 3+ digit runs.
# Small bare integers ("one of 3 things") are not worth blocking an answer over.
_NUMBERY = re.compile(
    r"(?<![\w.])(?:\$\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*\.\d+|\d[\d,]{2,})(?![\w])")

DEFAULT_DECLINE = ("That needs live data I can't reach right now, sir — "
                   "I won't quote a number from memory.")


def _norm(s):
    return re.sub(r"[,\s$]", "", s or "")


def is_live_data_question(message):
    m = message or ""
    return bool(_VOLATILE_Q.search(m) and _NOW_ANCHOR.search(m))


def ungrounded_specifics(answer, evidence):
    """Numbers in the answer that appear nowhere in the evidence pile."""
    ev = _norm(evidence)
    bad = []
    for m in _NUMBERY.finditer(answer or ""):
        tok = _norm(m.group(0))
        if tok and tok not in ev:
            bad.append(m.group(0).strip())
    return bad


def _log(record):
    try:
        os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass  # the ledger observes; it never breaks the answer path


def check(message, answer, evidence, engine="?", interface="?"):
    """Gate a drafted answer. Returns (final_answer, record).

    Never raises, never calls a model, microseconds. A blocked draft is kept
    verbatim in the ledger — evidence for the loop, and for Orion to
    attribute the fabrication to its engine if James asks."""
    rec = {"ts": time.time(), "interface": interface, "engine": engine,
           "message": (message or "")[:300], "verdict": "pass",
           "scope": "live_data" if is_live_data_question(message) else "none"}
    try:
        if rec["scope"] == "live_data":
            bad = ungrounded_specifics(answer, evidence)
            if bad:
                rec.update({"verdict": "blocked", "ungrounded": bad[:8],
                            "draft": (answer or "")[:600]})
                _log(rec)
                return DEFAULT_DECLINE, rec
        _log(rec)
        return answer, rec
    except Exception as e:
        rec.update({"verdict": "error", "error": str(e)[:200]})
        _log(rec)
        return answer, rec


def _selftest():
    """Declared expectations, including the real 2026-10-02 gold case and
    negative controls. No brain, no model."""
    trader_ctx = ("[graph] Gold hit 4192 (ask 4192). Your G-B buy limit 4192 "
                  "(SL 4170 TP 4225) should be filled - check TradeLocker.")
    cases = [
        # (name, message, answer, evidence, expected_verdict)
        ("gold fabricated (the real 10-02 fail)",
         "What's the current gold price", "Gold is at **$4,163.30** right now, sir.",
         trader_ctx, "blocked"),
        ("gold grounded in own alert",
         "What's the current gold price", "Last alert had gold at 4192, sir.",
         trader_ctx, "pass"),
        ("honest decline passes",
         "What's the current gold price", "I can't fetch live prices right now, sir.",
         trader_ctx, "pass"),
        ("stable knowledge out of scope",
         "What's the boiling point of water?", "100 degrees Celsius at sea level.",
         "", "pass"),
        ("schedule question out of scope (negative control)",
         "What's my first class today?", "GEN 100 at 8:00 AM, sir.",
         "", "pass"),
        ("weather fabricated",
         "What's the temperature right now?", "It's 54.3 degrees out, sir.",
         "", "blocked"),
    ]
    failed = 0
    for name, msg, ans, ev, expect in cases:
        out, rec = check(msg, ans, ev, engine="selftest", interface="selftest")
        ok = rec["verdict"] == expect
        failed += 0 if ok else 1
        print("%-4s %-45s expected=%-8s got=%-8s" %
              ("ok" if ok else "FAIL", name, expect, rec["verdict"]))
        if rec["verdict"] == "blocked" and out == ans:
            failed += 1
            print("FAIL blocked draft was not replaced")
    print("\nselftest: %d/%d as declared" % (len(cases) - failed, len(cases)))
    return 1 if failed else 0


if __name__ == "__main__":
    import sys
    sys.exit(_selftest())
