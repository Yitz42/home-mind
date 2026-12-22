"""Search with the house's own logs in the store: the notes a person told it are found as if the logs weren't there,
house questions get the newest line of the right thing, the in-memory index of the notes stays true to the database,
and a restart doesn't file the house again. No Home Assistant needed.

  python tests/test_house_noise.py
"""
import os
import random
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import mind  # noqa: E402
from homemind.home import Home  # noqa: E402
from homemind.store import LOG_SOURCES, Store  # noqa: E402

ok = bad = 0


def check(name, cond, got=None):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  got {got!r}"))


t = {"now": time.time() - 40 * 86400}
st = Store(os.path.join(tempfile.mkdtemp(), "mind.db"), clock=lambda: t["now"])
told = {}
for k, text in {"battery": "The delta classic battery is in the hall closet.", "ipad": "I borrowed the iPad from the library until March.",
                "sensor": "I'm going to put a second humidity sensor in the closet.", "rate": "Exams make my resting heart rate go up.",
                "scope0": "Stashed the telescope in the hall closet."}.items():
    told[k] = st.remember(text=text)["id"]


def line(eid, name, state, shelf="home/readings", unit=""):
    return st.remember(text=f"Mon Dec 7 2026 9:05 PM: {name}: {state}{unit}.", title=f"{name}: {state}{unit}", kind="fact",
                       shelf=shelf, tags=["home", eid.split(".")[0]], source="home",
                       meta={"series": "home:" + eid, "entity_id": eid, "state": str(state)})["id"]


rng = random.Random(3)
last = {}
for i in range(300):
    t["now"] += 40 * 86400 / 320
    for eid, name, unit in (("sensor.ipad", "Yitz's iPad Battery Level", " %"), ("sensor.phone", "Yitz's iPhone Battery Level", " %"),
                            ("sensor.hum", "Bedroom Humidity", " %"), ("sensor.hr", "Watch Resting Heart Rate", " bpm"),
                            ("sensor.sh", "Space Heater Power", " W")):
        last[eid] = line(eid, name, rng.randint(20, 90), unit=unit)
    if i % 10 == 0:
        last["cover"] = line("cover.garage_door", "Garage Door", "open" if i % 20 else "closed", "home/devices")
        if i % 20:
            last["open"] = last["cover"]
last["heater"] = line("climate.space_heater", "Space Heater", "heat", "home/devices")
told["scope"] = st.remember(text="Moved the telescope, now it is in the office cabinet.")["id"]

ids = lambda q, k=8: [h["id"] for h in mind.lookup(st, q, k, extras=False, touch=False)]
logs = lambda q: [h for h in mind.lookup(st, q, 8, extras=False, touch=False) if h["source"] in LOG_SOURCES]
for q, k in (("where is my delta classic battery", "battery"), ("who does the iPad belong to?", "ipad"),
             ("where did I want to add a humidity sensor?", "sensor"), ("what makes my resting heart rate go up?", "rate")):
    check(f"told: {q}", ids(q)[:1] == [told[k]], ids(q))
check("where is ...: no wall of battery readings", len(logs("where is my delta classic battery")) <= 2)
check("where is ... never told: the space heater isn't an answer", not logs("where is my space blanket"))
check("a note that says it moved goes before the old place", ids("where is my telescope")[:2] == [told["scope"], told["scope0"]],
      ids("where is my telescope"))
check("house: the newest reading", ids("what is the bedroom humidity?")[0] == last["sensor.hum"])
check("house: the newest time it was open", ids("when was the garage door last opened?")[0] == last["open"])
check("house: a thing beside its chatty sensor is found", last["heater"] in ids("is the space heater on?"))

# the index in memory: the same as one built fresh, after edits, moves, seals, purges and new notes
st.set_status(told["rate"], "archived")
st.revise(told["battery"], body="The delta classic battery is in the trunk.")
gone = st.remember(text="The plover box is behind the couch.")["id"]
ids("plover box")
st.purge([gone])
st.remember(text="The wombat key hangs by the back door.")
st.db.execute("UPDATE items SET title='iPad', body='The iPad goes back in April.' WHERE id=?", (told["ipad"],))
st.db.commit()
words_ = "plover wombat trunk closet battery ipad borrowed april humidity telescope heart".split()
now = {w: [r[0] for r in st.db.execute("SELECT rowid FROM notes_fts WHERE notes_fts MATCH ? ORDER BY 1", (w,))] for w in words_}
fresh = Store(st.path, clock=st.clock)
fresh.recall("battery", touch=False)
new = {w: [r[0] for r in fresh.db.execute("SELECT rowid FROM notes_fts WHERE notes_fts MATCH ? ORDER BY 1", (w,))] for w in words_}
check("the notes index stays true to the notes", now == new and not now["plover"] and not now["borrowed"] and now["wombat"], (now, new))
check("nothing new in the database file", not fresh.db.execute("SELECT 1 FROM main.sqlite_master WHERE name LIKE '%notes_fts%'").fetchone())
fresh._notes_fts = False
check("without the index: one search, as before", bool(fresh.recall("delta battery", touch=False)))
lone = Store(":memory:")
lone.remember(text="The kayak is in the garage.")
check("no logs: no second index", lone.recall("kayak") and lone._notes_fts is None)


# a restart carries on from what is filed
class HA:
    pass


def home(states):
    h = Home(s2, HA())
    h.catalog = {e: dict(kind="device" if e[:5] != "senso" else "reading", name=n, domain=e.split(".")[0], state=v, unit=u,
                         attrs=a, ctx={}) for e, n, v, u, a in states}
    return h


s2 = Store(":memory:", clock=lambda: t["now"])
A = [("light.desk", "Desk Lamp", "on", "", {}), ("climate.heater", "Heater", "heat", "", {"temperature": 68}),
     ("sensor.hum", "Bedroom Humidity", "41", "%", {})]
count = lambda: s2.db.execute("SELECT COUNT(*) FROM items").fetchone()[0]
t["now"] = time.time() - 2 * 86400
check("first start: everything once", home(A).log_changes(first=True) == 3 and count() == 3)
t["now"] = time.time()
check("a restart two days on, nothing changed: nothing filed", home(A).log_changes(first=True) == 0, count())
A[0] = ("light.desk", "Desk Lamp", "off", "", {})
check("a change while it was down is filed", home(A).log_changes(first=True) == 1)
A[0] = ("light.desk", "Desk Lamp", "on", "", {})
check("... also the second time that day", home(A).log_changes(first=True) == 1)

print(f"{ok} ok, {bad} failed")
sys.exit(bool(bad))
