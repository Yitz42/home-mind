"""The night's record from the watch: the whole night, not an early look, and never an earlier night's (0.92).
Exits 1 if any check fails.

  python tests/test_sleep_record.py
"""
import asyncio
import os
import sys
import tempfile
import types
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind.pantry import Pantry  # noqa: E402
from homemind.patterns import E, Patterns  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(extra)[:200]}"))
    if not ok:
        FAILS.append(name)


def store():
    return Store(os.path.join(tempfile.mkdtemp(), "m.db"))


def row(points, key="sleep"):
    d = date.today() - timedelta(days=1)
    d0 = datetime.combine(d, datetime.min.time())
    hist = {E[key]: [{"entity_id": E[key], "state": str(v), "last_changed": (d0 + timedelta(hours=h)).astimezone().isoformat()} for h, v in points]}
    return Patterns(store(), None).build_day(d, hist)


# two messages from the watch, one up to date and one from its first look at 6:30
check("slept in: the whole night counts", row([(6.5, 5.7), (7, 6.2), (7.001, 5.7), (8.4, 7.6), (8.401, 5.7), (9.1, 7.5), (9.101, 5.7)])["sleep_h"] == 7.6)
check("one number: that one", row([(1, 0.0), (6.5, 5.4)])["sleep_h"] == 5.4)
check("a restart at 5 tells yesterday's 7.5 again: last night's 5.6 counts", row([(-15, 7.5), (5, 7.5), (6.5, 5.6)])["sleep_h"] == 5.6)
check("and with nothing new from the watch, the night is unknown", row([(-15, 7.5), (5, 7.5)])["sleep_h"] is None)
check("only a zero: unknown", row([(6.5, 0.0)])["sleep_h"] is None)


async def today(sleep, changed, synced):
    now = datetime.now().astimezone()

    async def state(e):
        if e == "input_number.steady_sleep_hours":
            return {"state": str(sleep), "last_changed": (now - timedelta(days=changed)).isoformat()}
        if e == "input_datetime.steady_last_sync":
            return None if synced is None else {"state": (now - timedelta(days=synced)).strftime("%Y-%m-%d %H:%M:%S")}
        return None
    p = Pantry(store(), types.SimpleNamespace(state=state), None, tempfile.mkdtemp())
    return (await p.today())["signals"]["sleep_hours"]

check("this morning's sleep is today's", asyncio.run(today(5.6, 0, 0)) == 5.6)
check("the day before yesterday's isn't", asyncio.run(today(5.6, 2, 0)) is None)
check("nor when Home Assistant restarted today and the watch hasn't been in touch", asyncio.run(today(5.6, 0, 2)) is None)
check("no sync helper: judged by its own time", asyncio.run(today(5.6, 0, None)) == 5.6)


async def questions():
    """The fog question over a month in which nobody answers, then one answer, then none again."""
    from homemind import patterns
    clock = {"now": datetime(2026, 11, 2, 12)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"].astimezone(tz) if tz else clock["now"]
    st = store()
    p = Patterns(st, None)
    sent = []

    async def ask(what):
        sent.append((clock["now"].day, what))

    async def missing():
        return {"fog": p._answer(clock["now"].date(), "fog") is None}
    p.ask, p._missing_today = ask, missing
    real, patterns.datetime = patterns.datetime, Clock
    try:
        for d in range(2, 30):
            for h in (12, 20):
                clock["now"] = datetime(2026, 11, d, h)
                if (d, h) == (17, 20):
                    st.remember(text="Brain fog 2/5.", title="Fog", shelf="body/fog", source="check-in", meta={"fog": 2.0}, at=clock["now"].timestamp())
                await p.checkin_tick()
    finally:
        patterns.datetime = real
    return sorted({d for d, _ in sent}), sent

days, sent = asyncio.run(questions())
check("asked three days, then once a week, and daily again after an answer", days == [2, 3, 4, 11, 18, 19, 20, 27] or days == [2, 3, 4, 11, 17, 18, 19, 20, 27], days)
print(f"\n{len(FAILS)} failed" if FAILS else "\nall ok")
sys.exit(1 if FAILS else 0)
