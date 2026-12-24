"""Wake alarm from the calendar (0.77): the watch alarm rings an hour and a half before you have to leave for the
first obligation of the day, and stays off on days with none.

Every 15 minutes the next five days are read from the calendars in `wake_alarm_calendars`. A day's obligation is
its first timed event that starts between 4 AM and 2 PM (all-day events and events whose title, place or notes hold
one of `wake_alarm_ignore` don't count). Travel comes before the 90 minutes (`wake_alarm_ready`):
  - online (remote, online, virtual, Zoom, Meet, Webex, Teams): none
  - a class (a course code such as "ENME 403" in the title, or UMBC / "Instructor:" in its place or notes):
    `wake_alarm_class_minutes` (12, the walk)
  - anything else in person, work included: `wake_alarm_work_minutes` (20, the drive to work)
The alarm is rounded down to 5 minutes.

What it writes to Home Assistant (helpers made once in HA; a helper that's missing is skipped):
  input_text.calendar_alarm_days     "YYYYMMDD=minutes,..." for today and the next 4 days, -1 = no alarm.
                                     Home Mind's watch app (Steady) reads it when it syncs and sets that day's alarm,
                                     or skips the alarm on a free day. Empty = the watch keeps its own times.
  input_text.calendar_alarm_reason   the next alarm and why, in words
  input_datetime.calendar_alarm_next the next alarm (date and time); in the past when there is none, so the
                                     heat-and-lights wake-up in HA can trigger off it
  sensor.home_mind_wake_alarm        the same, with every day as attributes, and when to leave
If a calendar doesn't answer, nothing is changed (a missing work shift must not turn into a free day)."""
import logging
import re
from datetime import date, datetime, timedelta

log = logging.getLogger("homemind.wakealarm")

DEFAULT_CALENDARS = ["calendar.y76_umbc_edu", "calendar.yitz_rosen613_gmail_com"]
DEFAULT_IGNORE = ["study time", "office hours", "sleep", "journal", "optional", "nap"]
DAYS_ENTITY = "input_text.calendar_alarm_days"
REASON_ENTITY = "input_text.calendar_alarm_reason"
NEXT_ENTITY = "input_datetime.calendar_alarm_next"
SENSOR = "sensor.home_mind_wake_alarm"
FIRST_HOUR, LAST_HOUR = 4, 14          # obligations that start from 4 AM up to 2 PM decide the morning alarm
ONLINE = re.compile(r"\b(remote|online|virtual|zoom|webex|teams\.microsoft|meet\.google)\b", re.I)
COURSE = re.compile(r"\b[A-Z]{2,4} ?\d{3}[A-Z]?\b")
CAMPUS = re.compile(r"\bumbc\b|baltimore county|instructor:", re.I)


def _start(ev):
    """Local naive start of a timed event, or None for an all-day event."""
    x = ev.get("start")
    if isinstance(x, dict):
        x = x.get("dateTime") or x.get("date")
    if not x or len(x) == 10:
        return None
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except ValueError:
        return None


def _text(ev):
    return " ".join(str(ev.get(k) or "") for k in ("summary", "location", "description"))


def travel(ev, work=20, cls=12):
    """(minutes, kind) for getting to an event."""
    text, title = _text(ev), str(ev.get("summary") or "")
    if ONLINE.search(text):
        return 0, "online"
    if COURSE.search(title) or CAMPUS.search(text):
        return cls, "class"
    return work, "in person"


def _hm(m):
    return (datetime(2000, 1, 1) + timedelta(minutes=m)).strftime("%I:%M %p").lstrip("0")


def _clock(t):
    return _hm(t.hour * 60 + t.minute)


def plan(events, today, days=5, ready=90, work=20, cls=12, ignore=None):
    """One entry per day from today: {date, min (-1 = no alarm), event, start, travel, kind}."""
    ignore = [w.strip().lower() for w in (DEFAULT_IGNORE if ignore is None else ignore) if w and w.strip()]
    out = []
    for i in range(days):
        day = today + timedelta(days=i)
        best = None
        for ev in events:
            if str(ev.get("status") or "").lower() == "cancelled":
                continue
            st = _start(ev)
            if not st or st.date() != day or not FIRST_HOUR <= st.hour < LAST_HOUR:
                continue
            low = _text(ev).lower()
            if any(w in low for w in ignore):
                continue
            tr, kind = travel(ev, work, cls)
            wake = st - timedelta(minutes=tr + ready)
            if best is None or wake < best[0]:
                best = (wake, ev, st, tr, kind)
        if best is None:
            out.append({"date": day, "min": -1})
            continue
        wake, ev, st, tr, kind = best
        m = (wake.hour * 60 + wake.minute) // 5 * 5 if wake.date() == day else 0
        out.append({"date": day, "min": m, "event": str(ev.get("summary") or "(no title)").strip(),
                    "start": st, "travel": tr, "kind": kind})
    return out


