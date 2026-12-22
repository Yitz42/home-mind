"""The app doesn't stand still: the database check and the model files are read beside the loop, and a freeze is named.

  python tests/test_freeze.py
"""
import asyncio
import os
import sys
import tempfile
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import freeze, main as M, upkeep as U, wikisense as W  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


async def worst_gap(coro):
    """The longest the loop stood still while coro ran."""
    gaps, on = [0.0], [True]

    async def tick():
        while on[0]:
            t = time.monotonic()
            await asyncio.sleep(0.01)
            gaps.append(time.monotonic() - t - 0.01)
    tk = asyncio.create_task(tick())
    await asyncio.sleep(0.05)
    r = await coro
    on[0] = False
    await tk
    return max(gaps), r


d = tempfile.mkdtemp()
st = Store(os.path.join(d, "mind.db"))
st.remember("The shed key hangs by the door.", title="Shed key")

# ---- the check ----
check("the database check says ok, on a connection of its own", U._quick_check(st) == "ok")
bad = os.path.join(d, "bad.db")
with open(bad, "wb") as f:
    f.write(b"not a database" * 400)
app = types.SimpleNamespace(mind=types.SimpleNamespace(store=types.SimpleNamespace(
    path=bad, db=st.db, kv_get=lambda k: None, vault_key=None)))
check("a damaged file is still a problem", any("database" in p for p in U.check(app)["problems"]), U.check(app))

quick = U._quick_check
U._quick_check = lambda s: (time.sleep(0.6), quick(s))[1]           # a big file on a slow disk
told = []
fl = types.SimpleNamespace(apply=lambda ids=None: told.append(ids) or 0, matches=lambda *a: [],
                           matches_beside=lambda: (time.sleep(0.6), [])[1])       # the forget list, thousands of notes


async def nothing():
    pass
app = types.SimpleNamespace(mind=types.SimpleNamespace(store=st), forget=fl, ha=types.SimpleNamespace(
    retry_failed=nothing, available=False), models=None, store_check=None)
U.retest_if_swapped, keep = (lambda a: None), U.retest_if_swapped
gap, _ = asyncio.run(worst_gap(M.App._upkeep9(app, time.time(), {"check_night": time.time()})))
check("the check after a restart leaves the loop running", app.store_check["checks"]["database"] == "ok" and gap < 0.3 and
      told == [[]], (gap, told, app.store_check))
U._quick_check, U.retest_if_swapped = quick, keep

# ---- the forget list: only what can match is fingerprinted, and the same notes are found ----
st2 = Store(os.path.join(d, "forget.db"))
fl2 = U.ForgetList(st2, os.path.join(d, "f"))
ids = {}
for key, text, created in (("old", "The safe code is 4417-AB.", 100), ("new", "The safe code is 4417-AB again.", 900),
                           ("name", "Lunch with Omar Pell.", 100), ("other", "Water the plants.", 100)):
    x = st2.remember(text, title=key)
    ids[key] = x if isinstance(x, int) else x["id"]
    st2.db.execute("UPDATE items SET created=? WHERE id=?", (created, ids[key]))
fl2.record_notes([], values=["4417-AB"])
st2.db.execute("UPDATE forget_list SET ts=500")
st2.db.commit()
os.remove(fl2.file)
check("forget list: a value, in the note from before only", fl2.matches() == fl2.matches_beside() == [ids["old"]], fl2.matches())
st2.db.execute("INSERT INTO forget_list VALUES (?, 'name', 500)", (fl2.h("omar pell"),))
st2.db.commit()
check("forget list: a name too", fl2.matches() == fl2.matches_beside() == sorted([ids["old"], ids["name"]]), fl2.matches())

# ---- files read ahead ----
p = os.path.join(d, "weights")
with open(p, "wb") as f:
    f.write(os.urandom(5 << 20))
t = time.monotonic()
check("a file is read ahead whole", W.read_ahead(p) == 5 << 20)
n = [0]


def enough():
    n[0] += 1
    return n[0] > 2
check("... in pieces, and stops when told", W.read_ahead(p, stop=enough) == 2 << 20)


# ---- a freeze is named ----
def slow_step():
    time.sleep(1.2)


async def frozen():
    w = asyncio.create_task(freeze.watch(limit=0.5, every=0.1))
    await asyncio.sleep(0.4)
    before = len(freeze.RECENT)
    slow_step()
    await asyncio.sleep(0.4)
    w.cancel()
    return before, list(freeze.RECENT)
before, got = asyncio.run(frozen())
check("a running loop isn't called frozen", before == 0, got)
check("a freeze is noticed once, with how long", len(got) == 1 and 1.0 <= got[0]["seconds"] <= 2.0, got)


async def frozen_in_app():
    w = asyncio.create_task(freeze.watch(limit=0.4, every=0.1))
    await asyncio.sleep(0.3)
    W.read_ahead(p, chunk=5 << 20, rest=0, stop=lambda: time.sleep(0.5))
    await asyncio.sleep(0.4)
    w.cancel()
asyncio.run(frozen_in_app())
check("... and which step of the app it was in", "wikisense.py" in freeze.RECENT[-1]["where"] and "read_ahead" in freeze.RECENT[-1]["where"],
      freeze.RECENT[-1])

print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
