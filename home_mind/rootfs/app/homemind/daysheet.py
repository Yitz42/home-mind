"""The day sheet: everything Home Mind knows about someone's days on one page, for a small model to answer from (0.84).

ownfacts.py answers a question whose every word it can place. People don't talk like that: "uh so whens that boiler guy
coming", "which day this week is my longest", "have I got anything the day after the dentist". Left to the usual path, a
small model gets a handful of notes found by their words, and reads the wrong one. So the page is made by code from the same
sources ownfacts reads (calendars, wake alarm, forecast, tasks, meals, pantry, weigh-ins, sleep, the room, printers), with
the sums a small model gets wrong already done (hours, totals, which day is which), and the model only reads it.
"""
import logging
import re
from datetime import datetime, timedelta

from .calendars import QUIET_ASK
from .ownfacts import CLASS_WORDS, NOT_IT, loose, STOP, WORK, Frame, _same, _span, _words, _stem, clock, someone_else

log = logging.getLogger("home_mind.daysheet")
BACK, AHEAD = 7, 14                 # days shown one by one
LATER, EARLIER = 120, 60            # days listed as single events

BODY = re.compile(r"\b(?:weigh\w*|weight|heav\w+|pounds?|lbs|kilos?|scales?|sle(?:ep\w*|pt)|nights?'? rest|nights?\b.*\bhours?|(?:lost|lose|losing|dropped|drop|gained|put on)\b.*\b(?:since|between|month|week|year)|steps?|walk(?:ed)?|heart|eat\w*|ate|meals?|food|"
                  r"breakfast|lunch|dinner|supper|snack\w*|cook\w*|fridge|pantry|hungry|gone off|going off|off already|kitchen|expir\w*|use up|tea|kip|shut.?eye|lie.?in)\b", re.I)

# words people use for what a calendar or task list calls something else
SAME_AS = [set(x.split()) for x in ("exam midterm final test quiz", "singing choir", "call ring phone telephone", "doctor dr gp physician", "optician eye eyes glasses optometrist",
                                    "dentist dental teeth tooth", "car garage mechanic mot tyres tires", "homework assignment coursework essay worksheet problem", "parcel package delivery post",
                                    "therapy therapist counselling counseling counsellor counselor",
                                    "gym workout training exercise weights lifting", "cleaner cleaning housework clean tidy", "barber hairdresser salon haircut trim hair", "movie cinema film pictures",
                                    "football soccer match game", "swim swimming pool", "run running jog jogging", "gig concert show", "dinner meal restaurant", "accountant tax taxes", "flight plane fly", "class lecture seminar", "bin bins trash rubbish garbage",
                                    "shift work", "visit visiting staying stay", "meeting meet", "buy order get", "pay bill")]
OUT = r"\b(?:rain\w*|wet|dry|snow\w*|weather|forecast|umbrella|coat|jacket|warm\w*|cold\w*|hot|sunny|windy|nice out|(?:chucking|pouring|bucketing|tipping|pelting|hammering) (?:it )?(?:down|out)?|(?:what|what's|whats) (?:is )?it (?:doing|like))\b"
INDOORS = re.compile(r"\b(?:in here|my (?:bed)?room|bedroom|indoors)\b", re.I)
FOOD = r"\b(?:fridge|kitchen|pantry|use up|using up|needs? using|gone off|going off|goes off|off already|had it|need\w* eating|(?:need|have|got) to eat|expir\w*)\b"
SLEPT = r"\b(?:slept|sleep\w*|kip|shut.?eye|lie.?in)\b"
MEAL = r"\b(?:ate|eat|eaten|eating|meals?|breakfast|lunch|dinner|supper|tea)\b"
COURSE = re.compile(r"\b[A-Z]{2,5} ?\d{2,4}\b")
DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()


def _means(w, t, course=False):
    return _same(w, t) or course and len(w) == 3 and len(t) > 3 and t.startswith(w) or any(_stem(w) in {_stem(x) for x in g} and _stem(t) in {_stem(x) for x in g} for g in SAME_AS)


def _day(d, today):
    n = (d - today).days
    rel = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(n) or (f"in {n} days" if n > 0 else f"{-n} days ago")
    return f"{d:%a %b} {d.day}, {rel}"


def _date(d, today):
    return f"{d:%a %b} {d.day}" + (f" {d.year}" if d.year != today.year else "")


# a question about one entry, and one about how two stand to each other
ONE_THING = re.compile(r"^(?:(?:hey|ok|okay|so|um|uh|er|and|wait|right|well|please|jeeves|like)\b[\s,]*)*(?:when|whens|when's|what time|what time's|where|wheres|where's|what's the address|whats the address|"
                       r"will|is|what's|whats)\b", re.I)
MANY = re.compile(r"\b(?:any|all|every|how many|list|which of)\b", re.I)
RELATES = re.compile(r"\b(?:between|and|before|after|from|till|til|until|clash\w*|overlap\w*|run into|way of|in time|than|as well as)\b", re.I)


