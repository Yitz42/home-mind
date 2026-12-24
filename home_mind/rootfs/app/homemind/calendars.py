"""Calendars from Home Assistant, kept in Home Mind (read-only: the calendars stay where they are).

Every hour the events from 14 days ago to 60 days ahead are read from every calendar except the ones that are not
schedules (the old Mind Journal, the Dyson's own schedule). Each event is one note on calendar/<calendar>, written
out with the full weekday and date so it can be searched ("Tuesday Nov 17 2026, 10:00 AM to 11:15 AM"). Changed
events are rewritten, events that disappear from the window ahead are archived, and the same event on two calendars
(the three Hebcal feeds) is kept once.

Questions that name a day ("today", "tomorrow", "Tuesday", "Nov 20", "this week") also get that day's events from
here, in order, in the model's context."""
import json
import hashlib
import logging
import re
from datetime import date, datetime, timedelta

log = logging.getLogger("homemind.calendars")
SKIP = ("calendar.mind_journal", "calendar.bedroom_dyson_c2a_us_mdb9996a_schedule")
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _when(x):
    """An event start/end from Home Assistant: {'dateTime': ...} or {'date': ...} or a string."""
    if isinstance(x, dict):
        x = x.get("dateTime") or x.get("date")
    if not x:
        return None, False
    if len(x) == 10:
        return datetime.fromisoformat(x), True
    return datetime.fromisoformat(x.replace("Z", "+00:00")).astimezone().replace(tzinfo=None), False


def _fmt_day(d):
    return d.strftime("%A %b %d %Y").replace(" 0", " ")


def _fmt_time(d):
    return d.strftime("%I:%M %p").lstrip("0")


def asked_days(question, today):
    """The days a question asks about, or []."""
    q = (question or "").lower()
    out = []
    if re.search(r"\btoday\b|\btonight\b|\bthis (morning|afternoon|evening)\b", q):
        out.append(today)
    if re.search(r"\bday after tomorrow\b", q):
        out.append(today + timedelta(days=2))
    if re.search(r"(?<!day after )\btomorrow\b", q):
        out.append(today + timedelta(days=1))
    if re.search(r"\byesterday\b", q):
        out.append(today - timedelta(days=1))
    if re.search(r"\bthis week\b", q):
        out += [today + timedelta(days=i) for i in range(7)]
    if re.search(r"\blast week\b", q):
        mon = today - timedelta(days=7 + today.weekday())
        out += [mon + timedelta(days=i) for i in range(7)]
    m = re.search(r"\b(this|next|last|the|on)\s+(?:coming\s+)?weekend\b", q)
    if m:                                       # on a Sunday, this weekend is the one it's in
        sat = today + timedelta(days=5 - today.weekday()) + timedelta(days={"next": 7, "last": -7}.get(m.group(1), 0))
        out += [d for d in (sat, sat + timedelta(days=1)) if d >= today or m.group(1) == "last"]
    if re.search(r"\bnext week\b", q):
        mon = today + timedelta(days=7 - today.weekday())
        out += [mon + timedelta(days=i) for i in range(7)]
    for i, wd in enumerate(WEEKDAYS):
        if re.search(rf"\b{wd} after next\b|\ba week from (?:this |next )?{wd}\b", q):
            # "the Tuesday after next", "a week from Tuesday": a week past the next one
            out.append(today + timedelta(days=((i - today.weekday()) % 7 or 7) + 7))
            continue
        m = re.search(rf"\b(last|next|this|on)?\s*{wd}\b", q)
        if m:
            ahead = (i - today.weekday()) % 7
            if m.group(1) == "last":
                out.append(today - timedelta(days=(today.weekday() - i) % 7 or 7))
            else:
                out.append(today + timedelta(days=ahead + (7 if m.group(1) == "next" and ahead == 0 else 0)))
    for m in re.finditer(r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
                         r"nov(?:ember)?|dec(?:ember)?)\.? (\d{1,2})(?:st|nd|rd|th)?\b|(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/]| ?(?:cups?|of|lbs?|pounds?|tsp|tbsp|inch))", q):
        try:                                    # (the whole month's name: "mark 3 tasks" isn't March 3)
            mo, dom = (MONTHS.index(m.group(1)[:3]) + 1, m.group(2)) if m.group(1) else (int(m.group(3)), m.group(4))
            d = date(today.year, mo, int(dom))
            if d < today - timedelta(days=180):
                d = d.replace(year=d.year + 1)
            elif d > today + timedelta(days=185):
                d = d.replace(year=d.year - 1)      # "Dec 31" asked on Jan 2: the one just past, not next December
            out.append(d)
        except ValueError:
            pass
    if not out:
        m = re.search(r"\b(?:on |for )?the (\d{1,2})(?:st|nd|rd|th)\b(?! (?:time|one|floor|street|grade|edition|century|of (?!the month)))", q)
        if m and 1 <= int(m.group(1)) <= 31:
            y, mo = today.year, today.month
            for _ in range(4):
                try:
                    d = date(y, mo, int(m.group(1)))
                except ValueError:
                    d = None
                if d and d >= today:
                    out.append(d)
                    break
                y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    m = re.search(r"\bin (\d+|a|one|two|three|four|five|six) (days?|weeks?)\b", q)
    if m:                                                  # "in 3 weeks", "in two days" (0.75.2)
        n = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}.get(m.group(1)) or int(m.group(1))
        n = min(n, 3650)
        out.append(today + timedelta(days=n * (7 if m.group(2).startswith("week") else 1)))
    if re.search(r"\b(next|upcoming|coming up|schedule|soon)\b", q) and not out:
        out = [today + timedelta(days=i) for i in range(3)]
    seen, days = set(), []
    for d in out:
        if d not in seen:
            seen.add(d)
            days.append(d)
    return days[:8]