def days_text(p):
    return ",".join(f"{d['date']:%Y%m%d}={d['min']}" for d in p)


def next_alarm(p, now):
    for d in p:
        if d["min"] >= 0:
            at = datetime.combine(d["date"], datetime.min.time()) + timedelta(minutes=d["min"])
            if at > now:
                return at, d
    return None, None


def reason(p, now):
    at, d = next_alarm(p, now)
    if not at:
        return f"No obligations before 2 PM in the next {len(p)} days, so no alarm"
    why = {"online": "no travel", "class": f"{d['travel']} min walk"}.get(d["kind"], f"{d['travel']} min travel")
    return f"{at:%a %b} {at.day}, {_hm(d['min'])}: {d['event']} at {_hm(d['start'].hour * 60 + d['start'].minute)}, {why}"


class WakeAlarm:
    def __init__(self, ha, opts):
        self.ha, self.opts = ha, opts or {}
        self.last = None            # what was worked out last time (for the log and the sensor)
        self.days = None            # the plan itself (plan()), for "what time is my alarm?" (ownfacts.py)
        self._written = {}          # entity -> value last written, so an unchanged plan writes nothing

    @property
    def enabled(self):
        return self.opts.get("wake_alarm", True) is not False

    def _int(self, key, default):
        try:
            v = self.opts.get(key)
            return default if v is None or v == "" else int(v)
        except (TypeError, ValueError):
            return default

    async def _events(self, cals, today, days):
        start = datetime.combine(today, datetime.min.time())
        params = {"start": start.strftime("%Y-%m-%dT%H:%M:%S"),
                  "end": (start + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")}
        out = []
        for eid in cals:
            evs = await self.ha.get_json(f"calendars/{eid}", params)
            if not isinstance(evs, list):
                return None, eid
            out += evs
        return out, None

    async def _set(self, entity, service, data):
        if self._written.get(entity) == data:
            return
        st = await self.ha.state(entity)
        if not st:
            return                                   # the helper isn't there: nothing to write to
        dom = entity.split(".", 1)[0]
        status = await self.ha.call(dom, service, {"entity_id": entity, **data})
        if status and status < 300:
            self._written[entity] = data
        else:
            log.warning("wake alarm: %s.%s on %s answered %s", dom, service, entity, status)

    async def tick(self, now=None):
        now = now or datetime.now()
        if not self.enabled:
            if self._written.get(DAYS_ENTITY) != {"value": ""}:
                await self._set(DAYS_ENTITY, "set_value", {"value": ""})
                await self._set(REASON_ENTITY, "set_value", {"value": "Calendar alarm is off in Home Mind"})
            return None
        cals = self.opts.get("wake_alarm_calendars") or DEFAULT_CALENDARS
        ignore = self.opts.get("wake_alarm_ignore")
        days = 5
        events, bad = await self._events(cals, now.date(), days)
        if events is None:
            log.warning("wake alarm: %s didn't answer; the alarm plan is left as it was", bad)
            return None
        p = plan(events, now.date(), days, self._int("wake_alarm_ready", 90), self._int("wake_alarm_work_minutes", 20),
                 self._int("wake_alarm_class_minutes", 12), DEFAULT_IGNORE if ignore is None else ignore)
        self.days = p
        text, why = days_text(p), reason(p, now)
        at, _ = next_alarm(p, now)
        nxt = at or datetime.combine(now.date(), datetime.min.time())     # none: midnight today, already past
        await self._set(DAYS_ENTITY, "set_value", {"value": text})
        await self._set(REASON_ENTITY, "set_value", {"value": why[:255]})
        await self._set(NEXT_ENTITY, "set_datetime", {"datetime": nxt.strftime("%Y-%m-%d %H:%M:%S")})
        attrs = {"friendly_name": "Wake alarm from calendar", "icon": "mdi:alarm", "reason": why, "days": text}
        for d in p:
            attrs[d["date"].isoformat()] = _hm(d["min"]) if d["min"] >= 0 else "no alarm"
        # when to leave, for the morning and evening messages (briefs.py)
        attrs["leave"] = {d["date"].isoformat(): {"at": _clock(d["start"] - timedelta(minutes=d["travel"])),
                                                  "start": _clock(d["start"])} for d in p if d["min"] >= 0 and d["travel"]}
        await self.ha.sensor(SENSOR, at.isoformat(timespec="minutes") if at else "none", attrs)
        if self.last is None or self.last.get("days") != text:
            log.info("wake alarm: %s (%s)", text, why)
        self.last = {"at": now.isoformat(timespec="seconds"), "days": text, "reason": why,
                     "next": at.isoformat(timespec="minutes") if at else None}
        return self.last