class DaySheet:
    def __init__(self, app, own):
        self.app, self.own, self.pick, self.not_it, self.shares = app, own, None, {}, {}

    def _evs(self, now, question=""):
        """Their events. A background calendar (holidays, candle times) only comes in when the question asks for it: kept on
        the page it made every day look taken, and buried the person's own things."""
        return self.own._events(now=now, quiet=bool(QUIET_ASK.search(question or "")))

    async def _said(self, question, who, now):
        """What ownfacts answers to a plain question, or None: one source of truth for both."""
        try:
            r = await self.own.answer(question, who, now)
            return r["answer"] if r else None
        except Exception:  # noqa: BLE001
            log.exception("day sheet: %s", question)
            return None

    def _calendar(self, now, question=""):
        today, evs = now.date(), self._evs(now, question)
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
            es = [e for e in evs if e.on(d)]
            its = [one(e, d) for e in es]
            al = plan.get(d)
            a = "" if al is None or i < 0 else " Alarm: none." if al["min"] < 0 else \
                f" Alarm {clock(datetime.combine(d, datetime.min.time()) + timedelta(minutes=al['min']))}."
            a += "".join(f" CLASH: {y.title} starts before {x.title} ends." for j, x in enumerate(es) for y in es[j + 1:]
                         if i >= 0 and x.end and not y.all_day and y.start < x.end)
            out.append(f"{_day(d, today)}: {'; '.join(its) if its else 'nothing, the whole day is free' if i >= 0 else 'nothing'}.{a}")
        out += self._between([e for e in evs if not e.all_day and today <= e.start.date() <= today + timedelta(days=7)], today)
        out += self._firsts(evs, now)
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
            out.append("BEFORE THAT: " + "; ".join(f"{t} " + ", ".join(f"{_date(e.start.date(), today)} ({(today - e.start.date()).days} days ago)" for e in es[-3:]) for t, es in list(old.items())[-20:]) + ".")
        return out

    @staticmethod
    def _between(evs, today):
        """The time between one thing's end and the next one's start, and what clashes: sums a small model gets wrong."""
        gaps, clash = [], []
        for i, a in enumerate(evs):
            for b in evs[i + 1:]:
                if b.start.date() == a.start.date() and a.end and b.start < a.end:
                    clash.append(f"{a.title} ({clock(a.start)} to {clock(a.end)}) and {b.title} (from {clock(b.start)}, {_span((b.start - a.start).total_seconds() / 60) if b.start > a.start else 'no time'} later) "
                                 f"on {_day(a.start.date(), today)}")
            b = next((b for b in evs[i + 1:] if a.end and b.start >= a.end), None)
            work = b and all(any(_stem(w) in WORK for w in _words(e.title)) for e in (a, b))
            if b and b.start - a.end <= timedelta(hours=48 if work else 16):
                n = (b.start - a.end).total_seconds() / 60
                gaps.append(f"{a.title} ends {a.end:%a} {clock(a.end)}, {b.title} starts {b.start:%a} {clock(b.start)}: " + (_span(n) if n else "no time"))
        return (["TIME BETWEEN: " + "; ".join(gaps) + "."] if gaps else []) + \
            ["CLASHES in the next 7 days: " + ("; ".join(clash) or "none") + "."]

    @staticmethod
    def _firsts(evs, now):
        today = now.date()
        days = [today + timedelta(days=i) for i in range(0, 8)]
        eve = [d for d in days if not any(e.on(d) and not e.all_day and (e.end or e.start + timedelta(hours=1)) > datetime.combine(d, datetime.min.time()) + timedelta(hours=18)
                                          for e in evs)]
        more = [today + timedelta(days=i) for i in range(0, AHEAD + 1)]
        free = [d for d in more if not any(e.on(d) for e in evs)]
        only = [(d, [e.title for e in evs if e.on(d)]) for d in more if d not in free and all(e.all_day for e in evs if e.on(d))]
        out = [f"DAYS WITH NOTHING ON in the next {AHEAD}: " + (", ".join(_day(d, today) for d in free[:8]) or "none") + "." +
               (" DAYS WITH ONLY AN ALL-DAY ENTRY: " + ", ".join(f"{_day(d, today)} ({', '.join(t[:2])})" for d, t in only[:5]) + "." if only else "") + " EVENINGS FREE in the next 7: " +
               (", ".join(_day(d, today) for d in eve) or "none") + "."]
        end = today + timedelta(days=6 - today.weekday())
        rest = [e for e in evs if not e.all_day and e.start > now and e.start.date() <= end]
        if rest:
            e = min(rest, key=lambda e: (e.start.time(), e.start))
            out.append(f"EARLIEST START in the rest of this week: {e.title}, {clock(e.start)} on {_day(e.start.date(), today)}.")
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
        wk = [e for e in evs if mon <= e.start.date() <= mon + timedelta(days=6) and e.end]
        if len(wk) > 1:
            e = max(wk, key=lambda e: e.hours())
            out.append(f"longest shift this week: {_day(e.start.date(), today)} ({e.hours():g} hours)")
        nxt = next((e for e in evs if e.start > now), None)
        if nxt:
            out.append(f"next shift: {_day(nxt.start.date(), today)}, {nxt.say(end=True)}")
        return ["WORK: " + "; ".join(out) + "." + (f" Next day without work: {_day(off, today)}." if off else "")]

    def entries(self, now, question=""):
        """[(what it's called, where)]: every calendar entry and open task once, soonest first; what a question may be about."""
        today, out = now.date(), {}
        evs = [e for e in self._evs(now, question) if -EARLIER <= (e.start.date() - today).days <= LATER]
        for e in [e for e in evs if e.start >= now] + [e for e in reversed(evs) if e.start < now]:
            out.setdefault(e.title, (e.place or "").split(",")[0][:30])
        tt = getattr(self.app, "ticktick", None)
        tasks = [(d["meta"].get("summary") or d["title"]) for d in tt.open_tasks()] if tt is not None else []
        return [(t, "task") for t in dict.fromkeys(tasks)][:25] + list(out.items())[:60]

    def picking(self, question, now):
        """(system, messages, max_tokens, entries) to ask which entry the question means when its words don't say so
        ("the foot doctor" for Chiropodist), or None: every word is in an entry already, or there is nothing to look for."""
        want = [w for w in Frame(question, now).content(GENERIC) if len(w) > 2 and w not in DAYS]
        if not want:
            return None
        ents = self.entries(now, question)
        m = self._matched(question, [t for t, _ in ents], now)
        if not ents or any(all(any(_same(w, t) for t in _words(n)) for w in want) and not (len(want) == 1 and loose(n, want)) for n in m):
            return None
        lst = "\n".join(f"{i}. {t}" + (f" ({p})" if p else "") for i, (t, p) in enumerate(ents, 1))
        return PICK, [{"role": "user", "content": f"{lst}\n\nThey said: {question}\nNumber:"}], 6, [t for t, _ in ents]

    def _matched(self, question, names, now=None):
        """{name: how many of the question's own words it has}, only the best: "the chemistry exam" is the midterm, not the lab."""
        f = Frame(question, now or datetime.now())
        ws = [w for w in f.content() if len(w) > 2 and w not in DAYS]
        got = {}
        for n in dict.fromkeys(names):
            ts = _words(n)
            k = {w for w in ws if any(_means(w, t, bool(COURSE.search(n))) for t in ts if len(t) > 1) or _stem(w) in {_stem(c) for c in CLASS_WORDS} and COURSE.search(n)}
            if k:
                got[n] = k
        # "Vet school open day" is not a trip to the vet: a word that only says what kind of school, talk or fair it is
        self.not_it = {n: k for n, k in got.items() if (x := NOT_IT.search(n)) and x.group(1).lower() in {t for w in k for t in _words(n) if _means(w, t)}
                       and not re.search(rf"\b{x.group(2)}", question, re.I)}
        got = {n: k for n, k in got.items() if n not in self.not_it}
        # each word goes to the names that have it and the most others
        best = set()
        for w in {w for k in got.values() for w in k}:
            top = max(len(k) for k in got.values() if w in k)
            best |= {n for n, k in got.items() if w in k and len(k) == top}
        out = {n: k for n, k in got.items() if n in best}
        two = RELATES.search(question)
        if self.pick and self.pick in list(names) and MANY.search(question):
            out.setdefault(self.pick, {"(meant)"})      # "do I owe any assignments": more than the one it picked
        elif self.pick and self.pick in list(names):      # the entry the model says is meant (picking)
            mine = got.get(self.pick) or set()
            out = {self.pick: mine or {"(meant)"}, **({n: k for n, k in out.items() if n != self.pick and k - mine} if two else {})}
        elif self.pick == "" and ONE_THING.search(question) and not two:
            # it says none is: an entry that shares a word ("Dentistry open day", "Landlord inspection") isn't it either
            self.shares = {n: k for n, k in out.items() if not all(any(_same(w, t) for t in _words(n)) for w in ws)}
            out = {n: k for n, k in out.items() if n not in self.shares}
        return out

    def _food(self, question, p, now=None):
        have = {i["name"]: i for i in p.items() if i["days_left"] is not None}
        return [have[n] for n in list(self._matched(question, have, now))[:3]]

    def _focus(self, question, now, page):
        """What the question most likely needs, said again at the end of the page, with the sums between the things it names."""
        q, today = question.lower(), now.date()
        evs = [e for e in self._evs(now, question) if -EARLIER <= (e.start.date() - today).days <= LATER]
        out, m = [], self._matched(question, [e.title for e in evs], now)
        unlike = {w for k in [*self.not_it.values(), *self.shares.values()] for w in k}
        mine = [e for e in evs if e.title in m]
        end = lambda e: e.end or e.start  # noqa: E731
        tail = lambda e: (f", at {e.place}" if e.place else "")  # noqa: E731
        seen, near = {}, []
        for e in mine:
            seen.setdefault(e.title, []).append(e)
        beside = re.search(r"\bday (after|before)\b(?! (?:tomorrow|yesterday))", q)
        soon = {t: next((e.start for e in es if e.start > now), datetime.max) for t, es in seen.items()}
        for t, es in sorted(seen.items(), key=lambda x: (-len(m[x[0]]), soon[x[0]]))[:5]:
            nxt = next((e for e in es if (e.days()[1] >= today if e.all_day else end(e) > now)), None)
            was = next((e for e in reversed(es) if (e.days()[1] < today if e.all_day else end(e) <= now)), None)
            s = []
            if nxt:
                s.append(f"next is {_day(nxt.start.date(), today)}, " + ((f"all day, until {_day(nxt.days()[1], today)}: {(nxt.days()[1] - nxt.start.date()).days + 1} days" if nxt.days()[1] > nxt.start.date() else "all day") if nxt.all_day else clock(nxt.start) + (f" to {clock(nxt.end)}" if nxt.end else "")) + tail(nxt))
                near.append(nxt)
                again = [e for e in es if e.start > nxt.start][:3]
                if again:
                    s.append("then " + ", ".join(_date(e.start.date(), today) + ("" if e.all_day else f" at {clock(e.start)}") for e in again))
            else:
                s.append("none coming up")
            if was:
                s.append(f"last was {_day(was.start.date(), today)}" + ("" if was.all_day else f" at {clock(was.start)}"))
            if nxt and not nxt.all_day and nxt.start > now and nxt.start - now < timedelta(days=3) and re.search(r"\b(?:how (?:long|many hours|soon)|till|til|until)\b", q):
                s.append(f"it starts in {_span((nxt.start - now).total_seconds() / 60)}")
            if nxt and not nxt.all_day and re.search(r"\b(?:before|after|time (?:for|to)|between|straight|rush|make it|in time|once|then|next|earlier)\b", q):
                day = [e for e in evs if e.start.date() == nxt.start.date() and not e.all_day and e is not nxt]
                a = max((e for e in day if end(e) <= nxt.start), key=end, default=None)
                b = min((e for e in day if e.start >= end(nxt)), key=lambda e: e.start, default=None)
                more = [e for e in day if a and e is not a and end(e) <= nxt.start]
                if more:
                    s.append("earlier that day: " + ", ".join(f"{e.title} at {clock(e.start)}" for e in more + [a]))
                s.append(f"before it that day: {a.title}, until {clock(end(a))}, so {_span((nxt.start - end(a)).total_seconds() / 60) or 'no time'} free in between" if a else "nothing else before it that day, so there is time before it")
                s.append(f"after it that day: {b.title}, from {clock(b.start)}" if b else "nothing after it that day")
            if nxt and re.search(OUT, q):
                w = next((x for x in page if x.startswith(_day(nxt.start.date(), today) + ": high")), None)
                r_ = re.search(r"(rain|snow) (?:\(later, not yet\) )?from (\d+:\d\d [AP]M) to (\d+:\d\d [AP]M)", w or "")
                if r_ and not nxt.all_day:
                    a_, b_ = (datetime.combine(nxt.start.date(), datetime.strptime(x, "%I:%M %p").time()) for x in r_.groups()[1:])
                    b_ += timedelta(days=1) if b_ <= a_ else timedelta()
                    ev_end = nxt.end or (nxt.start + timedelta(minutes=30))
                    s.append(f"at that time: {r_.group(1)}" if a_ < ev_end and nxt.start < b_ else f"at that time: dry, no {r_.group(1)}")
                s.append(f"weather that day: {w.split(': ', 1)[1]}" if w else "that day is past the end of the forecast, so its weather isn't known")
            if beside and nxt:
                d = nxt.start.date() + timedelta(days=1 if beside.group(1) == "after" else -1)
                its = "; ".join(e.say(end=True) for e in evs if e.on(d))
                s.append(f"the day {beside.group(1)} it is {_day(d, today)}: {its or 'nothing'}")
            out.append(f"{t}: " + "; ".join(s) + ".")
        firsts = [next((e for e in es if not e.all_day and e.start > now), None) for es in seen.values()]
        firsts = sorted((e for e in firsts if e), key=lambda e: e.start)
        words = set().union(*m.values()) if m else set()
        people = {w.lower() for e in evs for w in re.findall(r"\b([A-Z][a-z]+)(?:'s\b)|\b(?:with|and) ([A-Z][a-z]+)\b", e.title) for w in w if w}
        lost = [w for w in _words(q) if (w in people or PERSON.match(w)) and m and max(map(len, m.values())) >= 1 and
                not any(w in {_stem(t) for t in _words(t_)} | set(_words(t_)) for t_ in m if m[t_] - {w})]
        if lost and any(m[t_] - set(lost) for t_ in m) and not re.search(r"\b(?:and|or|between|before|after|from|till|til|until|than|first|to)\b", q):
            out.append(f"No entry of that kind is with \"{lost[0]}\": if that is who was meant, it is not on the PAGE.")
        if len(firsts) > 1:
            e = firsts[0]
            out.append(f"The first of these coming up: {e.title}, {_day(e.start.date(), today)} at {clock(e.start)}" + (f"; then {firsts[1].title}, {_day(firsts[1].start.date(), today)}." ))
        if re.search(r"\bhow many\b|\b(?:any|which|what) (?:more|other|days?)\b", q) and mine:
            mon = today - timedelta(days=today.weekday())
            for label, a, b in (("this week", mon, mon + timedelta(days=6)), ("next week", mon + timedelta(days=7), mon + timedelta(days=13)),
                                (f"in {today:%B}", today.replace(day=1), (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1))):
                es = [e for e in mine if a <= e.start.date() <= b]
                left = [e for e in es if e.start > now]
                out.append(f"Of these {label}: {len(es)}, of which {len(left)} still to come" + (f" ({', '.join(_date(e.start.date(), today) for e in left[:8])})" if left else "") + ".")
        if mine and re.search(r"\b(?:no|without|not got|haven't got|free of|off)\b", q):
            wk = re.search(r"\b(?:this|next) week\b", q)
            span = Frame(wk.group(0), now).days if wk else [today + timedelta(days=i) for i in range(8)]
            off = [d for d in span if not any(e.on(d) and not re.match(r"\W*(?:no|reading week|half term|break)\b", e.title, re.I) for e in mine)]
            on = [d for d in span if d not in off]
            what = wk.group(0) if wk else "in the next 7 days"
            out.append(f"Days without these {what}: " + (", ".join(_day(d, today) for d in off) or "none") + f". Days with them {what}: " + (", ".join(_day(d, today) for d in on) or "none") + ".")
            if wk:
                out += [f"All day {_day(e.start.date(), today)} to {_day(e.days()[1], today)}: {e.title}." for e in evs if e.all_day and e.days()[1] > e.start.date() and e.start.date() <= span[-1] and e.days()[1] >= span[0]]
        near.sort(key=lambda e: e.start)
        if 2 <= len(near) <= 4 and len({frozenset(m[e.title]) for e in near}) > 1:
            for a in near:                      # the ones on the same day, else the next two
                b = next((x for x in evs if x.title in m and m[x.title] != m[a.title] and not x.all_day and x.start > a.start and x.start.date() == a.start.date()), None)
                if b and not a.all_day:
                    gap = (b.start - end(a)).total_seconds() / 60
                    if re.search(r"\b(?:how long|hours|time|gap)\b", q) and re.search(r"\b(?:finish\w*|ends?|over|done|leav\w+|knock off|get off|out of)\b", q) and gap > 0:
                        out.insert(0, f"From the END of {a.title} ({clock(end(a))}) to the start of {b.title} ({clock(b.start)}): {_span(gap)}.")
                    elif re.search(r"\bhow long\b", q):
                        out.insert(0, f"From the start of {a.title} to the start of {b.title}: {_span((b.start - a.start).total_seconds() / 60)}.")
                    out.append(f"{_day(a.start.date(), today)}: {a.title} starts {clock(a.start)}" + (f" and ends {clock(a.end)}" if a.end else "") + f", {b.title} starts {clock(b.start)}. "
                               f"Start to start {_span((b.start - a.start).total_seconds() / 60)}; " +
                               (f"from the end of one to the start of the other {_span(gap)}, so there is time." if gap > 0 else "no time between them." if gap == 0 else
                                f"they CLASH: the second starts {_span(-gap)} before the first ends."))
                    break
            else:
                a, b = near[0], near[1]
                if not a.all_day and not b.all_day and re.search(r"\b(?:how long|long after|time|gap|hours)\b", q):
                    out.insert(0, f"From the end of {a.title} ({end(a):%a} {clock(end(a))}) to the start of {b.title} ({b.start:%a} {clock(b.start)}): {_span((b.start - end(a)).total_seconds() / 60)}.")
                n, over = (b.start.date() - a.start.date()).days, a.days()[1] - a.start.date() if a.all_day else timedelta()
                out.append(f"From {a.title} to {b.title}: {n} day{'s' if n != 1 else ''}" + (f"; from the end of {a.title} ({_day(a.days()[1], today)}): {n - over.days} days" if over else "") + ".")
        if near and re.search(r"\b(?:between now|before|until|till|til|after|since)\b", q):
            for stop in near:                   # "shifts before the midterm", "first class back after reading week"
                rest = [e for e in mine if m[e.title] != m[stop.title] and not e.all_day]
                pre = [e for e in rest if now < e.start and end(e) <= stop.start]
                last = datetime.combine(stop.days()[1], datetime.max.time()) if stop.all_day else end(stop)
                post = next((e for e in rest if e.start >= last), None)
                if rest:
                    out.append(f"Before {stop.title} ({_day(stop.start.date(), today)}), from now: {len(pre)} of the others" + (f" ({', '.join(e.title + ' ' + _date(e.start.date(), today) for e in pre[:8])})" if pre else "") + "." +
                               (f" The first of them after {stop.title}: {post.title}, {_day(post.start.date(), today)} at {clock(post.start)}." if post else ""))
        named = [d for d in DAYS if re.search(rf"\b{d}", q)] + [w for w in ("today", "tonight", "tomorrow", "yesterday") if re.search(rf"\b{w}\b", q)]
        past = re.search(r"\b(?:did|was|were|slept|ate|had)\b", q) and not re.search(r"\b(?:coming|going to|supposed|next|this)\b", q)
        days = sorted({Frame(("last " if past and w in DAYS else "") + w, now).days[0] for w in named})
        if days and re.search(r"\bthe day (?:after|before)\b(?! (?:tomorrow|yesterday|my|the))", q):
            step = timedelta(days=1 if "day after" in q else -1)
            days = sorted({*days, *(d + step for d in days)})
        if re.search(r"\bweekend\b", q):
            days = sorted({*days, *Frame(q, now).days})
            if today.weekday() >= 5 and not past:       # said on a Sunday, "at the weekend" is as likely the next one
                days += [d + timedelta(days=7) for d in days if d.weekday() >= 5]
        for d in days[:4]:
            out += [f"{x}" for x in page if x.startswith(_day(d, today) + ":")]
        for w in re.findall(rf"\b({'|'.join(DAYS)})s? night\b", q) if re.search(SLEPT, q) else []:
            m_ = next((re.search(rf"{w.title()} night \(woke ([^)]*)\): ([\d.]+ h)(?!.*{w.title()} night)", x) for x in page if x.startswith("SLEEP")), None)
            out.append(f"{w.title()} night's sleep: " + (f"{m_.group(2)} (woke {m_.group(1)})." if m_ else "not logged."))
        if re.search(SLEPT, q) and "last night" in q and not re.search(r"\bnight before\b|\bthan\b", q):
            woke = today - timedelta(days=1 if now.hour < 5 else 0)     # at 12:35 AM, last night is the one before
            m_ = next((re.search(rf"\(woke {re.escape(_day(woke, today))}\): ([\d.]+ h)", x) for x in page if x.startswith("SLEEP")), None)
            out.append(f"Last night's sleep (woke {_day(woke, today)}): " + (f"{m_.group(1)}." if m_ else "not logged."))
        without = re.search(r"\b(?:no|without|free of|(?:don'?t|not) have(?: any)?|haven'?t (?:got )?any|not got(?: any)?|not)\s+(class\w*|lectures?|seminars?|labs?|work\w*|shifts?)\b", q)
        if without and re.search(r"\bdays?\b", q):
            job = _stem(without.group(1)) in WORK or without.group(1).startswith("work")
            has = [e for e in evs if (any(_stem(w) in WORK for w in _words(e.title)) if job else
                                      COURSE.search(e.title) or any(_same(w, t) for w in ("class", "lecture", "seminar", "lab") for t in _words(e.title)))]
            if has:
                what, w_ = "NO WORK" if job else "NO CLASSES", Frame(q, now)
                span = [d for d in (w_.days if w_.span else [today + timedelta(days=i) for i in range(AHEAD + 1)]) if d >= today]
                none = [d for d in span if not any(e.on(d) for e in has)]
                out.insert(0, f"DAYS WITH {what}" + (f" {w_.label}" if w_.span else "") + ": " + (", ".join(_day(d, today) for d in none[:8]) or "none") + "." + (f" The first is {_day(none[0], today)}." if none else ""))
        if INDOORS.search(question):
            out[:0] = [x for x in page if x.startswith("BEDROOM") and ("yesterday" not in q or x.startswith("BEDROOM YEST")) and ("last night" not in q or x.startswith("BEDROOM LAST"))]
        wk = Frame(q, now) if not named and re.search(r"\bweek\b", q) else None
        count = wk.days if wk and wk.span else days
        if len(count) > 1 and re.search(r"\bhours?\b", q):
            sh = [(d, sum(e.hours() for e in evs if e.on(d) and e.start.date() == d and any(_stem(w) in WORK for w in _words(e.title)))) for d in count]
            out.insert(0, "WORK HOURS on those days: " + ", ".join(f"{_day(d, today)} {h:g}" for d, h in sh) + f"; together {sum(h for _, h in sh):g} hours.")
        hi = {}
        for d in days:
            x = next((re.search(r"high (-?[\d.]+)", x) for x in page if x.startswith(_day(d, today) + ": high")), None)
            if x:
                hi[d] = float(x.group(1))
        if len(hi) >= 2:
            a, b = sorted(hi, key=lambda d: -hi[d])[0], sorted(hi, key=lambda d: hi[d])[0]
            if hi[a] != hi[b]:
                out.append(f"{a:%A} ({_day(a, today)}) is WARMER than {b:%A} ({_day(b, today)}): {hi[a]:g} against {hi[b]:g}. {b:%A} is COLDER than {a:%A}.")
        if re.search(OUT, q) and not days and not near and not INDOORS.search(question):
            out += [x for x in page if x.startswith(_day(today, today) + ": high")]       # no day named: today
        if re.search(r"\b(?:warmest|hottest|coldest|chilliest|wettest|driest)\b", q):
            wx = [(float(m_.group(1)), x) for x in page for m_ in [re.match(r"\w{3} \w{3} \d+, [^:]*: high (-?[\d.]+)", x)] if m_]
            wk = re.search(r"\b(this|next) week\b", q)
            if wk:
                keep = {_day(d, today) for d in Frame(wk.group(0), now).days}
                wx = [x for x in wx if x[1].split(": ")[0] in keep]
            if wx:
                out += ["WARMEST in the forecast" + (f" for {wk.group(0)}" if wk else "") + ": " + max(wx)[1], "COLDEST: " + min(wx)[1], "The forecast ends there: later days aren't known."]
        if re.search(r"\b(?:first|next)\b.*\b(?:free|empty|clear)\b|\b(?:free|empty|clear)\b.*\bfirst\b", q):
            d = next((d for d in (today + timedelta(days=i) for i in range(1, AHEAD + 1)) if not any(e.on(d) for e in evs)), None)
            if d:
                out.append(f"FIRST DAY WITH NOTHING ON after today: {_day(d, today)}.")
        if re.search(r"\b(?:evenings?|nights?|after (?:six|seven|six ?pm|work|6|7))\b", q) and re.search(r"\b(?:free|empty|clear|nothing)\b", q):
            wk = re.search(r"\b(?:this|next) week\b", q)
            span = [d for d in Frame(wk.group(0), now).days if d >= today] if wk else [today + timedelta(days=i) for i in range(8)]
            eve = [d for d in span if not any(e.on(d) and not e.all_day and (e.end or e.start + timedelta(hours=1)) > datetime.combine(d, datetime.min.time()) + timedelta(hours=18) for e in evs)]
            out.append(f"EVENINGS WITH NOTHING AFTER 6 PM {wk.group(0) if wk else 'in the next 7 days'}, first to last: " + (", ".join(_day(d, today) for d in eve) or "none") + ".")
        if re.search(r"\b(?:longest|busiest|quietest|shortest|most on|the most)\b", q):
            wk = Frame("next week" if "next week" in q else "this week", now).days
            rows = [(d, [e for e in evs if e.on(d) and not e.all_day]) for d in wk]
            rows = [(d, es, (max(end(e) for e in es) - min(e.start for e in es)).total_seconds() / 60) for d, es in rows if es]
            if rows:
                out.append("LONGEST DAY, first thing to last: " + (lambda r: f"{_day(r[0], today)}, {clock(min(e.start for e in r[1]))} to {clock(max(end(e) for e in r[1]))}, {_span(r[2])}")(max(rows, key=lambda r: r[2])) + ". " +
                           "MOST THINGS ON: " + (lambda r: f"{_day(r[0], today)}, {len(r[1])}")(max(rows, key=lambda r: len(r[1]))) + ".")
        if re.search(SLEPT, q) and re.search(r"\b(?:better|worse|longer|more|less|than)\b", q):
            df = getattr(getattr(self.app, "mind", None), "datafacts", None)
            two = {d: v for d, v in (df.series("sleep", today - timedelta(days=1), today) if df is not None else [])}
            if len(two) == 2:
                a, b = two[today], two[today - timedelta(days=1)]
                out.append(f"LAST NIGHT {a:.1f} h, the night before {b:.1f} h: last night was {abs(a - b):.1f} h {'longer, so better' if a > b else 'shorter, so worse'}.")
        for rx, start in ((r"\b(?:free|empty|clear|nothing|off)\b", "DAYS WITH NOTHING"), (r"\b(?:earliest|first)\b", "EARLIEST"), (r"\b(?:work\w*|shifts?)\b", "WORK:"),
                          (r"\b(?:clash\w*|overlap\w*|double.?booked|same time)\b", "CLASHES"), (r"\b(?:between|gap|hours do i get)\b", "TIME BETWEEN"),
                          (r"\b(?:lost|lose|losing|drop\w*|gain\w*|weigh\w*|scales?)\b", "WEIGH-INS"), (SLEPT + r"|\bnights?\b.*\bhours?\b", "SLEEP"), (r".", "PRINTER"),
                          (MEAL, "MEALS"),
                          (r"\b(?:overdue|due|to do|tasks?|sort\w*|needs? doing|late|not done|haven'?t done|should'?(?:ve| have| of)|by now|forgot\w*|outstanding|missed|owe|assignments|homework|coursework|deadlines?)\b", "TASKS")):
            if re.search(rx, q) and not (start == "EARLIEST" and (mine or without)) and not (start == "SLEEP" and any("night's sleep" in x for x in out)) and \
                    not (start in ("DAYS WITH NOTHING", "MEALS") and re.search(FOOD, q)):
                if start == "MEALS" and "last night" in q:
                    out.append(f"\"Last night\" is the evening of {_day(today - timedelta(days=1), today)}.")
                out += [x for x in page if x.startswith(start)]
        if re.search(r"\b(?:get(?:ting)? up|be up|wake|up early|alarm|lie.?in|out of bed)\b", q):
            al = [(x.split(":")[0], m_.group(1)) for x in page for m_ in [re.search(r" Alarm:? ([^.]+)\.", x)] if m_]
            out.append("ALARMS: " + "; ".join(f"{d}: {a}" for d, a in al[:7]) + ".")
        out += self._weights(q, today)
        p = getattr(self.app, "pantry", None)
        if p is not None:
            if re.search(FOOD, q):
                got = sorted((i for i in p.items() if i["days_left"] is not None), key=lambda i: i["use_by"])
                by = lambda i: datetime.fromtimestamp(i["use_by"]).date()  # noqa: E731
                past = [i for i in got if i["days_left"] < 0]
                out.append("FOOD PAST ITS DATE (all of it): " + (", ".join(i["name"] for i in past) or "none") + ".")
                for d in (days or [today + timedelta(days=1), today + timedelta(days=7)])[-2:]:
                    if d >= today:
                        out.append(f"FOOD TO USE BY {_day(d, today)} (all of it): " + (", ".join(f"{i['name']} ({_day(by(i), today)})" for i in got if i not in past and by(i) <= d) or "none") + ".")
            for i in self._food(question, p, now):
                out.append(f"{i['name']} at home: use by {_day(datetime.fromtimestamp(i['use_by']).date(), today)}" + (", PAST it" if i["days_left"] < 0 else ", still in date") + ".")
        tt = getattr(self.app, "ticktick", None)
        if tt is not None:
            due = {(d["meta"].get("summary") or d["title"]): tt._due(d) for d in tt.open_tasks()}
            for n in list(self._matched(question, due, now))[:3]:
                t = due[n]
                out.append(f"Task \"{n}\": " + ("no date" if t is None else f"due {_day(t.date(), today)}" + (", OVERDUE" if t.date() < today else ", the latest it can be left")) + ".")
        if not mine and re.search(r"\b(?:when|whens|when's|what time|where|wheres|where's)\b", q):
            text = {_stem(w) for w in _words(" ".join(page))}
            gone = Frame(question, now).content({"should", "myself", "somebody", "someone", "said", "meant", "supposed", "actually"})
            gone = ([w for w in gone if w not in PLAIN] or gone)[-1:]       # "dermatologist appointment": the dermatologist
            gone = [w for w in gone if len(w) > 4 and _stem(w) not in text] or sorted(unlike)
            gone = [w for w in gone if _stem(w) not in WORK]
            if gone and not any("Task" in x or "at home" in x for x in out):
                out.append(f"Nothing on the PAGE is called \"{gone[0]}\". Don't give another entry in its place.")
        ate = re.search(r"\bhow many (\w+)(?: \w+)? (?:have|did|had) i (?:had|have|eaten|eat|drunk|drink)\b", q)
        if ate:                 # counted things aren't logged; "coffee with Sam" on the calendar isn't a coffee drunk
            out = [f"HOW MANY {ate.group(1)}: not logged (unknown)."] + [x for x in page if x.startswith("MEALS")]
        return [FOCUS, *dict.fromkeys(out)] if out else []

    def _weights(self, q, today):
        """"Since the end of January", "over December": the change in weight between the weigh-ins nearest those days."""
        df = getattr(getattr(self.app, "mind", None), "datafacts", None)
        if df is None or not re.search(r"\b(?:weigh\w*|lost|lose|losing|gain\w*|drop\w*|shift\w*|put on|scales?|heavier|lighter|pounds?|lbs)\b", q):
            return []
        m = re.search(r"\b(since|over|during|in|between|from)\b(?: the)?(?: (beginning|start|middle|end) of)?(?: last| this)? (january|february|march|april|may|june|july|august|september|october|november|december)\b", q)
        if not m:
            return []
        mo = "january february march april may june july august september october november december".split().index(m.group(3)) + 1
        first = today.replace(month=mo, day=1) if mo <= today.month else today.replace(year=today.year - 1, month=mo, day=1)
        last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        got = df.series("weight", first - timedelta(days=20), today)
        near = lambda d: min(got, key=lambda x: abs((x[0] - d).days), default=None)  # noqa: E731
        within = [x for x in got if first <= x[0] <= last]
        if m.group(1) in ("over", "during", "in"):
            a, b = (within[0], within[-1]) if len(within) > 1 else (near(first), near(min(last, today)))
        else:
            a = within[-1] if within and m.group(2) == "end" else near({"end": last, "middle": first + timedelta(days=14)}.get(m.group(2), first))
            b = got[-1] if got else None
        if not a or not b or a[0] == b[0]:
            return []
        n = b[1] - a[1]
        return [f"WEIGHT {m.group(0)}: {'UP' if n > 0 else 'DOWN'} {abs(n):.1f} lb, from {a[1]:.1f} on {_date(a[0], today)} to {b[1]:.1f} on {_date(b[0], today)}."]

    async def _weather(self, now):
        try:
            wx = await self.own.forecast()
        except Exception:  # noqa: BLE001
            wx = None
        if not wx:
            return []
        out, u, was = [], wx["unit"], None
        for x in wx["daily"][:7]:
            d = x["at"].date()
            if d < now.date():
                continue
            wet = self.own._wet(x, wx.get("rain_unit", "in"))
            hrs = [h["at"] for h in wx["hourly"] if h["at"].date() == d and h["at"] >= now - timedelta(hours=1) and self.own._wet(h, wx.get("rain_unit", "in"))]
            s = f"{_day(d, now.date())}: high {x.get('temperature'):g}{u}, low {x.get('templow'):g}{u}, " if x.get("temperature") is not None and x.get("templow") is not None \
                else f"{_day(d, now.date())}: "
            s += str(x.get("condition") or "").replace("partlycloudy", "partly cloudy").replace("-", " ")
            fall = "snow" if "snow" in str(x.get("condition") or "") else "rain"
            s += f", {fall} {'(later, not yet) ' if d == now.date() and hrs[0] > now else ''}from {clock(hrs[0])} to {clock(hrs[-1] + timedelta(hours=1))}" if hrs else f", {fall} likely" if wet else ", dry"
            t = x.get("temperature")
            if t is not None and was is not None:
                s += f", {abs(t - was):g} degrees {'warmer' if t > was else 'colder'} than {d - timedelta(days=1):%A}" if t != was else f", as warm as {d - timedelta(days=1):%A}"
            was = t
            out.append(s)
        return ["WEATHER OUTSIDE:", *out, "No forecast after that."] if out else []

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
                                                            for x in got) or "not logged (unknown)"))
            out.append("MEALS LOGGED: " + " | ".join(s) + ".")
            items = sorted((i for i in p.items() if i["days_left"] is not None), key=lambda i: i["days_left"])[:15]
            if items:
                out.append("FOOD AT HOME, use by: " + "; ".join(f"{i['name']} {_day(datetime.fromtimestamp(i['use_by']).date(), today)}" +
                                                                (" (PAST)" if i["days_left"] < 0 else "") for i in items) + ".")
        df = getattr(getattr(self.app, "mind", None), "datafacts", None)
        if df is not None:
            for name, metric, back, unit, dec in (("WEIGH-INS", "weight", 120, " lb", 1), ("SLEEP", "sleep", 10, " h", 1),
                                                  ("STEPS", "steps", 8, "", 0)):
                got = df.series(metric, today - timedelta(days=back), today)[-10:]
                if got and metric == "sleep":
                    out.append("SLEEP: " + "; ".join(f"{d - timedelta(days=1):%A} night (woke {_day(d, today)}): {v:.1f} h" for d, v in got) + ". Other nights: not logged." +
                               "".join(f" Under {n} h in the last 7 nights: {sum(1 for d, v in got if v < n and (today - d).days < 7)}." for n in (5, 6, 7, 8)))
                elif got:
                    out.append(f"{name}: " + "; ".join(f"{_day(d, today)}: {v:,.{dec}f}{unit}" for d, v in got) + ". Other days: not logged." +
                               ((f" LATEST {got[-1][1]:,.{dec}f}{unit}." + (" Change up to the latest: " + ", ".join(
                                   f"since {_date(d, today)} {'down' if v > got[-1][1] else 'up'} {abs(v - got[-1][1]):.{dec}f}{unit}" for d, v in got[:-1]) + "."
                                   if len(got) > 1 else "")) if metric == "weight" else ""))
                elif metric != "steps":
                    out.append(f"{name}: none logged.")
        return out

    def names(self, question, food=False, now=None):
        """Does the question name something on the page: food at home, a task, a calendar entry?"""
        p, tt = getattr(self.app, "pantry", None), getattr(self.app, "ticktick", None)
        now = now or datetime.now()
        try:
            have = [i["name"] for i in p.items()] if p is not None else []
            if not food:
                have += [d["meta"].get("summary") or d["title"] for d in tt.open_tasks()] if tt is not None else []
                have += [e.title for e in self._evs(now, question)]
        except Exception:  # noqa: BLE001
            return False
        return bool(self._matched(question, have, now))

    async def text(self, question, who, now=None, about=""):
        """(the page, is it about food or the body). about: the question before, when this one leans on it."""
        question = f"{question} {about}".strip()
        now = now or datetime.now()
        body = bool(BODY.search(question)) or self.names(question, food=True, now=now)
        indoors = bool(INDOORS.search(question))        # "how hot has it got in here": never the forecast
        # what changes with the minute and the question comes last: the model then keeps what it has already read of the page
        parts = [*self._calendar(now, question), *self._work(now),
                 *([] if indoors else await self._weather(now)), *self._tasks(now)]
        if body:
            parts += self._body(now)
        for label, q in (("BEDROOM TODAY", "how warm has my room been today?"), ("BEDROOM LAST NIGHT", "how warm was my room last night?"), ("BEDROOM YESTERDAY", "how warm was my room yesterday?"),
                         ("PRINTER", "is the printer still going?")):
            if label != "PRINTER" and not \
                    re.search(r"\b(?:room|bedroom|warm|hot|cold|cool|temp\w*|humid\w*|stuffy|chilly)\b", question, re.I):
                continue
            a = await self._said(q, who, now)
            if a and (label != "PRINTER" or re.search(r"\bprint", question, re.I) or self._matched(question, [a], now)):
                parts.append(f"{label}: " + re.sub(r"\bis paused\b", "is PAUSED (not printing now)", a))
        if indoors and not any(x.startswith("BEDROOM") for x in parts):
            parts.append("HOW WARM IT IS INDOORS: no reading.")
        parts.append(f"NOW: {now:%A %B} {now.day} {now.year}, {clock(now)}.")
        try:
            parts += self._focus(question, now, parts)
        except Exception:  # noqa: BLE001 - the page alone does
            log.exception("day sheet: focus")
        return "\n".join(parts), body


