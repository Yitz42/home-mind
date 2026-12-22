"""The day sheet: everything Home Mind knows about someone's days on one page, for a small model to answer from (0.84).

ownfacts.py answers a question whose every word it can place. People don't talk like that: "uh so whens that boiler guy
coming", "which day this week is my longest", "have I got anything the day after the dentist". Left to the usual path, a
small model gets a handful of notes found by their words, and reads the wrong one. So the page is made by code from the same
sources ownfacts reads (calendars, wake alarm, forecast, tasks, meals, pantry, weigh-ins, sleep, the room, printers), with
the sums a small model gets wrong already done (hours, totals, which day is which), and the model only reads it.
"""
import json
import logging
import re
from datetime import datetime, timedelta

from .ownfacts import WORK, _span, _words, _stem, clock

log = logging.getLogger("home_mind.daysheet")
BACK, AHEAD = 7, 14                 # days shown one by one
LATER, EARLIER = 120, 60            # days listed as single events

BODY = re.compile(r"\b(?:weigh\w*|weight|heav\w+|pounds?|lbs|kilos?|scales?|sle(?:ep\w*|pt)|nights?'? rest|steps?|walk(?:ed)?|heart|eat\w*|ate|meals?|food|"
                  r"breakfast|lunch|dinner|supper|snack\w*|cook\w*|fridge|pantry|hungry)\b", re.I)


def _day(d, today):
    n = (d - today).days
    rel = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(n) or (f"in {n} days" if n > 0 else f"{-n} days ago")
    return f"{d:%a %b} {d.day}, {rel}"


def _date(d, today):
    return f"{d:%a %b} {d.day}" + (f" {d.year}" if d.year != today.year else "")