QUIET_ASK = re.compile(r"\b(hebcal|jewish|shabbat|shabbos|havdalah|candle|parash|parasha|parashat|holiday|holidays|"
                       r"yom tov|rosh|chanukah|hanukkah|pesach|passover|sukkot|purim|torah)\b", re.I)


class Calendars:
    def __init__(self, store, ha, quiet=None):
        self.store, self.ha = store, ha
        self.last = None
        # calendars left out of answers and summaries unless the question is about them (kept in memory regardless)
        self.quiet = set(quiet or [])

    def _key(self, cal, ev):
        start, _ = _when(ev.get("start"))
        return hashlib.sha1(f"{(ev.get('summary') or '').strip().lower()}|{start}".encode()).hexdigest()[:16]

    def _text(self, calname, ev):
        start, allday = _when(ev.get("start"))
        end, _ = _when(ev.get("end"))
        s = (ev.get("summary") or "(no title)").strip()
        if allday:
            last = (end - timedelta(days=1)) if end else start
            when = _fmt_day(start) + (f" to {_fmt_day(last)}" if last.date() > start.date() else "") + " (all day)"
        else:
            when = f"{_fmt_day(start)}, {_fmt_time(start)}" + (f" to {_fmt_time(end)}" if end and end != start else "")
            if end and end.date() > start.date():
                when = f"{_fmt_day(start)} {_fmt_time(start)} to {_fmt_day(end)} {_fmt_time(end)}"
        t = f"Calendar ({calname}): {s}, {when}"
        if ev.get("location"):
            t += f", at {ev['location'].strip()}"
        if ev.get("description"):
            d = re.sub(r"\s+", " ", ev["description"]).strip()
            t += f". {d[:300]}"
        return s, t + ("" if t.endswith(".") else ".")

    async def sync(self, back=14, ahead=60):
        states = await self.ha.states() or []
        cals = [(s["entity_id"], (s.get("attributes") or {}).get("friendly_name") or s["entity_id"]) for s in states
                if s["entity_id"].startswith("calendar.") and s["entity_id"] not in SKIP]
        now = datetime.now()
        start = (now - timedelta(days=back)).strftime("%Y-%m-%dT00:00:00")
        end = (now + timedelta(days=ahead)).strftime("%Y-%m-%dT00:00:00")
        existing = {}
        for r in self.store.db.execute("SELECT id, body, meta FROM items WHERE source='calendar' AND status='active'"):
            m = re.search(r'"event": "([0-9a-f]+)"', r["meta"] or "")
            if m:
                existing[m.group(1)] = (r["id"], r["body"], json.loads(r["meta"]))
        seen, ok_cals, added, changed = set(), set(), 0, 0
        for eid, name in cals:
            evs = await self.ha.get_json(f"calendars/{eid}", {"start": start, "end": end})
            if not isinstance(evs, list):
                continue
            ok_cals.add(eid)
            low = name.lower()
            calname = ("UMBC" if "umbc" in low else "Personal" if "gmail" in low else
                       "Rivka" if "rivka" in low else "Hebcal" if "hebcal" in low else re.sub(r"@.*$", "", name).strip())
            for ev in evs:
                try:
                    k = self._key(eid, ev)
                    if k in seen:
                        continue        # same event on another calendar (the Hebcal feeds)
                    seen.add(k)
                    title, text = self._text(calname, ev)
                    st, allday = _when(ev.get("start"))
                    en, _ = _when(ev.get("end"))
                    ends = {"end": en.isoformat()} if en else {}
                    if k in existing:
                        iid, body, meta = existing[k]
                        if body != text:
                            self.store.revise(iid, body=text, meta=ends or None)
                            changed += 1
                        elif ends and meta.get("end") != ends["end"]:      # filed before ends were kept
                            with self.store.lock:
                                self.store.db.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(dict(meta, **ends)), iid))
                                self.store.db.commit()
                        continue
                    self.store.remember(text=text, title=f"{title} ({_fmt_day(st)})", kind="note",
                                        shelf="calendar/" + re.sub(r"[^a-z0-9]+", "-", calname.lower()).strip("-"),
                                        tags=["calendar"], source="calendar",
                                        meta={"event": k, "calendar": eid, "start": st.isoformat(), "all_day": allday,
                                              "summary": title, **ends})
                    added += 1
                except Exception:  # noqa: BLE001
                    log.exception("event %s", ev.get("summary"))
        # events in the window ahead that are gone from a calendar that actually answered were cancelled
        gone = 0
        for k, (iid, *_) in existing.items():
            if k in seen:
                continue
            row = self.store.get(iid)
            meta = (row or {}).get("meta") or {}
            if meta.get("calendar") not in ok_cals:
                continue
            st = meta.get("start")
            if st and datetime.fromisoformat(st) >= now - timedelta(days=1):
                self.store.set_status(iid, "archived")
                gone += 1
        self.last = {"at": now.isoformat(timespec="seconds"), "calendars": len(cals), "added": added,
                     "changed": changed, "cancelled": gone}
        return self.last

    def _active_events(self):
        def _load():
            out = []
            for r in self.store.db.execute("SELECT * FROM items WHERE source='calendar' AND status='active'"):
                d = self.store._row(r)
                st = d["meta"].get("start")
                if not st:
                    continue
                try:
                    s = datetime.fromisoformat(st)
                except ValueError:
                    continue
                last = None
                if d["meta"].get("all_day"):
                    m = re.search(r" to (\w+ \w+ \d+ \d{4}) \(all day\)", d["body"])
                    try:
                        last = datetime.strptime(m.group(1), "%A %b %d %Y").date() if m else s.date()
                    except ValueError:          # the words "... to ... (all day)" in a description, or another language
                        last = s.date()
                out.append((s, last, d))
            return out
        return self.store.cached("calendar_active", _load, notes=True)

    def events_on(self, day, question=None):
        from .speakers import visible
        lo = datetime.combine(day, datetime.min.time())
        hi = lo + timedelta(days=1)
        ask_quiet = bool(QUIET_ASK.search(question or ""))
        out = []
        for s, last, d in self._active_events():
            if not visible(d["meta"]):
                continue
            if d["meta"].get("calendar") in self.quiet and not ask_quiet:
                continue
            if d["meta"].get("all_day"):
                if s.date() <= day <= (last or s.date()):
                    out.append((s, d))
            elif lo <= s < hi:
                out.append((s, d))
            elif s < lo and d["meta"].get("end"):       # a trip, on its later days (a late night isn't one)
                try:
                    e = datetime.fromisoformat(d["meta"]["end"])
                except ValueError:
                    continue
                if e > lo and e - s >= timedelta(days=1):
                    out.append((lo, dict(d, meta=dict(d["meta"], all_day=True))))
        out.sort(key=lambda x: x[0])
        return [d for _, d in out]

    def lines_for(self, question):
        days = asked_days(question, datetime.now().date())
        if not days:
            return ""
        parts = []
        for d in days:
            evs = self.events_on(d, question)
            body = "\n".join("- " + re.sub(r"^Calendar \(", "(", e["body"]) for e in evs) or "- nothing on the calendars"
            parts.append(f"{_fmt_day(datetime.combine(d, datetime.min.time()))}:\n{body}")
        return "CALENDAR (from your calendars, synced hourly):\n" + "\n".join(parts)