# ---- asking --------------------------------------------------------------------------------------------------------------
ABOUT_ME = re.compile(r"\b(?:i|i'm|im|i've|ive|i'll|i'd|me|my|mine|we|our|us|today|tonight|tomorrow|yesterday|this week|next week|weekends?|this month|"
                      r"mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur|(?<!the )sun(?! (?:rises?|sets?|goes|comes|up|down)))(?:day)?s?\b|\b(?:rain|snow|weather|forecast|umbrella|coat|overdue|fridge|print(?:er|ing)?|warmest|coldest)\w*\b", re.I)
RULES = """You answer {who}'s question about {who}'s own days. Everything known is on the PAGE below; it was made by a program and is correct.
- Use only the PAGE. Never guess. If the PAGE does not hold the answer, or the question is about another person's plans, about the world in general, or asks for advice, {none}.
- The question was spoken: ignore filler words, and match a sloppy or misheard word to the entry on the PAGE it must mean.
- An entry that only shares a word with the question is not the answer: a bank holiday is not a visit to the bank. Then it is not on the PAGE.
- Find the right day by its date and weekday. "This weekend" is the coming Saturday and Sunday. "Next" means after NOW.
- A task's "due" day is the latest it can be left. An OVERDUE task is late.
- "nothing" on a day means nothing is planned. "not logged" means unknown: say it isn't logged, never zero or none.
- Totals and durations are already worked out on the PAGE: use them.
- Answer every part of the question, in one or two short spoken sentences to {who} ("you"), naming the thing and its exact time, day, place or number. Only what was asked."""
PICK = """You are given someone's calendar entries and tasks, numbered, and something they said. Which entry do they mean? They may describe it, or use a nickname, its purpose, its place or the kind of person it is with.
Reply with its number only. Reply 0 if they don't mean one of these: they ask about a whole day, about something that isn't listed, about another person's plans, or an entry only shares a word with it."""
GENERIC = set("thing things stuff place bit time again still later next last first another other long many much hours hour days need needs get getting going doing done have head sort sorted "
              "early late free busy work working shift shifts morning afternoon evening night week weekend month weather rain raining cold warm sleep slept eat ate eaten food fridge weigh weight".split())
