"""Old topic links that touch notes Home Mind filed itself (store.machine_links): only those go, and they are saved first.
  python tests/test_links_tidy.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind.store import Store  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


d = tempfile.mkdtemp()
st = Store(os.path.join(d, "m.db"))
a, b = (st.remember(text=t, title=t[:20], kind="note", source="api")["id"] for t in ("The spare key is under the blue pot.", "Dentist is on Mill Lane."))
log1, log2 = (st.remember(text=t, title=t[:20], kind="note", shelf="home/readings", source="home")["id"] for t in ("Porch sensor read 21.", "Hall sensor read 19."))
st.db.execute("DELETE FROM links")
rows = [(a, b, "same_thing"), (b, a, "shared_concept"), (a, log1, "shared_concept"), (log1, a, "shared_concept"), (log1, log2, "same_thing"), (log1, b, "in"), (log2, a, "about")]
st.db.executemany("INSERT INTO links VALUES(?,?,?)", rows)
st.db.execute("INSERT OR REPLACE INTO link_weights VALUES(?,?,'shared_concept',0.5)", (a, log1))
st.db.execute("INSERT OR REPLACE INTO link_weights VALUES(?,?,'shared_concept',0.5)", (b, a))
st.db.commit()
r = st.machine_links()
check("counted, nothing removed", r["links"] == 3 and r["of"] == 7 and "removed" not in r and st.db.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 7, r)
r = st.machine_links(drop=True)
left = {tuple(x) for x in st.db.execute("SELECT a, b, kind FROM links").fetchall()}
check("only topic links to self-filed notes go", r["removed"] == 3 and left == {rows[0], rows[1], rows[5], rows[6]}, (r, left))
check("their weights go too, the others stay", [tuple(x) for x in st.db.execute("SELECT a, b FROM link_weights").fetchall()] == [(b, a)])
saved = json.load(open(os.path.join(d, r["saved"])))
check("saved first, so they can be put back", len(saved["links"]) == 3 and len(saved["weights"]) == 1, saved)
check("again: nothing left to do", st.machine_links(drop=True) == {"links": 0, "kinds": {}, "of": 4})
check("the notes themselves are untouched", all(st.get(i) for i in (a, b, log1, log2)))
print(f"{len(FAILS)} failed" if FAILS else "all passed")
sys.exit(1 if FAILS else 0)
