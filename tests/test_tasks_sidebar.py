"""TickTick tasks on the Home page's Reminders tile, and Home Mind once in the sidebar. Exits 1 on a failure."""
import asyncio
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import hub, ha as H  # noqa: E402
from homemind.store import Store  # noqa: E402
from homemind.ticktick import TickTick  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:300]}"))
    if not ok:
        FAILS.append(name)


st = Store(os.path.join(tempfile.mkdtemp(), "m.db"))
now = time.time()
today = datetime.now().replace(second=0, microsecond=0)


def task(title, due=None, all_day=False, prio=0, project="School"):
    st.remember(text=f"Task (TickTick, {project}): {title}.", title=title, kind="note", shelf="tasks/ticktick/school",
                tags=["task"], source="ticktick",
                meta={"tt": title, "project_id": "p", "project": project, "summary": title, "priority": prio,
                      "due": due.isoformat() if due else None, "all_day": all_day})


tt = TickTick(st, {}, lambda: None, os.path.join(tempfile.mkdtemp(), "tt.json"))
task("Undated low", prio=1)
task("Undated high", prio=5)
rows = hub.ticktick_reminders(tt, now)
check("nothing due: the top undated tasks by priority, so the tile isn't empty",
      [r["title"] for r in rows] == ["Undated high", "Undated low"] and rows[0]["due"] is None, rows)
task("ASL HW", due=today + timedelta(hours=3))
task("Statics problem set", due=(today - timedelta(days=2)).replace(hour=0, minute=0), all_day=True)
task("Next month", due=today + timedelta(days=30))
rows = hub.ticktick_reminders(tt, now)
titles = [r["title"] for r in rows]
check("overdue and due soon, soonest first; far-off and undated left out",
      titles == ["Statics problem set", "ASL HW"], titles)
check("each says it's TickTick and which list", all(r["entity"] == "ticktick" and r["list"] == "School" for r in rows), rows)
check("an all-day task isn't 'timed'", rows[0]["timed"] is False and rows[1]["timed"] is True, rows)
ha_rows = [{"title": "Water plants", "uid": "u1", "entity": "todo.chores", "due": now + 3600, "timed": True}]
merged = hub.merge_tasks(ha_rows, rows + [{"title": "Undated", "uid": "9", "entity": "ticktick", "due": None,
                                          "timed": False}], now)
check("Home Assistant's to-dos and TickTick's in one list, undated last",
      [r["title"] for r in merged] == ["Statics problem set", "Water plants", "ASL HW", "Undated"], merged)


# ---- the add-on's own sidebar item ---------------------------------------------------------------------------------
class Resp:
    def __init__(self, status, body=None):
        self.status, self.body = status, body or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self):
        return self.body


class Session:
    def __init__(self, panel):
        self.panel, self.posts = panel, []

    def get(self, url, **k):
        return Resp(200, {"data": {"ingress_panel": self.panel}})

    def post(self, url, json=None, **k):
        self.posts.append((url, json))
        self.panel = json["ingress_panel"]
        return Resp(200)


async def main():
    s = Session(True)
    h = H.HA(s)
    h.token = "t"
    check("with the bridge's pages: the add-on's own item is hidden", await h.own_panel(False) is False and
          s.posts == [(f"{H.SUPERVISOR}/addons/self/options", {"ingress_panel": False})], s.posts)
    check("already as wanted: nothing is sent", await h.own_panel(False) is False and len(s.posts) == 1, s.posts)
    check("without the bridge: it comes back", await h.own_panel(True) is True and s.panel is True)
    h.token = None
    check("no Supervisor: nothing changes", await h.own_panel(False) is None)


asyncio.run(main())
if FAILS:
    print(f"\n{len(FAILS)} failed")
    sys.exit(1)
print("\nall task and sidebar checks passed")