class DaySheet:
    def __init__(self, app, own):
        self.app, self.own = app, own

    async def _said(self, question, who, now):
        """What ownfacts answers to a plain question, or None: one source of truth for both."""
        try:
            r = await self.own.answer(question, who, now)
            return r["answer"] if r else None
        except Exception:  # noqa: BLE001
            log.exception("day sheet: %s", question)
            return None

    def _calendar(self, now):
        today, evs = now.date(), self.own._events(now=now, quiet=True)
        plan = {d["date"]: d for d in self.own._alarm_days(now) or []}
        out = ["CALENDAR, day by day:"]

        def one(e, d):
            s = e.say(end=True)
            if e.end and not e.all_day and e.hours() >= 1:
                s += f" ({_span(e.hours() * 60)})"
            if d in (today, today + timedelta(days=1)) and not e.all_day and e.start > now:
                tr, kind = self.own._travel(e)
                if kind != "online" and tr:
                    s += f" (leave by {clock(e.start - timedelta(minutes=tr))})"
            if e.place:
                s += f" at {e.place.split(',')[0][:40]}"
            return s
        for i in range(-BACK, AHEAD + 1):
            d = today + timedelta(days=i)
            its = [one(e, d) for e in evs if e.on(d)]
            al = plan.get(d)
            a = "" if al is None or i < 0 else " Alarm: none." if al["min"] < 0 else \
                f" Alarm {clock(datetime.combine(d, datetime.min.time()) + timedelta(minutes=al['min']))}."
            out.append(f"{_day(d, today)}: {'; '.join(its) if its else 'nothing'}.{a}")
        far, seen = [], {}
        for e in evs:
            n = (e.start.date() - today).days
            if AHEAD < n <= LATER:
                seen.setdefault(e.title, []).append(e)
        for t, es in list(seen.items())[:20]:
            far.append(f"{t} " + ", ".join(f"{_date(e.start.date(), today)}" + ("" if e.all_day else f" {clock(e.start)}") for e in es[:3]) +
                       (f" and {len(es) - 3} more" if len(es) > 3 else ""))
        if far:
            out.append("LATER: " + "; ".join(far) + ".")
        old = {}
        for e in evs:
            n = (today - e.start.date()).days
            if BACK < n <= EARLIER:
                old.setdefault(e.title, []).append(e)
        if old:
            out.append("BEFORE THAT: " + "; ".join(f"{t} " + ", ".join(_date(e.start.date(), today) for e in es[-3:]) for t, es in list(old.items())[-20:]) + ".")
        return out

    def _work(self, now):
        today = now.date()
        evs = [e for e in self.own._events(now=now) if not e.all_day and any(_stem(w) in WORK for w in _words(e.title))]
        if not evs:
            return []
        mon, out = today - timedelta(days=today.weekday()), []
        for label, a, b in (("this week", mon, mon + timedelta(days=6)), ("next week", mon + timedelta(days=7), mon + timedelta(days=13)),
                            (f"in {today:%B}", today.replace(day=1), (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1))):
            es = [e for e in evs if a <= e.start.date() <= b]
            left = [e for e in es if e.start > now]
            out.append(f"{label}: {len(es)} shift{'s' if len(es) != 1 else ''}, {sum(e.hours() for e in es):g} hours" +
                       (f", {len(left)} still to come ({sum(e.hours() for e in left):g} hours)" if len(left) != len(es) else ""))
        off = next((today + timedelta(days=i) for i in range(0, AHEAD + 1) if not any(e.on(today + timedelta(days=i)) for e in evs)), None)
        return ["WORK: " + "; ".join(out) + "." + (f" Next day without work: {_day(off, today)}." if off else "")]

    async def _weather(self, now):
        try:
            wx = await self.own.forecast()
        except Exception:  # noqa: BLE001
            wx = None
        if not wx:
            return []
        out, u = [], wx["unit"]
        for x in wx["daily"][:7]:
            d = x["at"].date()
            if d < now.date():
                continue
            wet = self.own._wet(x, wx.get("rain_unit", "in"))
            hrs = [h["at"] for h in wx["hourly"] if h["at"].date() == d and h["at"] >= now - timedelta(hours=1) and self.own._wet(h, wx.get("rain_unit", "in"))]
            s = f"{_day(d, now.date())}: high {x.get('temperature'):g}{u}, low {x.get('templow'):g}{u}, " if x.get("temperature") is not None and x.get("templow") is not None \
                else f"{_day(d, now.date())}: "
            s += str(x.get("condition") or "").replace("partlycloudy", "partly cloudy").replace("-", " ")
            s += f", rain from {clock(hrs[0])} to {clock(hrs[-1] + timedelta(hours=1))}" if hrs else ", rain likely" if wet else ", dry"
            out.append(s)
        return ["WEATHER OUTSIDE: " + "; ".join(out) + ". No forecast after that."] if out else []

    def _tasks(self, now):
        tt = getattr(self.app, "ticktick", None)
        if tt is None:
            return []
        tasks = tt.open_tasks()
        if not tasks and not getattr(tt, "connected", False):
            return ["TASKS: the task list (TickTick) isn't connected."] if getattr(tt, "configured", False) else []
        rows = sorted(((tt._due(d), d["meta"].get("summary") or d["title"]) for d in tasks), key=lambda x: (x[0] is None, x[0] or now))
        s = [f"{n} ({'no date' if t is None else 'due ' + _day(t.date(), now.date()) + (', OVERDUE' if t.date() < now.date() else '')})" for t, n in rows[:20]]
        return ["TASKS NOT DONE: " + ("; ".join(s) or "none") + "."]

    def _body(self, now):
        today, out = now.date(), []
        p = getattr(self.app, "pantry", None)
        if p is not None:
            s = []
            for i in range(0, 5):
                d = today - timedelta(days=i)
                got = p.meals_on(d.isoformat())["meals"]
                s.append(f"{_day(d, today)}: " + ("; ".join(f"{clock(datetime.fromtimestamp(x['at']))} " + re.sub(r"^Ate:\s*", "", str(x.get("text") or "")).strip()
                                                            for x in got) or "nothing logged (unknown)"))
            out.append("MEALS LOGGED: " + " | ".join(s) + ".")
            items = sorted((i for i in p.items() if i["days_left"] is not None), key=lambda i: i["days_left"])[:15]
            if items:
                out.append("FOOD AT HOME, use by: " + "; ".join(f"{i['name']} {_day(datetime.fromtimestamp(i['use_by']).date(), today)}" +
                                                                (" (PAST)" if i["days_left"] < 0 else "") for i in items) + ".")
        df = getattr(getattr(self.app, "mind", None), "datafacts", None)
        if df is not None:
            for name, metric, back, unit, dec in (("WEIGH-INS", "weight", 120, " lb", 1), ("SLEEP, hours in the night before that day", "sleep", 10, " h", 1),
                                                  ("STEPS", "steps", 8, "", 0)):
                got = df.series(metric, today - timedelta(days=back), today)[-10:]
                if got:
                    out.append(f"{name}: " + "; ".join(f"{_day(d, today)}: {v:,.{dec}f}{unit}" for d, v in got) + ". Other days: not logged.")
                elif metric != "steps":
                    out.append(f"{name}: none logged.")
        return out

    async def text(self, question, who, now=None):
        now = now or datetime.now()
        body = bool(BODY.search(question))
        parts = [f"NOW: {now:%A %B} {now.day} {now.year}, {clock(now)}.", *self._calendar(now), *self._work(now), *await self._weather(now), *self._tasks(now)]
        if body:
            parts += self._body(now)
        for label, q in (("BEDROOM LAST NIGHT", "how warm was my room last night?"), ("BEDROOM YESTERDAY", "how warm was my room yesterday?"),
                         ("PRINTER", "is the printer still going?")):
            if label == "PRINTER" and not re.search(r"\bprint", question, re.I) or label != "PRINTER" and not \
                    re.search(r"\b(?:room|bedroom|warm|hot|cold|cool|temp\w*|humid\w*|stuffy|chilly)\b", question, re.I):
                continue
            a = await self._said(q, who, now)
            if a:
                parts.append(f"{label}: {a}")
        return "\n".join(parts), body


