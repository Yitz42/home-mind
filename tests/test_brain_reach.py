"""0.75.0: what the brain can reach. Medicines, upkeep and trackers in the context; Files found by meaning and given to
Claude and Jeeves; the pantry only for food questions; one note per device series; nutrition from USDA."""
import os
import re
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import docs as D, reach  # noqa: E402
from homemind.store import Store  # noqa: E402
from homemind.meds import MedsHabits  # noqa: E402
from homemind.maintenance import Maintenance  # noqa: E402
from homemind.tracking import Tracking  # noqa: E402
from homemind.pantry import Pantry, pantry_asked  # noqa: E402
from homemind.mind import one_per_series, lookup  # noqa: E402
from homemind.knowledge import food_asked  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


CONCEPTS = [{"router", "internet", "modem", "wifi", "netgear", "box"}, {"reset", "restart", "scratch", "factory"},
            {"insurance", "policy", "fender", "bender", "accident", "auto", "progressive"}]


class FakeE5:
    """Words that mean the same thing share a dimension, like a real meaning model would put them close."""
    def embed(self, text):
        v = np.zeros(64, dtype=np.float32)
        for w in re.findall(r"[a-z]+", text.lower().split(": ", 1)[-1]):
            c = next((i for i, s in enumerate(CONCEPTS) if w in s), None)
            v[c if c is not None else 3 + hash(w) % 61] += 3.0 if c is not None else 0.3
        return v / (np.linalg.norm(v) or 1)


st = Store(os.path.join(tempfile.mkdtemp(), "m.db"))

# --- Files by meaning ----------------------------------------------------------------------------------------------
dc = D.Docs(st)
dc.add("Router manual.txt", b"Netgear R7000 manual.\n\nResetting: hold the Reset button on the back for 10 seconds "
                            b"until the power light blinks amber.\n")
dc.add("Car insurance.txt", b"Progressive auto policy.\nPolicy number: GX-4471-209.\nRenews on March 3, 2027.\n")
dc.add("Lasagna.txt", b"Bake at 375 for 45 minutes, covered with foil for the first half.\n")
check("no encoder: nothing indexed, keyword search unchanged", dc.index_meaning() == 0 and dc.by_meaning("x") == [])
dc.encoder = lambda: FakeE5()
check("every section embedded once", dc.index_meaning() == 3 and dc.index_meaning() == 0)
D.SENSE_MIN = 0.5
q = "my internet box is acting up, how do I restart it from scratch?"
check("keywords miss the natural wording", dc.search(q) == [], dc.search(q))
ls = dc.lines(q)
check("meaning finds the router manual's reset steps", "Router manual.txt" in ls and "10 seconds" in ls, ls)
check("and not the lasagna", "Lasagna" not in ls, ls)
check("unrelated question: nothing", dc.by_meaning("what time is the game on sunday") == [],
      dc.by_meaning("what time is the game on sunday"))
did = st.db.execute("SELECT id FROM docs WHERE name='Lasagna.txt'").fetchone()[0]
dc.remove(did)
check("a removed file's vectors go too", st.db.execute("SELECT COUNT(*) FROM doc_vec").fetchone()[0] == 2)

# --- Claude and Jeeves see the Files ---------------------------------------------------------------------------------
st.remember(text="The router's admin password is taped under the router.", title="Router password", kind="fact",
            shelf="home")
res = lookup(st, "what number do I give if I get in a fender bender?", docs=dc)
fh = [h for h in res if h.get("shelf") == "files"]
check("lookup carries the insurance file", fh and "GX-4471" in fh[0]["body"] and "Car insurance" in fh[0]["title"], res)
check("raw lookup (no docs) is unchanged", not [h for h in lookup(st, "insurance policy number") if h.get("shelf") == "files"])

# --- the pantry only for food ----------------------------------------------------------------------------------------
pt = Pantry(st, None, None, tempfile.mkdtemp())
pt.add("Stouffer's meat lovers lasagna", location="freezer")
pt.add("eggs", amount="12")
check("'do I have eggs' is the pantry", pantry_asked("do I have any eggs?", pt))
check("'do I have the printer manual' isn't", not pantry_asked("do I have the printer manual?", pt))
check("'do we have lasagna' is", pantry_asked("do we have lasagna left?", pt))
check("food words still are", pantry_asked("what can I make for dinner?", pt))
check("no pantry: only food words", not pantry_asked("do I have any eggs?", None))

# --- one note per device series ---------------------------------------------------------------------------------------
hits = [{"id": i, "title": "Printer power strip: on", "created": 100 + i, "meta": {"series": "home:switch.printer"}}
        for i in range(7)] + [{"id": 50, "title": "Printer nozzle notes", "created": 5, "meta": {}}]
one = one_per_series(hits, "is the printer on?")
check("seven logs of one switch become the newest one", len(one) == 2 and one[0]["id"] == 6
      and one[0]["meta"]["older_logs"] == 6 and one[1]["id"] == 50, one)
check("a history question keeps them all", len(one_per_series(hits, "when did the printer turn on?")) == 8)

# --- medicines, upkeep and trackers ----------------------------------------------------------------------------------
meds = MedsHabits(st)
vid = meds.add("Vitamin D", kind="med", dose="1000 IU", schedule="morning", scope="household")["id"]
meds.add("Stretching", kind="habit", schedule="evening", scope="household")
meds.toggle(vid)
mt = Maintenance(st)
mt.add("Furnace filter", category="hvac", every_days=90, next_due="2026-11-01", notes="16x25x1 MERV 8")
mt.add("Printer nozzle clean", category="appliance", every_days=30)
tr = Tracking(st)
tid = tr.add_tracker("headache", kind="scale")
tr.log_said("headache 3")
tr.log_said("headache 5")
parts = (meds, mt, tr)
l1 = reach.lines(parts, "did I take my vitamin D today?", "")
check("did I take my vitamin D: the med and today's check", "Vitamin D (med, 1000 IU, morning): done today" in l1, l1)
check("only the asked one", "Stretching" not in l1, l1)
l2 = reach.lines(parts, "what meds am I on?", "")
check("what meds: both items", "Vitamin D" in l2 and "Stretching" in l2, l2)
l3 = reach.lines(parts, "when is the furnace filter due?", "")
check("furnace filter: overdue, size in the notes", "Furnace filter [hvac]: next due 2026-11-01" in l3
      and "overdue" in l3 and "16x25x1" in l3, l3)
check("no meds block for upkeep", "MEDICINES" not in l3, l3)
l4 = reach.lines(parts, "how have my headaches been?", "")
check("headaches: the tracker with its average", "headache (scale" in l4 and "2 entries" in l4 and "average 4.0" in l4, l4)
check("an unrelated question gets nothing", reach.lines(parts, "turn on the kitchen light", "") == "")
pid = meds.add("Sertraline", kind="med", scope="personal")
from homemind.speakers import VIEWER  # noqa: E402
tok = VIEWER.set("")
l5 = reach.lines(parts, "what meds am I on?", "")
VIEWER.reset(tok)
check("an unknown voice doesn't hear a personal medicine", "Sertraline" not in l5, l5)

# --- nutrition questions name a food ---------------------------------------------------------------------------------
check("food asked", food_asked("How many calories are in the Stouffer's meat lovers lasagna?")
      == "Stouffer's meat lovers lasagna")

print("\nBRAIN REACH " + ("OK" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