PLAIN = set("appointment appointments appt meeting visit class lesson session event thing booking".split())
NONE = "NOT ON THE PAGE"
# "when's the boiler man coming" is read straight off the page. For the rest the model copies the entries first: asked straight
# out it says "No, Wednesday will be colder than Tuesday", and forgets the second half of a double question
FOCUS = "MOST LIKELY WHAT IS ASKED ABOUT (from the PAGE):"
STRAIGHT = re.compile(r"^(?:(?:hey|ok|okay|so|um|uh|er|and|wait|right|well|please|jeeves|like)\b[\s,]*)*(?:when|whens|when's|what time|what day|who|who's|whos)\b(?!.*\b(?:and|or|first|last|"
                      r"after|before|between|longest|earliest|latest)\b)", re.I)


TWO_PART = re.compile(r"\band\b.*\b(?:what|what's|whats|how|when|who|who's|where|which|is|are|was|did|do|does|have|will)\b", re.I)


def order(question, page=""):
    """The ways to ask, first to last. "short": only what the question names and its sums, when code found them; quick, and
    a small model reads ten lines better than a hundred. "look": the page, copying what's needed first. "page": straight off it."""
    if TWO_PART.search(question or ""):
        return ("look", "short") if FOCUS in (page or "") else ("look", "page")       # the short page may hold only half of it
    rest = ("page", "look") if STRAIGHT.search(question or "") else ("look", "page")
    return ("short",) + rest[:1] if FOCUS in (page or "") else rest


