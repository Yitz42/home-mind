"""Wake alarm from the calendar (0.77, wakealarm.py): an hour and a half before leaving for the first obligation
of the day (travel 0 online, 12 to class, 20 elsewhere), no alarm on a free day, ignored words, the 4 AM to 2 PM
window, what is written to Home Assistant, and that a calendar that doesn't answer changes nothing.

  python tests/test_wakealarm.py
"""
import asyncio
import os
import sys
from datetime import date, datetime

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "home_mind", "rootfs", "app"))
os.environ["TZ"] = "America/New_York"
import time  # noqa: E402
time.tzset()

from homemind import wakealarm as W  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if not cond else ""))
    if not cond:
        FAILS.append(name)


def ev(start, summary, location="", description=""):
    k = "date" if len(start) == 10 else "dateTime"
    return {"start": {k: start}, "summary": summary, "location": location, "description": description}


UMBC = [ev("2026-12-18T08:00:00-05:00", "Work"),
        ev("2026-12-20T19:00:00-05:00", "Baltimore Less Wrong - In Person", "UMBC"),
        ev("2026-12-22T20:00:00-05:00", "Grandma's House", "Pikesville"),
        ev("2026-12-23T08:00:00-05:00", "Work Remote"),
        ev("2026-12-23T13:00:00-05:00", "Theropy")]
GMAIL = [ev("2026-12-21T08:00:00-05:00", "Work")]

p = W.plan(UMBC + GMAIL, date(2026, 12, 18), days=6)
got = {d["date"].isoformat(): d["min"] for d in p}
check("Friday work at 8 (20 min drive): 6:10", got["2026-12-18"] == 370, got)
check("Saturday, nothing: no alarm", got["2026-12-19"] == -1, got)
check("Sunday, only a 7 PM meetup: no alarm", got["2026-12-20"] == -1, got)
check("Monday work from the second calendar: 6:10", got["2026-12-21"] == 370, got)
check("Tuesday, only an evening visit: no alarm", got["2026-12-22"] == -1, got)
check("Wednesday remote work at 8: 6:30 (no travel)", got["2026-12-23"] == 390, got)
check("days text", W.days_text(p).startswith("20261218=370,20261219=-1,20261220=-1,20261221=370"), W.days_text(p))

cls = W.plan([ev("2027-01-26T09:30:00-05:00", "Automatic Controls (ENME 403)", "Engineering 023"),
              ev("2027-01-26T07:00:00-05:00", "Weekly Study Time!"),
              ev("2027-01-27T10:00:00-05:00", "Global Engineering", "UMBC"),
              ev("2027-01-28T11:00:00-05:00", "T-SITE meeting", "https://umbc.webex.com/meet/x"),
              ev("2027-01-29", "Holiday"),
              ev("2027-01-30T02:00:00-05:00", "Late night")], date(2027, 1, 26), days=5)
c = [d["min"] for d in cls]
check("class at 9:30 (12 min walk): 7:45 (rounded down), study time ignored", c[0] == 465, c)
check("UMBC as the place counts as a class: 10:00 -> 8:18 -> 8:15", c[1] == 495, c)
check("Webex meeting: no travel, 11:00 -> 9:30", c[2] == 570, c)
check("all-day event and a 2 AM event don't count", c[3] == -1 and c[4] == -1, c)
check("kind and travel kept", cls[0]["kind"] == "class" and cls[0]["travel"] == 12 and cls[2]["kind"] == "online")

r = W.reason(p, datetime(2026, 12, 18, 7, 0))
check("reason names the next alarm (Monday, Friday's has passed)", r.startswith("Mon Dec 21, 6:10 AM: Work at 8:00 AM, 20 min travel"), r)
check("reason with none", "no alarm" in W.reason(W.plan([], date(2026, 12, 24)), datetime(2026, 12, 24, 1)))


class FakeHA:
    def __init__(self, cals, helpers=True):
        self.cals, self.calls, self.sensors = cals, [], {}
        self.helpers = helpers

    async def get_json(self, path, params=None):
        return self.cals.get(path.split("/", 1)[1])

    async def state(self, entity_id):
        return {"state": ""} if self.helpers else None

    async def call(self, domain, service, data, approved=False):
        self.calls.append((domain, service, data))
        return 200

    async def sensor(self, entity_id, state, attrs=None):
        self.sensors[entity_id] = (state, attrs)
        return 200


async def main():
    ha = FakeHA({"calendar.y76_umbc_edu": UMBC, "calendar.yitz_rosen613_gmail_com": GMAIL})
    w = W.WakeAlarm(ha, {})
    r = await w.tick(datetime(2026, 12, 18, 7, 0))
    vals = {c[2]["entity_id"]: c[2] for c in ha.calls}
    check("writes the days", vals[W.DAYS_ENTITY]["value"].startswith("20261218=370,20261219=-1"), vals)
    check("writes the next alarm", vals[W.NEXT_ENTITY]["datetime"] == "2026-12-21 06:10:00", vals)
    check("sensor", ha.sensors[W.SENSOR][0] == "2026-12-21T06:10" and ha.sensors[W.SENSOR][1]["2026-12-19"] == "no alarm",
          ha.sensors)
    n = len(ha.calls)
    await w.tick(datetime(2026, 12, 18, 7, 15))
    check("an unchanged plan writes nothing again", len(ha.calls) == n, ha.calls[n:])

    ha2 = FakeHA({"calendar.y76_umbc_edu": UMBC})          # the Gmail calendar doesn't answer
    check("a calendar that doesn't answer changes nothing", await W.WakeAlarm(ha2, {}).tick() is None and not ha2.calls)

    ha3 = FakeHA({"calendar.y76_umbc_edu": UMBC, "calendar.yitz_rosen613_gmail_com": GMAIL})
    await W.WakeAlarm(ha3, {"wake_alarm": False}).tick()
    check("off: clears the days so the watch keeps its own times",
          any(c[2].get("value") == "" and c[2]["entity_id"] == W.DAYS_ENTITY for c in ha3.calls), ha3.calls)

    ha4 = FakeHA({"calendar.y76_umbc_edu": UMBC, "calendar.yitz_rosen613_gmail_com": GMAIL})
    await W.WakeAlarm(ha4, {"wake_alarm_ready": 60, "wake_alarm_work_minutes": 30}).tick(datetime(2026, 12, 18, 1, 0))
    v4 = {c[2]["entity_id"]: c[2] for c in ha4.calls}
    check("options change the times (60 + 30 before 8:00 = 6:30)", v4[W.DAYS_ENTITY]["value"].startswith("20261218=390"), v4)

    ha5 = FakeHA({"calendar.y76_umbc_edu": UMBC, "calendar.yitz_rosen613_gmail_com": GMAIL}, helpers=False)
    await W.WakeAlarm(ha5, {}).tick(datetime(2026, 12, 18, 1, 0))
    check("missing helpers are skipped, the sensor still goes up", not ha5.calls and W.SENSOR in ha5.sensors)


asyncio.run(main())
if FAILS:
    print(f"\n{len(FAILS)} failed")
    sys.exit(1)
print("WAKE ALARM OK")