# ---- asking --------------------------------------------------------------------------------------------------------------
ABOUT_ME = re.compile(r"\b(?:i|i'm|im|i've|ive|i'll|i'd|me|my|mine|we|our|us|today|tonight|tomorrow|yesterday|this week|next week|weekends?|this month|"
                      r"mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur|sun)(?:day)?s?\b", re.I)
SYSTEM = """You answer {who}'s question about {who}'s own days. Everything known is on the PAGE below; it was made by a program and is correct.
- Use only the PAGE. Never guess. If the PAGE does not hold the answer, or the question is about another person's plans, about the world in general, or asks for advice, set found to false.
- The question was spoken: ignore filler words, and match a sloppy or misheard word to the entry on the PAGE it must mean.
- Find the right day by its date and weekday. "This weekend" is the coming Saturday and Sunday. "Next" means after NOW.
- "nothing" on a day means nothing is planned. "not logged" means unknown: say it isn't logged, never zero or none.
- Totals and durations are already worked out on the PAGE: use them. To compare or subtract, write the numbers you use in facts first.
- Answer every part of the question.
facts: the entries from the PAGE you need, copied exactly, and any sum. answer: one or two short spoken sentences to {who} ("you"), giving the exact time, day, name or number."""
SCHEMA = {"type": "object", "properties": {"facts": {"type": "string"}, "found": {"type": "boolean"}, "answer": {"type": "string"}},
          "required": ["facts", "found", "answer"]}


def prompt(page, question, who):
    who = who or "the person"
    return SYSTEM.format(who=who), [{"role": "user", "content": f"PAGE\n{page}\n\nQUESTION: {question}"}]


def wants(question, own=None, now=None):
    """Could this be about someone's own days? The model says when it isn't (found: false)."""
    q = question or ""
    if not 4 <= len(q) <= 400:
        return False
    if ABOUT_ME.search(q):
        return True
    words = [w for w in _words(q) if len(w) > 3]
    try:
        return any(_stem(w) == _stem(t) for e in (own._events(now=now or datetime.now()) if own else []) for t in _words(e.title) if len(t) > 3 for w in words)
    except Exception:  # noqa: BLE001
        return False


def read(text):
    """{"facts", "found", "answer"} from the model's reply, or None."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        r = json.loads(m.group()) if m else None
    except ValueError:
        return None
    return r if isinstance(r, dict) and isinstance(r.get("answer"), str) and r["answer"].strip() else None