def prompt(page, question, who, how="page", before=None):
    """(system, messages, max_tokens). before: the (question, answer) this one follows on from."""
    who = who or "the person"
    question = re.sub(r"\bwhat(?:'?s| is) it (?:doing|like)(?: out(?:side)?)?\b", "what's the weather", question, flags=re.I)
    look = how == "look"
    if how == "short" and "\nNOW: " in page:
        page = page[page.rindex("\nNOW: ") + 1:]
    sysm = RULES.format(who=who, none=f"{'write' if look else 'reply'} only {NONE}")
    if look:
        sysm += "\nWrite two lines. FACTS: the one to three entries from the PAGE you need, copied exactly but only the part you need, and any sum. ANSWER: what to say, agreeing with the FACTS."
    said = f"JUST BEFORE, {who} asked: {before[0]}\nYou said: {before[1]}\n\n" if before else ""
    return sysm, [{"role": "user", "content": f"PAGE\n{page}\n\n{said}QUESTION: {question}"}], 220 if look else 160


# only means something after the last question: "how long is that", "where is it", "and after that?"
# asked about an entry, without a word that says whose: "when's the foot doctor"
SOFT = re.compile(r"^(?:(?:hey|ok|okay|so|um|uh|er|and|wait|right|well|please|jeeves|like)\b[\s,]*)*(?:when's|whens|when is|when are|what time's|what time is|what times|where's|wheres|where is|"
                  r"what's the address|whats the address|who's|whos|which room|is the|is that)\b", re.I)
