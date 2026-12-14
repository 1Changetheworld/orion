#!/usr/bin/env python3
"""ORION COMMITMENTS — promises that outlive every session.

Born from a confirmed failure: on 2026-10-02 James asked for an Oct 7 XAU/USD
reminder over iMessage. The model answered "reminder set" and honestly warned
the timer lived only as long as that Claude session. Oct 7 came; nothing
fired. A promise made to James died silently with a process.

Design law here: a commitment is MEMORY, not conversation.
- Stored durably in ~/.orion/commitments/ (atomic state file + append-only
  audit log), owned by the brain, not by any model or session.
- Fired by a dumb 60-second launchd tick (com.orion.commitments) with ZERO
  model calls — Claude logged out, every window closed, COMMAND rebooted
  mid-wait: the reminder still fires on the next tick after due (late ones
  fire with a lateness note instead of being dropped).
- Delivery is CONFIRMED, not hoped: channels.imessage_send.send_imessage
  returns a real bool; only success marks a commitment delivered. Failures
  retry every tick and are surfaced after repeated failure (silent failures
  are unacceptable — standing rule).
- Intake is deterministic: "remind me ..." is a WRITE of durable state, so it
  is answered natively with the resolved absolute time echoed back ("the
  confirmation is the receipt"). A time the parser can't resolve falls
  through to the normal fuel path and is logged as a miss, so the gap is
  visible instead of invisible.

CLI:
  orion_commitments.py list
  orion_commitments.py add "in 2 minutes" "test the store"
  orion_commitments.py --tick [--dry]
  orion_commitments.py --selftest   (no sends, no brain)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta

HOME = os.path.expanduser(os.environ.get("ORION_BRAIN_DIR") or "~/.orion")
DIR = os.path.join(HOME, "commitments")
STATE = os.path.join(DIR, "commitments.json")
LOG = os.path.join(DIR, "log.jsonl")
DEFAULT_RECIPIENT = os.environ.get("ORION_IMESSAGE_RECIPIENT", "+12703003122")
FAIL_SURFACE_AFTER = 5  # consecutive failed delivery attempts before alarming

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday",
             "saturday", "sunday"]
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}
for _m, _i in list(_MONTHS.items()):
    _MONTHS[_m[:3]] = _i

_TIME_RX = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"


def _resolve_time(h, mm, mer, default_h=9):
    h = int(h) if h is not None else default_h
    mm = int(mm) if mm else 0
    mer = (mer or "").replace(".", "")
    if mer == "pm" and h < 12:
        h += 12
    elif mer == "am" and h == 12:
        h = 0
    elif not mer and h < 8:
        h += 12  # bare "at 6" almost always means evening; the echo shows it
    return h, mm


def parse_when(text, now=None):
    """Deterministic time parser. Returns (due_ts, matched_span) or None.
    Naive local time on purpose — the brain lives where James lives."""
    now = now or datetime.now()
    t = (text or "").lower()

    m = re.search(r"\bin\s+(\d+|a|an)\s+(minute|min|hour|hr|day|week)s?\b", t)
    if m:
        n = 1 if m.group(1) in ("a", "an") else int(m.group(1))
        unit = {"minute": 60, "min": 60, "hour": 3600, "hr": 3600,
                "day": 86400, "week": 604800}[m.group(2)]
        return (now + timedelta(seconds=n * unit)).timestamp(), m.span()

    m = re.search(r"\btomorrow\b(?:\s+(?:at\s+)?" + _TIME_RX + r")?", t)
    if m:
        h, mm = _resolve_time(m.group(1), m.group(2), m.group(3))
        due = (now + timedelta(days=1)).replace(hour=h, minute=mm, second=0,
                                                microsecond=0)
        return due.timestamp(), m.span()

    m = re.search(r"\btonight\b", t)
    if m:
        due = now.replace(hour=20, minute=0, second=0, microsecond=0)
        if due <= now:
            due = now + timedelta(hours=1)
        return due.timestamp(), m.span()

    # "on dec 17 (at 8pm)" / "december 17th"
    m = re.search(r"\b(?:on\s+)?(" + "|".join(sorted(_MONTHS, key=len,
                  reverse=True)) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b"
                  r"(?:\s+(?:at\s+)?" + _TIME_RX + r")?", t)
    if m:
        mon, day = _MONTHS[m.group(1)], int(m.group(2))
        h, mm = _resolve_time(m.group(3), m.group(4), m.group(5))
        try:
            due = now.replace(month=mon, day=day, hour=h, minute=mm,
                              second=0, microsecond=0)
        except ValueError:
            return None
        if due <= now:
            due = due.replace(year=due.year + 1)
        return due.timestamp(), m.span()

    # "on monday (at 9)" — next occurrence, never today
    m = re.search(r"\b(?:on\s+|next\s+)?(" + "|".join(_WEEKDAYS) + r")\b"
                  r"(?:\s+(?:at\s+)?" + _TIME_RX + r")?", t)
    if m:
        wd = _WEEKDAYS.index(m.group(1))
        h, mm = _resolve_time(m.group(2), m.group(3), m.group(4))
        ahead = (wd - now.weekday()) % 7 or 7
        due = (now + timedelta(days=ahead)).replace(hour=h, minute=mm,
                                                    second=0, microsecond=0)
        return due.timestamp(), m.span()

    # bare "at 9(:30)(pm)" — today, or tomorrow if already past
    m = re.search(r"\bat\s+" + _TIME_RX + r"\b", t)
    if m:
        h, mm = _resolve_time(m.group(1), m.group(2), m.group(3))
        due = now.replace(hour=h, minute=mm, second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        return due.timestamp(), m.span()

    return None


# ── store (atomic state + append-only audit) ─────────────────────────

def _load():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"next_id": 1, "items": []}


def _save(state):
    os.makedirs(DIR, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE)


def _audit(event, item):
    try:
        os.makedirs(DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "event": event,
                                **{k: item.get(k) for k in
                                   ("id", "text", "due_ts", "status",
                                    "source", "fails")}}) + "\n")
    except Exception:
        pass


def add(text, due_ts, source="cli", recipient=None):
    state = _load()
    item = {"id": state["next_id"], "text": text.strip(),
            "due_ts": float(due_ts), "status": "pending",
            "recipient": recipient or DEFAULT_RECIPIENT,
            "source": source, "created_ts": time.time(), "fails": 0}
    state["next_id"] += 1
    state["items"].append(item)
    _save(state)
    _audit("added", item)
    return item


def _fmt(ts):
    return datetime.fromtimestamp(ts).strftime("%A, %b %-d at %-I:%M %p") \
        if os.name != "nt" else datetime.fromtimestamp(ts).strftime("%A, %b %d at %I:%M %p")


# ── intake from conversation (deterministic, no model) ───────────────

_TRIGGER = re.compile(r"\bremind me\b(\s+(?:to|about|that|of))?", re.I)


def try_intake(message, interface="unknown"):
    """If the message is a parseable reminder request, store it and return
    the confirmation text. Otherwise return None (caller falls through to
    fuel) — and log the miss so unparsed reminders are visible."""
    msg = message or ""
    trig = _TRIGGER.search(msg)
    if not trig:
        return None
    when = parse_when(msg)
    if not when:
        _audit("unparsed", {"id": None, "text": msg[:200], "due_ts": None,
                            "status": "missed", "source": interface,
                            "fails": 0})
        return None
    due_ts, span = when
    # the task = message minus the trigger and the time phrase
    task = (msg[:span[0]] + " " + msg[span[1]:])
    task = _TRIGGER.sub(" ", task)
    task = re.sub(r"\s+", " ", task).strip(" .,!-") or msg.strip()
    item = add(task, due_ts, source=interface)
    return ("Reminder locked in, sir — \"%s\" — %s. "
            "This one lives in the brain, not a session: it fires even if "
            "every model and window is down." % (item["text"], _fmt(due_ts)))


# ── the tick: fire what is due, confirm delivery, retry failures ─────

def _send(recipient, text):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from channels.imessage_send import send_imessage
    return bool(send_imessage(recipient, text))


def tick(now=None, send_fn=None, dry=False):
    """Fire every due pending commitment. Zero model calls. Returns the list
    of (id, outcome) acted on."""
    now = now if now is not None else time.time()
    send_fn = send_fn or _send
    state = _load()
    acted = []
    changed = False
    for item in state["items"]:
        if item["status"] != "pending" or item["due_ts"] > now:
            continue
        late = now - item["due_ts"]
        note = (" (late by %dh%02dm — I was offline when it came due, "
                "but a promise still fires)" % (late // 3600, (late % 3600) // 60)
                ) if late > 180 else ""
        text = "Reminder, sir: %s%s" % (item["text"], note)
        if dry:
            acted.append((item["id"], "DRY would send: " + text[:80]))
            continue
        ok = False
        try:
            ok = send_fn(item["recipient"], text)
        except Exception:
            ok = False
        if ok:
            item["status"] = "delivered"
            item["delivered_ts"] = now
            acted.append((item["id"], "delivered"))
        else:
            item["fails"] = int(item.get("fails", 0)) + 1
            acted.append((item["id"], "send-failed (attempt %d)" % item["fails"]))
            if item["fails"] == FAIL_SURFACE_AFTER:
                try:
                    from orion_substrate import publish
                    publish("brain.health.alert", {
                        "service": "commitments", "kind": "delivery_failing",
                        "error": "commitment #%s undelivered after %d attempts"
                                 % (item["id"], item["fails"])})
                except Exception:
                    pass
        _audit(acted[-1][1].split(" ")[0], item)
        changed = True
    if changed and not dry:
        _save(state)
    return acted


# ── selftest: declared expectations, no sends, no brain ──────────────

def _selftest():
    now = datetime(2026, 12, 13, 18, 0, 0)
    ok = bad = 0

    def expect(name, got, want):
        nonlocal ok, bad
        good = got == want
        ok += good
        bad += not good
        print("%-4s %-38s got=%s want=%s" % ("ok" if good else "FAIL",
                                             name, got, want))

    p = parse_when("remind me in 2 minutes to test", now)
    expect("in 2 minutes", datetime.fromtimestamp(p[0]).strftime("%H:%M"), "18:02")
    p = parse_when("remind me tomorrow at 9am to call", now)
    expect("tomorrow 9am", datetime.fromtimestamp(p[0]).strftime("%d %H:%M"), "14 09:00")
    p = parse_when("remind me on december 17 at 8pm about the exam", now)
    expect("dec 17 8pm", datetime.fromtimestamp(p[0]).strftime("%m-%d %H:%M"), "12-17 20:00")
    p = parse_when("remind me friday to push", now)
    expect("next friday", datetime.fromtimestamp(p[0]).strftime("%a %H:%M"), "Fri 09:00")
    p = parse_when("remind me at 6 to eat", now)  # bare small hour -> evening, echoed
    expect("bare 'at 6' = 18:00 tomorrow-safe", datetime.fromtimestamp(p[0]).strftime("%H:%M"), "18:00")
    expect("unparseable returns None", parse_when("remind me when it feels right", now), None)
    expect("no trigger returns None (intake)", _TRIGGER.search("what time is it") is None, True)

    # tick logic with injected clock + send_fn (no real send, temp store)
    global STATE, LOG, DIR
    import tempfile
    DIR = tempfile.mkdtemp(prefix="orion-commit-test-")
    STATE = os.path.join(DIR, "commitments.json")
    LOG = os.path.join(DIR, "log.jsonl")
    sent = []
    it = add("test the store", now.timestamp() + 60, source="selftest")
    expect("not due yet -> no fire", tick(now=now.timestamp(), send_fn=lambda r, t: sent.append(t) or True), [])
    acted = tick(now=now.timestamp() + 120, send_fn=lambda r, t: sent.append(t) or True)
    expect("due fires once", [a[1] for a in acted], ["delivered"])
    expect("fires only once", tick(now=now.timestamp() + 180, send_fn=lambda r, t: True), [])
    it2 = add("late one", now.timestamp() - 7200, source="selftest")
    acted = tick(now=now.timestamp(), send_fn=lambda r, t: sent.append(t) or True)
    expect("overdue still fires", [a[1] for a in acted], ["delivered"])
    expect("late note attached", "late by 2h00m" in sent[-1], True)
    failing = add("flaky", now.timestamp() - 10, source="selftest")
    acted = tick(now=now.timestamp(), send_fn=lambda r, t: False)
    expect("failure retries, not dropped", acted[0][1].startswith("send-failed"), True)
    acted = tick(now=now.timestamp() + 60, send_fn=lambda r, t: True)
    expect("retry later succeeds", [a[1] for a in acted], ["delivered"])

    print("\nselftest: %d/%d as declared" % (ok, ok + bad))
    return 1 if bad else 0


def main():
    args = sys.argv[1:]
    if "--selftest" in args:
        sys.exit(_selftest())
    if "--tick" in args:
        for cid, outcome in tick(dry="--dry" in args):
            print("#%s %s" % (cid, outcome))
        return
    if args and args[0] == "list":
        for it in _load()["items"]:
            print("#%-3s %-10s %-19s %s" % (it["id"], it["status"],
                  datetime.fromtimestamp(it["due_ts"]).strftime("%Y-%m-%d %H:%M"),
                  it["text"][:70]))
        return
    if args and args[0] == "add" and len(args) >= 3:
        when = parse_when("in " + args[1] if args[1][0].isdigit() else args[1])
        if not when:
            print("could not parse time: %r" % args[1])
            sys.exit(1)
        it = add(args[2], when[0], source="cli")
        print("added #%s due %s" % (it["id"],
              datetime.fromtimestamp(it["due_ts"]).strftime("%Y-%m-%d %H:%M")))
        return
    print(__doc__)


if __name__ == "__main__":
    main()