BARE_WH = re.compile(r"^(?:(?:and|so|ok|okay|but|oh)\b[\s,]*)*(?:where|what time|how long|who|which one|how far)\b(?!.*\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|today|tomorrow|tonight|yesterday|week|weekend|my|the)\b)"
                     r".{0,40}$", re.I)
FOLLOWS = re.compile(r"^(?=.{3,70}$)(?:(?:and|so|ok|okay|but|oh)\b[\s,]*)*(?:(?:how long|where|when|what time|what|who|which|is|does|do i|will|how)\b(?=.*\b(?:it|that|those|they|them|there|then|one)\b)|"
                     r"what'?s (?:the|its) (?:address|place|time|room)\W*$|(?:what|how) about\b|(?:after|before) that\b|(?:the )?(?:day|one) (?:after|before)\b)", re.I)
DOUBLE = re.compile(r"\b(?:and|or)\b.*\b(?:what|how|when|who|where|is|are|was|did|do|have|will)\b|\b(?:between|fortnight|over|during|since the)\b", re.I)      # more than one reading or part
WHICH_DAY = re.compile(r"^(?!.*\b(?:why|how come|lately|usually|better|worse)\b).*\b(?:which|what|what's|whats|when's|whens) (?:the |my )?(?:\w+ ){0,3}(?:days?|nights?|evenings?|mornings?|earliest|latest|longest|"
                       r"shortest|busiest|quietest)\b", re.I)
# what somebody else is up to isn't on the page, and a model finds something to say about it all the same
THEIRS = re.compile(r"\b(?:free|busy|around|available|off|awake|asleep|gaps?|got on|up to|finish(?:es|ed|ing)?|start(?:s|ed|ing)?|work(?:s|ed|ing)?)\b", re.I)
WHOSE = re.compile(r"\b(?:is|are|was|were|does|do|did|has|have|will|when's|whens|what's|whats|where's|wheres)\s+(?:(?:my|our|the)\s+)?"
                   r"(?!(?:i|we|you|it|there|my|our|the|this|that|any|next|first|last|time|on|got|a|an)\b)([a-z']+(?: [a-z']+)?)", re.I)
PERSON = re.compile(r"^(?:(?:mum|mom|mother|dad|father|wife|husband|partner|girlfriend|boyfriend|brother|sister|son|daughter|kids?|children|grandkids|grandchildren|grandson|"
                    r"granddaughter|housemates?|roommates?|flatmates?|parents?|friends?|boss|manager|neighbou?rs?|doctor|dr|everyone|anyone|somebody|someone|they|he|she)\b)", re.I)


AT_WORK = re.compile(r"\b(?:does|did|is|will|when's|whens)\s+(?!(?:i|we|you|it|my|our|the|there|any|this|that)\b)[a-z']+\s+(?:finish|start|leave|get off|at|going to|go to|back from|off)?\s*(?:work(?:ing)?|class(?:es)?|school|lectures?|uni|college)\b", re.I)


FREE_WHO = re.compile(r"\b(?:is|are|will)\s+(?!(?:i|we|you|it|there|my|our|the|this|that|any|anything|everything|nothing|next|today|tomorrow|tonight|\w+day|mornings?|afternoons?|evenings?|lunch\w*|"
                      r"weekends?)\b)[a-z']+\s+(?:be\s+)?(?:free|available|busy|around)\b|\b(?:what's|whats|what is|what are)\s+(?!(?:i|we|you|it|there|my|our|the|this|that|everyone|going)\b)[a-z']+\s+(?:doing|up to|got on|got planned)\b", re.I)


HOME = re.compile(r"\b(?:is|are|will|what time (?:does|will|is)|when (?:does|will|is))\s+(?:(?:mr|mrs|ms|dr|doctor)\b\.?\s*)?([a-z']+)\s+(?:going to |gonna )?(?:be (?:home|in|out|back|there|at)|in\b|out\b|home\b|back\b(?! on)|"
                  r"get (?:home|back|there|in|up)|gets? (?:home|back|there|in|up)|leave|leaves|go(?:es)? (?:to|home|out))", re.I)
NOBODY = set("i we you it there my our the this that any anything everything nothing next today tomorrow tonight lunch dinner work rain".split())


def theirs(question):
    """Is this about when another person is free, working or home ("are the grandkids free on Thursday")?"""
    q = (question or "").replace("’", "'")
    m = WHOSE.search(q)
    h = HOME.search(q)
    if h and re.search(r"\b(?:which|what) (?:room|building|hall)\b", q, re.I):       # "which room is stats in"
        h = None
    if AT_WORK.search(q) or FREE_WHO.search(q) or h and h.group(1).lower() not in NOBODY and h.group(1).lower() not in DAYS:
        return True
    return bool(m and THEIRS.search(q[m.end(1) - len(m.group(1).split()[-1]) - 1:]) and (PERSON.search(m.group(1)) or someone_else(q) and not
                re.search(r"\b(?:i|i'm|i've|me|we)\b", q, re.I)))


def wants(question, own=None, now=None):
    """Could this be about someone's own days? The model says when it isn't."""
    q = question or ""
    if not 4 <= len(q) <= 400 or theirs(q):
        return False
    if ABOUT_ME.search(q) or SOFT.search(q):
        return True
    return bool(own) and DaySheet(own.app, own).names(q, now=now)


def plain(page):
    """What the page's short end says when it is one line that code already put in words (the printer), or None."""
    tail = (page or "").partition(FOCUS + "\n")[2].strip().split("\n")
    return re.sub(r"is PAUSED \(not printing now\)", "is paused", tail[0][9:]) if len(tail) == 1 and tail[0].startswith("PRINTER: ") else None


def absent(page):
    """The name the question asks for that nothing on the page has (see _focus), or None."""
    m = re.search(r'^Nothing on the PAGE is called "([^"]+)"', page or "", re.M)
    return m.group(1) if m else None


CLOCK = re.compile(r"\b(\d{1,2})(?::(\d\d))?\s*([ap])\.?m\b", re.I)
NUM = re.compile(r"(?<![\d.:])\d+(?:[.:]\d+)?")


def _times(s):
    return {(int(h), int(m or 0), x.lower()) for h, m, x in CLOCK.findall(s)}


def backed(answer, page, question=""):
    """Is every time, weekday and number in the answer on the page (or in the question)? A small count may be the model's own."""
    src = page + " " + question
    if set(re.findall(r"\b(mon|tue|wed|thu|fri|sat|sun)(?:day|sday|nesday|rsday|urday)\b", answer.lower())) - set(re.findall(r"\b(mon|tue|wed|thu|fri|sat|sun)", src.lower())):
        return False
    if _times(answer) - _times(src):
        return False
    have = {n.lstrip("0") or "0" for n in NUM.findall(src.replace(",", ""))}
    return all((n.lstrip("0") or "0") in have or n.isdigit() and int(n) <= 10 for n in NUM.findall(CLOCK.sub(" ", answer).replace(",", "")))


def read(text, page=None, question="", how="page"):
    """The answer in the model's reply, or None: it says the page doesn't hold it, or it says a number that isn't there."""
    t = (text or "").strip()
    if how == "look":
        m = re.search(r"ANSWER:\s*(.+)", t, re.S)
        t = m.group(1).strip() if m else ""
    t = " ".join(x for x in re.split(r"(?<=[.!?])\s+", t) if not re.search(r"\bPAGE\b", x) or NONE in x.upper())       # the page is ours, not something to mention
    if not t or NONE in t.upper() or re.search(r"\b(?:had|has|is|was|are|the|a|an|at|on|from|to|and|of)$", t) or page is not None and not backed(t, page, question):
        return None
    return re.sub(r"^(Yes|No) (?=(?:it|you|your|the|there|that|they|this|nothing|today|tomorrow|tonight|\w+day)\b)", r"\1, ", t, flags=re.I)
