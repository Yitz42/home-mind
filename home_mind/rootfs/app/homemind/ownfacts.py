"""Answers from the asker's own schedule and logs, worked out by code: the alarm, when to leave, what's on, work hours and
days off, the forecast, tasks due, meals eaten, food to use up, how warm the room got.

Given the right notes for each of these, a small model still read out the time of the day's first event as the alarm, said
"you ate nothing yesterday" when nothing was logged, and gave the day's calendar as the list of
tasks due. There is one right answer to each and code can work it out, so no model is asked.

How a question is read, the same way for every source:
  1. Is it a question about now, before or ahead, that asks for a fact? Why, how-to, should, commands: not ours.
  2. The time it is about is taken out (Frame: "tomorrow afternoon", "this week", "last night", "Friday").
  3. What is left must be all accounted for: words of the source ("alarm", "umbrella") or words of the asker's own data
     (an event's title). One word that is neither ("the spring semester", "Dana") and the question goes to the brain, as
     before. So a source never answers a question that only shares a word with it.
An empty log is said as an empty log, never as a fact ("nothing logged", not "you ate nothing").
"""
import json
import logging
import re
import time
from datetime import date, datetime, timedelta

log = logging.getLogger("homemind.ownfacts")

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WD = "|".join(WEEKDAYS)
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
PARTS = {"morning": (5, 12), "afternoon": (12, 17), "evening": (17, 22), "night": (18, 24), "noon": (12, 13)}
NUM = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}

LEAD = re.compile(r"^(?:(?:hey|ok|okay|so|um|uh|and|please|jeeves|hi|hello)\b[\s,]*)*"
                  r"(?:(?:can|could|would|will) you (?:please )?(?:tell me|check|see|remind me)|tell me|remind me|check|"
                  r"do you know|i(?:'d| would) like to know|i wonder|i forgot|any idea|quick question[,:]?)?\s*(?:if|whether)?\s*", re.I)
QUESTION = re.compile(r"^(?:what|what's|whats|when|when's|whens|which|where|where's|who|how|how's|is|are|am|do|does|did|will|"
                      r"have|has|any|anything|was|were|should i (?:bring|take|wear)|next|last|show me|list|read me|give me|would)\b|\?\s*$", re.I)
# not a request for one of these facts, whatever words it shares with them
NOT_FACT = re.compile(r"^about\b|\b(?:why|how (?:do|does|did|can|could|should|would) (?:i|you|we|it|they|the|an?|my|alarms?|\w+s)\b(?!.*\b(?:sleep|weigh)\b)|"
                      r"how to|should (?:i|we)(?! (?:bring|take|wear|leave|head|set off|be (?:out|off)))|could i|can i|would (?:it|you|i)|recommend|suggest|"
                      r"better|worse|best|worst|normal|healthy|mean|means|worth|explain|difference|usually|typically|normally|"
                      r"always|average|history of|ideas?|plan (?:my|a|an|our)|help)\b", re.I)
TWO = re.compile(r"(?:,|\band\b|;|\?)\s*(?:what|when|where|who|how|is|are|do|does|did|will)\b.+", re.I)
# a sum over the calendar that the words alone don't give ("the day after the dentist", "how many shifts are left", "time for a
# haircut before work"): the day sheet's (daysheet.py)
# "Vet school open day" is not a trip to the vet: the first word only says what kind of school, talk or fair it is
NOT_IT = re.compile(r"\b(\w+) (school|college|open day|conference|convention|workshop|fair|fundraiser|museum|exhibition|show|talk|webinar|course)\b", re.I)

# "the thing with the rationalists", "that dentist thing": the name isn't known, so an entry whose name has more to it is the one
VAGUE = re.compile(r"\b(?:thing|thingy|event) (?:with|for|about|at) (?:the |my |our |those |that |all the )?\w|"
                   r"\b(?:the|that|this|my|our) (?:\w+ ){1,3}(?:thing|thingy|event)\b", re.I)


def loose(title, words):
    """Is there much more to this entry's name than these words? Who it's with, where and in brackets don't count."""
    head = re.split(r"[,(:]| with | at ", title or "")[0]
    return sum(1 for t in _words(head) if len(t) > 2 and t not in ("the", "and", "for", "mrs") and not any(_same(w, t) for w in words)) >= 2


SUM = re.compile(r"\bhow many \w+(?: \w+)? (?:have|did|had) i (?:had|have|eaten|eat|drunk|drink)\b|"
                 r"\b(?:day|night|morning|evening|week)s? (?:after|before) (?!tomorrow\b|yesterday\b|that\b|this\b|next\b|last\b|today\b)\w|"
                 r"\bhow many\b.*\b(?:left|remaining|to go|before|more)\b|\b(?:have i|do i have|is there|got|enough) (?:got )?(?:the )?time (?:for|to)\b(?!.*\bat\b)", re.I)

STOP = set("""a an the my our your me i i'm im i've we we're us you it its it's is are am was were be been being do does did doing done
have has had having got get gets getting go goes going to of at on in for from by with about and or if there that this these those
what what's whats when when's whens which where where's who whose how how's will would can could may any anything something
some much many long next last first upcoming coming up time times day days date hour hours minute minutes week weeks month until till
til before after again now right please so just still ever then than as else also exactly currently left more already
scheduled schedule plan planned happening set thing things supposed need start starts starting begin begins starting end ends
ending finish finishes over have's gonna i'll we'll s ll re ve d m o'clock am pm total altogether see seeing meet attend visit booked come comes coming arrive arrives arriving man guy""".split())


OTHER_PERSON = re.compile(r"\b(?:did|does|do|is|are|has|have|was|will)\s+(?!(?:i|we|my|our|you|it|the|there|a|an|this|that|any|these|those|your|its|not|me|"
                          r"sleep|steps|weight|today|last)\b)[a-z]+(?:'s)?\s+(?:sleep|slept|weigh\w*|eat|ate|walk\w*|run|ran|work\w*|train\w*|exercis\w*|lift\w*|"
                          r"have|get|got|go|do|doing)\b|\b(?:his|her|their|he|she|they)\b|\b(?!(?:it|that|what|how|who|when|where|here|there|let|today|"
                          r"yesterday|tomorrow|tonight|night|week|month|year|morning|evening|day)'s)[a-z]+'s\s+(?:sleep|weight|steps|workouts?|protein|calories|heart|hrv|"
                          r"readiness|recovery|bedtime|body)\b", re.I)


def someone_else(question):
    """Is this about another person's body or habits ("how did Priya sleep?")? The readings here are the asker's."""
    return bool(OTHER_PERSON.search((question or "").replace("’", "'")))


def _words(s):
    s = (s or "").lower().replace("’", "'")
    s = re.sub(r"'s\b|s'(?=\s|$)", lambda m: "" if m.group(0) == "'s" else "s", s)
    return re.findall(r"[a-z0-9]+", s)


def _stem(w):
    for a, b in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if w.endswith(a) and len(w) - len(a) >= 3 and not w.endswith("ss"):
            w = w[:-len(a)] + b
            return w[:-1] if a in ("ing", "ed") and len(w) > 3 and w[-1] == w[-2] and w[-1] not in "ls" else w      # swimming -> swim
    return w


def _same(a, b):
    """The same word, allowing for its ending and a misheard or misspelt letter in a long one ("therapy", "Theropy")."""
    if a == b or _stem(a) == _stem(b) or "work" not in (a, b) and (min(len(a), len(b)) >= 4 and max(len(a), len(b)) >= 7 and
                                          (a.startswith(b) or b.startswith(a))):      # "chem" and "chemistry"
        return True
    if any(x.endswith(("ing", "ed")) and _stem(x) + "e" == y for x, y in ((a, b), (b, a))):      # "the baking" and "Bake for the sale"
        return True
    if min(len(a), len(b)) < 5 or a[0] != b[0]:
        return False
    from .hearing import alike
    return alike(a, b) >= 0.86


def clock(dt):
    s = dt.strftime("%I:%M %p").lstrip("0")
    return s


def daytext(d, today, name=True):
    """'today (Tue Dec 22)', 'Friday Dec 25': always with the date, so a wrong day can be heard."""
    near = {0: "today", 1: "tomorrow", -1: "yesterday"}.get((d - today).days)
    long = f"{d:%A %b} {d.day}"
    return f"{near} ({d:%a %b} {d.day})" if near and name else long


def _cap(s):
    return s[:1].upper() + s[1:]


def _and(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _span(minutes):
    m = int(round(minutes))
    if m < 1:
        return "now"
    if m < 60:
        return f"{m} minute{'s' if m != 1 else ''}"
    h, r = divmod(m, 60)
    if h >= 48:
        return f"{round(h / 24)} days"
    return f"{h} hour{'s' if h != 1 else ''}" + (f" {r} min" if r else "")


# ---- when ----------------------------------------------------------------------------------------------------------------
class Frame:
    """The time a question is about: its days, how to say it, the hours of the day if it names some, and the question
    without those words."""

    def __init__(self, q, now):
        self.now, self.today = now, now.date()
        self.days, self.label, self.part, self.at, self.span = [], "", None, None, False
        self.past = bool(re.search(r"\b(?:did|was|were|last|yesterday|ago|had|ate|slept|went)\b", q, re.I))
        # ("what have I got on Friday?" is about the one coming)
        t = " " + q.lower().replace("’", "'") + " "
        T = self.today

        def take(rx):
            nonlocal t
            m = re.search(rx, t)
            if m:
                t = t[:m.start()] + " " + t[m.end():]
            return m

        def week(mon, a=0, b=6):
            return [mon + timedelta(days=i) for i in range(a, b + 1)]
        mon = T - timedelta(days=T.weekday())
        early = now.hour < 4             # just past midnight "tomorrow" may mean the day about to start: both are said
        self.late = False
        if take(r"\b(?:the )?last night\b|\bovernight\b"):
            self.days, self.label, self.part, self.past = [T], "last night", "last night", True
        elif take(r"\btonight\b|\bthis evening\b"):
            self.days, self.label, self.part = [T], "tonight", (17, 24)
        elif take(r"\bthis morning\b"):
            self.days, self.label, self.part = [T], "this morning", PARTS["morning"]
        elif take(r"\bthis afternoon\b"):
            self.days, self.label, self.part = [T], "this afternoon", PARTS["afternoon"]
        elif take(r"\b(?:the )?day after tomorrow\b"):
            self.days = [T + timedelta(days=2)]
        elif take(r"\btomorrow(?:'s)?\b"):
            self.days, self.late = [T + timedelta(days=1)], early
        elif take(r"\b(?:the )?day before yesterday\b"):
            self.days, self.past = [T - timedelta(days=2)], True
        elif take(r"\byesterday(?:'s)?\b"):
            self.days, self.past = [T - timedelta(days=1)], True
        elif take(r"\b(?:today(?:'s)?|so far)\b"):
            self.days = [T]
        elif m := take(r"\b(this|next|last|over the|on the|the)? ?weekend\b"):
            sat = mon + timedelta(days=5)
            k = (m.group(1) or "").strip()
            sat += timedelta(days=7 if k == "next" else -7 if k == "last" or (self.past and T < sat) else 0)
            self.days, self.label, self.span = [sat, sat + timedelta(days=1)], ("last" if k == "last" else "next" if k == "next" else "this") + " weekend", True
        elif take(r"\b(?:the )?rest of (?:the|this) week\b"):
            self.days, self.label, self.span = week(mon, T.weekday()), "the rest of this week", True
        elif take(r"\bnext week\b"):
            self.days, self.label, self.span = week(mon + timedelta(days=7)), "next week", True
        elif take(r"\blast week\b"):
            self.days, self.label, self.span, self.past = week(mon - timedelta(days=7)), "last week", True, True
        elif take(r"\bthis (?:whole |entire )?week\b|\bthe week\b"):
            self.days, self.label, self.span = week(mon), "this week", True
        elif m := take(r"\b(?:in|the next|next|the coming) (\d+|(?:a )?couple(?: of)?|(?:a )?few|a|an|one|two|three|four|five|six|seven|ten) (days?|weeks?)\b"):
            n = 2 if "couple" in m.group(1) else 3 if "few" in m.group(1) else NUM.get(m.group(1)) or (1 if m.group(1) in ("a", "an") else int(m.group(1)))
            n = min(n * (7 if m.group(2).startswith("week") else 1), 60)
            if m.group(0).strip().startswith("in"):
                self.days = [T + timedelta(days=n)]
            else:
                self.days, self.label, self.span = [T + timedelta(days=i) for i in range(n)], f"the next {n} days", True
        elif m := take(rf"\b(?:on )?(this|next|last|past)? ?({WD})s?\b"):
            i, k = WEEKDAYS.index(m.group(2)), m.group(1)
            ahead = (i - T.weekday()) % 7
            if k in ("last", "past") or (self.past and not k):
                self.days, self.past = [T - timedelta(days=(T.weekday() - i) % 7 or 7)], True
            else:                        # "next Friday" is said both ways: the coming one, unless that is today or tomorrow
                self.days = [T + timedelta(days=ahead + (7 if k == "next" and ahead < 2 else 0))]
        elif m := take(r"\b(?:on )?(?:the )?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?\b") or \
                take(r"\b(?:on )?the (\d{1,2})(?:st|nd|rd|th)\b"):
            try:
                if m.lastindex == 2:
                    d = date(T.year, MONTHS[m.group(1)], int(m.group(2)))
                    if (d - T).days < -180:
                        d = d.replace(year=T.year + 1)
                else:
                    d = T.replace(day=int(m.group(1)))
                    if d < T and not self.past:
                        d = (T.replace(day=1) + timedelta(days=32)).replace(day=int(m.group(1)))
                self.days = [d]
            except ValueError:
                pass
        if self.part is None and (m := take(r"\b(?:in the |at |by |around )?(morning|afternoon|evening|night|noon)\b")):
            self.part = PARTS[m.group(1)]
        if m := take(r"\b(?:at|around|by|after|before) (\d{1,2})(?::(\d\d))? ?(am|pm|a\.m\.|p\.m\.)?(?= |\?|$)"):
            h = int(m.group(1))
            if h <= 23:
                if m.group(3):
                    h = h % 12 + (12 if m.group(3).startswith("p") else 0)
                elif h < 7:
                    h += 12              # "free at 3": the afternoon
                elif h < 12 and isinstance(self.part, tuple) and self.part[0] >= 17:
                    h += 12              # "at 7:45 sunday evening"
                self.at = (h, int(m.group(2) or 0))
        self.rest = re.sub(r"\s+", " ", t).strip()
        if len(self.days) == 1 and not self.label:
            self.label = daytext(self.days[0], T)
        if self.late:                    # the day that has just begun, and the one after it
            self.days = [T, T + timedelta(days=1)]

    @property
    def explicit(self):
        return bool(self.days)

    def content(self, extra=()):
        """The words that aren't about time and aren't filler: what the question is about."""
        return [w for w in _words(self.rest) if w not in STOP and w not in extra and not w.isdigit()]


# ---- the calendar --------------------------------------------------------------------------------------------------------
_END = re.compile(r"(\d{1,2}:\d\d [AP]M) to (?:(\w+ \w+ \d{1,2} \d{4}) )?(\d{1,2}:\d\d [AP]M)")
_DEPT = re.compile(r"([A-Z]{2,5}) ?\d{2,4}\b")             # the department in a course's name
_LOC = re.compile(r", at ([^.]+?)\.(?:\s|$)")


class Event:
    def __init__(self, start, last, d):
        self.start, self.d, m = start, d, d["meta"]
        self.title = m.get("summary") or d["title"]
        self.all_day = bool(m.get("all_day"))
        self.last = last                                        # an all-day event's last day
        self.end = None
        body = d["body"] or ""
        x = _END.search(body)
        if x and not self.all_day:
            day = datetime.strptime(x.group(2), "%A %b %d %Y").date() if x.group(2) else start.date()
            self.end = datetime.combine(day, datetime.strptime(x.group(3), "%I:%M %p").time())
        loc = _LOC.search(body)
        self.place = loc.group(1) if loc else ""
        self.text = body

    def days(self):
        a, b = self.start.date(), (self.last if self.all_day else (self.end or self.start).date()) or self.start.date()
        return a, b

    def on(self, d):
        return self.start.date() == d if not self.all_day else self.days()[0] <= d <= self.days()[1]

    def hours(self):
        return (self.end - self.start).total_seconds() / 3600 if self.end else 0.0

    def say(self, end=False):
        if self.all_day:
            return f"{self.title} (all day)"
        return f"{clock(self.start)}" + (f" to {clock(self.end)}" if end and self.end else "") + f" {self.title}"


WORK = {"work", "shift"}
CLASS_WORDS = {"class", "classe", "lecture", "course"}
AGENDA = set("calendar agenda diary schedule event session appointment meeting plan happen commitment obligation booked booking look looking like "
             "everything busy day".split())
WORK_OUT = re.compile(r"\bwork(?:ing|ed|s)?[ -]?outs?\b|\bwork(?:s|ing)? on\b", re.I)


class OwnFacts:
    """answer(question, who, now) -> {"answer", "kind", ...} or None (the usual case: the brain answers)."""

    WX_KEEP = 1200                    # seconds a forecast is kept

    def __init__(self, app):
        self.app = app
        self._wx = (0.0, None)

    async def answer(self, question, who=None, now=None):
        now = now or datetime.now()
        q = re.sub(r"\s+", " ", (question or "").replace("’", "'")).strip()
        if not 4 <= len(q) <= 160:
            return None
        lead = LEAD.match(q).group()
        body = re.sub(r"^what(?: do|'re| are) my (?:work(?:ing)? )?hours\b(?: (?:come|add up|amount) to)?", "how many hours do i work", q[len(lead):].strip(), flags=re.I)
        if not body or not (QUESTION.search(body) or lead.strip()) or NOT_FACT.search(body) or SUM.search(body) or \
                TWO.search(re.sub(r",\s*am i (?:free|available)\b", " am i free", body, flags=re.I)):
            return None
        f = Frame(body.strip(" ?.!"), now)
        for fn in (self._alarm, self._drive, self._leave, self._weather, self._tasks, self._food, self._meals, self._printer, self._room,
                   self._calendar):
            try:
                r = fn(body, f, who)
                r = await r if hasattr(r, "__await__") else r
            except Exception:  # noqa: BLE001 - a source that fails: the brain answers
                log.exception("own facts: %s", fn.__name__)
                r = None
            if r:
                return dict(r, kind=fn.__name__[1:])
        return None

    # ---- the wake alarm ------------------------------------------------------------------------------------------------
    def _alarm_days(self, now):
        """[{date, min, event, start...}] from the wake alarm's own plan, or None when it isn't running."""
        wa = getattr(self.app, "wake_alarm", None)
        if wa is None or not getattr(wa, "enabled", False):
            return None
        plan = getattr(wa, "days", None)
        return [d for d in plan if d["date"] >= now.date()] if plan else None

    async def _alarm(self, q, f, who):
        if f.past and not re.search(r"\blast\b.*\bset\b", q, re.I):
            return None
        if not re.search(r"\b(?:alarms?|wak(?:e|ing) (?:me )?up|woken(?: up)?|wake me|get(?:ting)? up|be up|up by)\b", q, re.I) or \
                not re.search(r"^(?:what|when|which|is|do|am|will|how (?:early|late|long)|any|my|next)\b", q, re.I):
            return None
        left = f.content({"alarm", "alarms", "wake", "waking", "woken", "up", "off", "early", "late", "ring", "ringing", "goes", "have", "clock",
                          "tomorrow", "work"})
        if left:                                            # "the alarm company", "the smoke alarm", "Dana's alarm"
            return None
        wa = getattr(self.app, "wake_alarm", None)
        if getattr(wa, "enabled", False) and getattr(wa, "days", 0) is None:      # just started: the plan isn't made yet
            await wa.tick()
        days = self._alarm_days(f.now)
        if not days:
            return None

        def one(d):
            t = clock(datetime.combine(d["date"], datetime.min.time()) + timedelta(minutes=d["min"]))
            return f"{t} for {d['event']} at {clock(d['start'])}"
        if f.explicit and not f.late:
            got = [d for d in days if d["date"] in f.days]
            if not got:
                return {"answer": f"I only plan the alarm {len(days)} days ahead, so {f.label} isn't set yet."} \
                    if f.days[0] > days[-1]["date"] else None
            if len(got) == 1:
                d = got[0]
                w = daytext(d["date"], f.today)
                past = d["min"] >= 0 and datetime.combine(d["date"], datetime.min.time()) + timedelta(minutes=d["min"]) <= f.now
                return {"answer": f"No alarm {w}: nothing before 2 PM on your calendar." if d["min"] < 0 else
                        f"{_cap(w)}: {one(d)}." + (" It has already gone off." if past else "")}
            return {"answer": "; ".join(f"{d['date']:%a}: " + (one(d) if d["min"] >= 0 else "no alarm") for d in got) + "."}
        nxt = next((d for d in days if d["min"] >= 0 and
                    datetime.combine(d["date"], datetime.min.time()) + timedelta(minutes=d["min"]) > f.now), None)
        if nxt is None:
            return {"answer": f"No alarm is set for the next {len(days)} days: nothing before 2 PM on your calendar."}
        return {"answer": f"Your alarm is set for {one(nxt).replace(' for ', f' {daytext(nxt["date"], f.today)}, for ', 1)}."}

    # ---- when to leave ---------------------------------------------------------------------------------------------------
    def _travel(self, e):
        from .wakealarm import travel
        o = getattr(getattr(self.app, "wake_alarm", None), "_int", lambda k, d: d)
        return travel({"summary": e.title, "location": e.place, "description": e.text}, o("wake_alarm_work_minutes", 20),
                      o("wake_alarm_class_minutes", 12))

    def _next_out(self, f, words=()):
        """The next timed event to be there for in person (that has these words)."""
        for e in self._events(ahead=True, now=f.now):
            if e.all_day or e.start <= f.now or (f.explicit and e.start.date() not in f.days) or not self._has(e, words):
                continue
            tr, kind = self._travel(e)
            if kind != "online":
                return e, tr
        return None, 0

    def _leave(self, q, f, who):
        if f.past or not re.search(r"\b(?:leave|leaving|head out|heading out|be out the door|set off|get going)\b", q, re.I) or \
                not re.search(r"^(?:what|when|how long|how soon|do i|should i|what's)\b", q, re.I) or \
                re.search(r"\b(?:cold|warm|hot|rain|weather|bring|wear)\b", q, re.I):
            return None
        words = f.content({"leave", "leaving", "head", "heading", "out", "door", "off", "house", "home", "going", "should", "soon", "have", "set"})
        e, tr = self._next_out(f, words)
        if e is None:
            return None
        go = e.start - timedelta(minutes=tr)
        away = (go - f.now).total_seconds() / 60
        s = f"Leave by {clock(go)} {daytext(go.date(), f.today)} for {e.title} at {clock(e.start)}, allowing {tr} minutes to get there"
        return {"answer": s + (f". That's {'in ' + _span(away) if away >= 1 else 'now'}." if away < 36 * 60 else ".")}

    def _drive(self, q, f, who):
        """"How far is it to work?": the minutes the wake alarm allows for it, said as that (it isn't a distance), unless
        a note says more."""
        if f.past or not re.search(r"^how (?:far|long|many (?:minutes|miles))\b.{0,30}\b(?:to (?:get to )?(?:my )?work|commute)(?: from (?:here|home))?\W*$", q, re.I) or \
                re.search(r"\b(?:until|till|before|have to|need to|shift|walk|bike|biking|walking|bus)\b", q, re.I):
            return None
        wa = getattr(self.app, "wake_alarm", None)
        if not getattr(wa, "enabled", False):
            return None
        st = getattr(getattr(self.app, "mind", None), "store", None)
        for r in st.db.execute("SELECT title, body FROM items WHERE status='active' AND source NOT IN ('home', 'automations') AND "
                               "(body LIKE '%work%' OR body LIKE '%commute%') ORDER BY created DESC LIMIT 400") if st is not None else ():
            if re.search(r"\b(?:work|commute)\b", r["body"], re.I) and re.search(r"\b(?:drive|commute|away|far|get to)\b", r["body"], re.I) and \
                    re.search(r"\d\s*-?\s*(?:miles?|mi|km|minutes?|mins?)\b", r["body"], re.I):
                return None                                 # a note has it: the brain reads that
        n = wa._int("wake_alarm_work_minutes", 20)
        return {"answer": f"I don't have the distance. Your wake alarm allows {n} minutes to get to work."}

    # ---- the calendar ----------------------------------------------------------------------------------------------------
    def _events(self, ahead=None, now=None, quiet=False):
        cal = getattr(self.app, "calendars", None)
        if cal is None:
            return []
        from .speakers import visible
        out = [Event(s, last, d) for s, last, d in cal._active_events()
               if visible(d["meta"]) and (quiet or d["meta"].get("calendar") not in cal.quiet)]
        out = [e for e in out if not re.match(r"\W*cancell?ed\b", e.title, re.I)]      # kept on the calendar, but off
        if ahead:
            out = [e for e in out if e.days()[1] >= now.date()]
        return sorted(out, key=lambda e: (e.start, e.title))

    @staticmethod
    def _has(e, words):
        """Every word is in the event's title (or its place or notes); "class" fits a course."""
        if not words:
            return True
        title, rest = _words(e.title), _words(e.text)
        kind = NOT_IT.search(e.title)
        if kind and any(_same(w, kind.group(1).lower()) for w in words) and not any(_same(w, t) for w in words for t in _words(kind.group(2))):
            return False
        codes = [t.lower() for t in re.findall(r"\b[A-Z]{3,}\b", e.title)]              # "BIOL 151": bio, biology
        skip = False
        for i, w in enumerate(words):
            if skip:
                skip = False
                continue
            if any(_same(w, t) for t in title) or (len(w) > 3 and w in rest) or \
                    any(len(w) >= 3 and (w.startswith(c) or c.startswith(w)) for c in codes):
                continue
            if i + 1 < len(words) and any(_same(w + words[i + 1], t) for t in title):      # "hair cut": Haircut
                skip = True
                continue
            if _stem(w) in CLASS_WORDS:
                from .wakealarm import COURSE
                if COURSE.search(e.title) or re.search(r"\binstructor:|\blecture\b", e.text, re.I):
                    continue
            if _stem(w) in WORK and any(_stem(t) in WORK for t in title):                   # "do I work": Early shift
                continue
            return False
        return True

    def _agenda(self, f, evs, days, label):
        by = [(d, [e for e in evs if e.on(d)]) for d in days]
        full = [(d, es) for d, es in by if es]
        n = sum(len(es) for _d, es in by)
        if not full:
            return f"There's nothing on your calendar {label}."
        if len(days) == 1:
            return f"{_cap(daytext(days[0], f.today))}: " + ("; ".join(e.say(end=True) for e in full[0][1])) + "."
        many = n > 8
        parts = []
        for d, es in full:
            seen = [e.say(end=not many) for e in es[:3 if many else 6]]
            parts.append(f"{d:%a %b} {d.day}: " + "; ".join(seen) + (f" and {len(es) - len(seen)} more" if len(es) > len(seen) else ""))
        return ". ".join(parts) + "."

    def _calendar(self, q, f, who):
        if WORK_OUT.search(f.rest):                          # "work out", "work on" (but "do I work on Friday?" is a shift)
            return None
        evs = self._events(now=f.now)
        if not evs:
            return None
        ask = q.lower()
        lo, hi = f.now.date(), max((e.days()[1] for e in evs), default=f.now.date())
        # days off: days with no work, when work is on the calendar at all
        if re.search(r"\bdays? off\b|\boff (?:work|today|tomorrow|on)\b|\bnot (?:have to )?work(?:ing)?\b", ask) and not f.past:
            work = [e for e in evs if any(_stem(w) in WORK for w in _words(e.title)) and not e.all_day]
            left = f.content({"off", "work", "working", "not"})
            if left or not work:
                return None
            busy = {e.start.date() for e in work}
            if f.explicit and not f.late:
                free = [d for d in f.days if d not in busy and d >= lo]
                if len(f.days) == 1:
                    d = f.days[0]
                    return {"answer": f"{'No' if d in busy else 'Yes'}, {('work is on your calendar' if d in busy else 'no work on your calendar')} {daytext(d, f.today)}."}
                return {"answer": f"No work on your calendar {_and(f'{d:%a %b} {d.day}' for d in free)}." if free else f"You have work every day of {f.label}."}
            d = lo + timedelta(days=1)
            last = max(busy)
            while d in busy and d <= hi:
                d += timedelta(days=1)
            if d > last:                               # past the last shift on the calendar nothing is known
                return {"answer": f"The last work on your calendar is {last:%A %b} {last.day}; nothing after that is on it yet."}
            on = [e.say() for e in evs if e.on(d)]
            return {"answer": f"{d:%A %b} {d.day} is your next day without work." + (f" You do have {'; '.join(on[:3])}." if on else "")}
        # free at a time
        if re.search(r"\b(?:am i|are we|i'm|i am|will i be)\b.*\b(?:free|available|busy|open)\b|\bdo i have (?:any )?(?:free )?time\b|\bfree time\b", ask) \
                and f.explicit and not f.past:
            # what it is for doesn't matter ("time for lunch at noon?", "would Friday at 2 work for me, am I free?")
            if not re.search(r"\btime (?:for|to)\b|\bam i (?:free|available)\b(?! (?:of|from|to)\b)", ask) and \
                    f.content({"free", "available", "busy", "open"}):
                return None
            out = []
            for d in f.days if len(f.days) <= 7 else f.days[:7]:
                if d < lo:
                    continue
                es = [e for e in evs if e.on(d) and not e.all_day]
                if f.at:
                    a = datetime.combine(d, datetime.min.time()) + timedelta(hours=f.at[0], minutes=f.at[1])
                    b = a + timedelta(hours=1)
                    if re.search(r"\bafter \d", ask):
                        b = datetime.combine(d, datetime.max.time())
                    elif re.search(r"\bbefore \d", ask):
                        a, b = datetime.combine(d, datetime.min.time()), a
                    what = f"{'after' if 'after' in ask else 'before' if 'before' in ask else 'at'} {clock(datetime.combine(d, datetime.min.time()) + timedelta(hours=f.at[0], minutes=f.at[1]))}"
                elif isinstance(f.part, tuple):
                    a = datetime.combine(d, datetime.min.time()) + timedelta(hours=f.part[0])
                    b = datetime.combine(d, datetime.min.time()) + timedelta(hours=f.part[1])
                    what = next((k for k, v in PARTS.items() if v == f.part), "then")
                else:
                    a, b, what = datetime.combine(d, datetime.min.time()), datetime.combine(d, datetime.max.time()), ""
                hit = [e for e in es if e.start < b and (e.end or e.start + timedelta(minutes=30)) > a]
                day = daytext(d, f.today) + (f" {what}" if what else "")
                out.append((d, day, hit))
            if not out:
                return None
            if len(out) == 1:
                _d, day, hit = out[0]
                return {"answer": f"No, {day} you have " + "; ".join(e.say(end=True) for e in hit) + "." if hit else
                        f"Yes, nothing is on your calendar {day}."}
            if f.late:                 # "tomorrow" just after midnight: the day that has begun, and the next one
                return {"answer": " ".join(f"{_cap(day)}: " + (("you have " + "; ".join(e.say(end=True) for e in hit)) if hit else "free") + "."
                                           for _d, day, hit in out)}
            free = [f"{d:%a %b} {d.day}" for d, _x, hit in out if not hit]
            busy = [f"{d:%a} ({'; '.join(e.say() for e in hit[:2])})" for d, _x, hit in out if hit]
            return {"answer": (f"Free {_and(free)}." if free else "No day is completely free.") + (f" Busy {_and(busy)}." if busy else "")}
        words = f.content()
        core = [w for w in words if _stem(w) not in AGENDA]
        named = [e for e in evs if self._has(e, core)] if core else []
        if len(core) == 1 and _stem(core[0]) not in {_stem(c) for c in CLASS_WORDS} | WORK and named and \
                all(loose(e.title, core) for e in named) and not VAGUE.search(ask):
            return None                 # "the doctor" against "Doctors and Nurses charity lunch": the model says which entry is meant
        if core and not named and re.search(r"\b(?:hebcal|shabb\w+|candle|parash\w*|havdalah|holiday|holidays)\b", ask):
            return None                                # the quiet calendars have their own wording
        shape = re.search(r"^(?:when|what|what's|which|where|where's|is|are|am|do|does|did|will|have|has|would|any|anything|how (?:long|many|soon)|next|last|show|list|read|give)\b", ask)
        if not shape:
            return None
        if core:
            return self._named(ask, f, named, evs, core) if named else None
        m = re.search(r"\b(start|begin|finish|end|done|off)\b", ask)
        if m and f.explicit and len(f.days) == 1 and re.search(r"^(?:when|what time|how (?:early|late))\b", ask) and not words:
            es = [e for e in evs if e.on(f.days[0]) and not e.all_day]
            es = [e for e in es if any(_stem(w) in WORK for w in _words(e.title))] or es
            if not es:
                return {"answer": f"There's nothing on your calendar {f.label}."}
            e = es[0] if m.group(1) in ("start", "begin") else max(es, key=lambda e: e.end or e.start)
            return {"answer": f"{e.title} {'starts' if e is es[0] and m.group(1) in ('start', 'begin') else 'ends'} at "
                              f"{clock(e.start if m.group(1) in ('start', 'begin') else e.end or e.start)} {f.label}."}
        # nothing left but time and calendar words: what's on
        cal_word = any(_stem(w) in AGENDA for w in words) or re.search(r"\b(?:calendar|schedule|agenda|diary|going on|planned|scheduled|coming up|happening|plans)\b", ask)
        if re.search(r"\bwhat (?:day|date|time|week|month)\b|\bhow (?:many|long|late|early|much)\b|\bwhere\b|\bwho\b|\bhappened\b|\bwhich (?:day|week)\b", ask):
            return None
        if "busy" in ask or (f.past and not re.search(r"\b(?:have|had|on|calendar|schedule)\b", ask)):
            return None
        if not f.explicit:
            if not cal_word:
                return None
            nxt = [e for e in evs if not e.all_day and e.start > f.now]
            if re.search(r"\bnext\b|\bcoming up\b|\bupcoming\b", ask) and nxt:
                e = nxt[0]
                return {"answer": f"Next is {e.title}, {daytext(e.start.date(), f.today)} at {clock(e.start)}" +
                        (f". After that: {nxt[1].title}, {daytext(nxt[1].start.date(), f.today)} at {clock(nxt[1].start)}." if len(nxt) > 1 else ".")}
            f.days, f.label = [f.today], daytext(f.today, f.today)
        if not (cal_word or re.search(r"\b(?:on|have|got|doing|do|up|anything|going)\b", ask)):
            return None
        days = [d for d in f.days if f.past or d >= lo]
        if not days or days[0] > hi + timedelta(days=1):
            return None
        sel = evs
        if isinstance(f.part, tuple) and len(days) == 1:
            a, b = (datetime.combine(days[0], datetime.min.time()) + timedelta(hours=h) for h in f.part)
            sel = [e for e in evs if e.all_day or (e.start < b and (e.end or e.start + timedelta(minutes=30)) > a)]
            es = [e for e in sel if e.on(days[0])]
            return {"answer": f"{_cap(f.label)}: " + "; ".join(e.say(end=True) for e in es) + "." if es else f"There's nothing on your calendar {f.label}."}
        if days == [f.today] and not f.past and re.search(r"\b(?:left|still|rest|next|coming up)\b", ask):
            sel = [e for e in evs if e.all_day or (e.end or e.start) > f.now]
        return {"answer": self._agenda(f, sel, days, f.label)}

    def _named(self, ask, f, named, evs, core):
        """A question about events by name: when, next, last, whether, how long, how many hours, where."""
        now, today = f.now, f.today
        ahead = [e for e in named if (e.end or e.start) > now or (e.all_day and e.days()[1] >= today)]
        gone = [e for e in named if e not in ahead]
        name = max((e.title for e in named), key=lambda t: sum(e.title == t for e in named))
        one = all(e.title == name for e in named)
        label = name if one else " ".join(core)
        if re.search(r"\b(?:how many|total|altogether)\b.*\bhours?\b|\bhours? (?:do|am|will|did|of)\b|\bhow long (?:do|am|will|did) i\b", ask):
            days = f.days if f.explicit else None
            if not days:
                return None
            es = [e for e in named if e.start.date() in days and not e.all_day]
            if not es:
                return {"answer": f"There's no {label} on your calendar {f.label}."}
            h = sum(e.hours() for e in es)
            left = [e for e in es if (e.end or e.start) > now]
            s = f"{h:g} hours of {label} {f.label}, over {len({e.start.date() for e in es})} day{'s' if len({e.start.date() for e in es}) != 1 else ''}"
            if f.span and left and len(left) < len(es):
                s += f"; {sum(e.hours() for e in left):g} of them still to come"
            return {"answer": s + "."}
        if re.search(r"\blast time\b|\bwhen did\b|\bmost recent\b|\bwhen was\b|\blast\b", ask) and not f.explicit:
            if not gone:
                return {"answer": f"I have no earlier {label} on your calendar" + (f"; the next is {daytext(ahead[0].start.date(), today)}." if ahead else ".")}
            e = gone[-1]
            return {"answer": f"The last {label} was {daytext(e.start.date(), today)}" + ("" if e.all_day else f" at {clock(e.start)}") +
                    f", {_ago((today - e.start.date()).days)}."}
        if re.search(r"^where\b|^where's\b|\bwhat(?:'s| is) the (?:address|location)\b", ask):
            e = next((e for e in ahead if not f.explicit or any(e.on(d) for d in f.days)), None)
            if e is None or not e.place or len([w for w in core if any(_same(w, t) for t in _words(e.title))]) < len(core):
                return None
            return {"answer": f"{e.title} {daytext(e.start.date(), today)} is at {e.place}."}
        if f.explicit:
            days = [d for d in f.days if f.past or d >= today]
            es = [e for e in named if any(e.on(d) for d in days)]
            if isinstance(f.part, tuple) and len(f.days) == 1:
                es = [e for e in es if e.all_day or f.part[0] <= e.start.hour < f.part[1] or (e.end and e.start.hour < f.part[1] and e.end.hour > f.part[0])]
            if not es:
                nxt = next((e for e in ahead if not e.on(today) or e.start > now), None)
                return {"answer": f"There's no {label} on your calendar {f.label}." +
                        (f" The next is {daytext(nxt.start.date(), today)}" + ("." if nxt.all_day else f" at {clock(nxt.start)}.") if nxt and not f.past else "")}
            if re.search(r"\b(?:end|ends|finish|finishes|over|done|get off|off|out)\b", ask) and es[0].end:
                return {"answer": f"{es[0].title} ends at {clock(es[0].end)} {daytext(es[0].end.date(), today)}."}
            yes = "Yes: " if re.search(r"^(?:do|am|is|are|will|did|have|does|any)\b", ask) else f"{len(es)}: " if re.search(r"\bhow many\b", ask) and not re.search(r"\bhow many (?:days|hours|minutes|weeks)\b", ask) else ""
            if len(es) == 1 or len({e.start.date() for e in es}) == 1:
                return {"answer": f"{yes}{_cap(daytext(es[0].start.date(), today))}, " + "; ".join(e.say(end=True) for e in es) + "."}
            hrs = {(e.start.time(), (e.end or e.start).time()) for e in es}
            if one and len(hrs) == 1 and not es[0].all_day:       # the same shift each day is said once
                e = es[0]
                return {"answer": f"{yes}{name} {f.label}: {_and(f'{x.start:%a %b} {x.start.day}' for x in es)}, {clock(e.start)}" +
                        (f" to {clock(e.end)}" if e.end else "") + (" each day." if len(es) > 1 else ".")}
            return {"answer": yes + ". ".join(f"{e.start:%a %b} {e.start.day}: {e.say(end=True)}" for e in es[:8]) + "."}
        if not ahead:
            kin = {m.group(1) for e in named if (m := _DEPT.match(e.title))}         # "my next rocks class": GEOL 101 is over, GEOL 202 is next
            more = next((e for e in evs if e.start > now and not e.all_day and (m := _DEPT.match(e.title)) and m.group(1) in kin), None) if kin else None
            if more and re.search(r"\b(?:when|next)\b", ask):
                return {"answer": f"The next {more.title} is {daytext(more.start.date(), today)} at {clock(more.start)}. {gone[-1].title} is over; the last was {daytext(gone[-1].start.date(), today)}."}
            return {"answer": f"There's no {label} coming up on your calendar." + (f" The last was {daytext(gone[-1].start.date(), today)}." if gone else "")} \
                if re.search(r"\b(?:when|next|do i|is there|any|how long)\b", ask) else None
        e = ahead[0]
        on = e.start <= now and not e.all_day
        if re.search(r"\b(?:end|ends|finish|finishes|over|done|get off|off|out)\b", ask) and e.end:
            return {"answer": f"{e.title} ends at {clock(e.end)} {daytext(e.end.date(), today)}."}
        if re.search(r"\bhow (?:long|soon|many (?:days|hours|minutes|weeks))\b", ask):
            if on:
                return {"answer": f"{e.title} is on now" + (f", until {clock(e.end)}." if e.end else ".")}
            if re.search(r"\bhow long (?:is|does|are|will)\b(?!.*\buntil\b)", ask):
                return {"answer": f"{e.title} {daytext(e.start.date(), today)} is {_span(e.hours() * 60)}, {clock(e.start)} to {clock(e.end)}."} if e.end else None
            n = (e.start.date() - today).days
            far = f"{n} days" if n >= 2 else _span((e.start - now).total_seconds() / 60)
            return {"answer": f"{_cap(far)}: {e.title} is {daytext(e.start.date(), today)}" +
                    ("." if e.all_day else f" at {clock(e.start)}.")}
        if not re.search(r"\b(?:when|next|what time|what day|which day|do i|do we|am i|is there|are there|any|have)\b", ask):
            return None
        s = f"{e.title} is on now" + (f", until {clock(e.end)}" if e.end else "") if on else \
            f"{e.title}: {daytext(e.start.date(), today)}" + (" (all day)" if e.all_day else f", {clock(e.start)}" + (f" to {clock(e.end)}" if e.end else ""))
        then = next((x for x in ahead[1:] if x.start.date() != e.start.date()), None)
        if on and then:
            s += f". The next after that is {daytext(then.start.date(), today)} at {clock(then.start)}"
        return {"answer": s + "."}

    # ---- the weather -------------------------------------------------------------------------------------------------------
    WX = re.compile(r"\b(?:rain(?:ing|y|s)?|snow(?:ing|y|s)?|weather|forecast|umbrella|brolly|raincoat|jacket|coat|sunny|cloudy|windy|wet|storm(?:s|ing|y)?|"
                    r"freez\w+|icy|(?:stay|be|keep|remain) dry|(?:how|what(?:'s| is) the) (?:cold|warm|hot|temperature|temp|high|low)|(?:cold|warm|hot|chilly|nice)(?: out(?:side)?)?)\b", re.I)
    WX_WORDS = set("""rain raining rainy rains snow snowing snowy snows weather forecast umbrella brolly raincoat jacket coat sunny cloudy windy wet storm storms
storming stormy freeze freezing freezes icy ice cold warm hot chilly nice temperature temp high low outside out outdoors bring take wear look looking like
degrees gonna be should leave leaving head heading get work going chance winter wind sun sunny it'll tonight dry stay keep remain""".split())
    WET = re.compile(r"rain|pour|snow|hail|sleet|storm|lightning", re.I)
    SKY = {"partlycloudy": "partly cloudy", "clear-night": "clear", "pouring": "heavy rain", "rainy": "rain", "snowy": "snow", "snowy-rainy": "sleet",
           "lightning": "thunderstorms", "lightning-rainy": "thunderstorms with rain", "windy-variant": "windy", "exceptional": "unusual weather"}

    async def forecast(self):
        """{"hourly": [...], "daily": [...], "unit"} from Home Assistant's own weather entity, kept 20 minutes."""
        at, wx = self._wx
        if wx is not None and time.monotonic() - at < self.WX_KEEP:
            return wx
        ha, cat = getattr(self.app, "ha", None), getattr(getattr(self.app, "home", None), "catalog", None) or {}
        ids = sorted((e for e in cat if e.startswith("weather.") and cat[e].get("state") not in ("unavailable", "unknown")),
                     key=lambda e: (e != "weather.forecast_home", e))
        if ha is None or not ids:
            return None
        out = {"unit": ((cat[ids[0]].get("attrs") or {}).get("temperature_unit") or "°F"),
               "rain_unit": (cat[ids[0]].get("attrs") or {}).get("precipitation_unit") or "in"}
        for kind in ("hourly", "daily"):
            r = await ha.post_json("services/weather/get_forecasts?return_response", {"entity_id": ids[0], "type": kind}, timeout=6)
            rows = (((r or {}).get("service_response") or {}).get(ids[0]) or {}).get("forecast") or []
            parsed = []
            for x in rows:
                if not x.get("datetime"):
                    continue
                try:
                    raw_dt = str(x["datetime"])
                    at_dt = datetime.fromisoformat(raw_dt.replace("Z", "+00:00")).astimezone().replace(tzinfo=None) \
                        if len(raw_dt) > 10 else datetime.fromisoformat(raw_dt)
                except ValueError:
                    continue
                parsed.append(dict(x, at=at_dt))
            out[kind] = parsed
        if not (out["hourly"] or out["daily"]):
            return None
        self._wx = (time.monotonic(), out)
        return out

    def _wet(self, x, unit="in"):
        """Is this hour or day wet? The amount decides where there is one (a "cloudy" day with 0.8 in of rain is wet)."""
        p, amt = x.get("precipitation_probability"), x.get("precipitation")
        small = 0.02 if unit == "in" else 0.5
        if amt is not None and amt >= small:
            return True
        if p is not None:
            return p >= 40
        return bool(self.WET.search(str(x.get("condition") or ""))) and (amt is None or amt > 0)

    async def _weather(self, q, f, who):
        if f.past or not self.WX.search(q) or re.search(r"\b(?:room|inside|indoors?|bedroom|house|kitchen|office|water|oven|freezer|fridge|shower|food|coffee)\b", q, re.I):
            return None
        if re.search(r"\b(?:a|an|the|have|got|caught|my|with) cold\b|\bcold(?: ?sore| ?brew| ?war|s)\b", q, re.I):
            return None
        going = re.search(r"\b(?:when i|before i|on my way|for my)\b.*\b(?:leave|leaving|head|go|walk|drive|commute|run)\b", q, re.I)
        left = f.content(self.WX_WORDS | {"when", "walk", "drive", "commute", "way", "run", "way"})
        if left:                                             # "the weather in Paris", "the rain gauge"
            return None
        if not f.explicit and not re.search(r"\b(?:will|going to|gonna|forecast|umbrella|brolly|raincoat|jacket|coat|outside|out|weather|today|rain(?:ing)?|snow(?:ing)?)\b", q, re.I):
            return None
        wx = await self.forecast()
        if not wx:
            return None
        U = wx["unit"]

        def deg(v):
            return f"{round(v)}{U}" if v is not None else "?"
        at = None
        if going:
            e, tr = self._next_out(f)
            if e is not None:
                at = e.start - timedelta(minutes=tr)
        if at is None and f.at and len(f.days) <= 1:
            at = datetime.combine(f.days[0] if f.days else f.today, datetime.min.time()) + timedelta(hours=f.at[0], minutes=f.at[1])
        if at is None and going and isinstance(f.part, tuple):
            at = datetime.combine(f.days[0] if f.days else f.today, datetime.min.time()) + timedelta(hours=8 if f.part[0] < 12 else f.part[0])
            at += timedelta(days=1) if at < f.now else timedelta(0)
        if at is not None:
            h = min(wx["hourly"], key=lambda x: abs((x["at"] - at).total_seconds()), default=None)
            if h is not None and abs((h["at"] - at).total_seconds()) <= 5400:
                sky = self.SKY.get(h.get("condition"), h.get("condition") or "")
                return {"answer": f"About {deg(h.get('temperature'))} and {sky} at {clock(at)} {daytext(at.date(), f.today)}" +
                        (", with rain or snow likely." if self._wet(h, wx['rain_unit']) and not self.WET.search(sky) else ".")}
        if f.label in ("this week", "the rest of this week"):       # asked on a Sunday, it's the week to come
            f.days = [f.today + timedelta(days=i) for i in range(7)]
        days = f.days or ([f.today] if f.now.hour < 20 else [f.today, f.today + timedelta(days=1)])
        rows = [x for x in wx["daily"] if x["at"].date() in days]
        if not rows:
            last = wx["daily"][-1]["at"].date() if wx["daily"] else None
            return {"answer": f"The forecast only goes to {last:%A %b} {last.day}."} if last and days[0] > last else None
        dry = re.search(r"^(?:will|is|does|am|are|can)\b.*\bdry\b", q, re.I)
        wetq = dry or re.search(r"\b(?:rain\w*|snow\w*|umbrella|brolly|wet|storm\w*)\b", q, re.I)
        snow = re.search(r"\bsnow\w*\b", q, re.I)
        said, any_wet = [], []
        for x in rows:
            d = x["at"].date()
            sky = self.SKY.get(x.get("condition"), x.get("condition") or "")
            wet = self._wet(x, wx["rain_unit"])
            kind = "snow" if "snow" in str(x.get("condition")) else "rain"
            hours = [h["at"] for h in wx["hourly"] if h["at"].date() == d and self._wet(h, wx["rain_unit"]) and h["at"] >= f.now - timedelta(hours=1)]
            if isinstance(f.part, tuple) and len(rows) == 1 and any(h["at"].date() == d for h in wx["hourly"]):
                inpart = [h for h in wx["hourly"] if h["at"].date() == d and f.part[0] <= h["at"].hour < f.part[1]]
                if inpart:
                    wet = any(self._wet(h, wx["rain_unit"]) for h in inpart)
                    ts = [h["temperature"] for h in inpart if h.get("temperature") is not None]
                    if ts and not wetq:
                        w = f", {kind} likely" if wet else ""
                        return {"answer": f"{_cap(f.label)}: {deg(min(ts))} to {deg(max(ts))}, {self.SKY.get(inpart[0].get('condition'), inpart[0].get('condition') or '')}{w}."}
            amt, p = x.get("precipitation"), x.get("precipitation_probability")
            much = f" ({amt:g} {wx['rain_unit']})" if wet and amt else f" ({p:g}% chance)" if wet and p is not None else ""
            when = f" from about {clock(hours[0])}" if wet and hours and hours[0] > f.now + timedelta(hours=1) else ""
            name = daytext(d, f.today) if len(rows) < 3 else f"{d:%a %b} {d.day}"
            any_wet.append((wet, kind, name, much, when))
            temps = f"high {deg(x.get('temperature'))}" + (f", low {deg(x['templow'])}" if x.get("templow") is not None else "")
            said.append(f"{_cap(name)}: {sky}{(', ' + kind + ' expected' + much) if wet and not self.WET.search(sky) else much if wet else ''}, {temps}")
        if wetq:
            hits = [w for w in any_wet if w[0] and (not snow or w[1] == "snow")]
            what = "snow" if snow else "rain"
            if hits:
                return {"answer": ("No, " if dry else "Yes, ") + _and(f"{k} is expected {n}{when}{much}" for _w, k, n, much, when in hits[:4]) + "."}
            other = [w for w in any_wet if w[0]] if snow else []
            return {"answer": f"{'Yes' if dry else 'No'}, no {what} is expected {_and(w[2] for w in any_wet) if len(any_wet) < 3 else f.label or 'in the next days'}." +
                    (f" Rain is, {other[0][2]}{other[0][3]}." if other else "")}
        return {"answer": ". ".join(said[:7]) + "."}

    # ---- tasks ---------------------------------------------------------------------------------------------------------------
    def _tasks(self, q, f, who):
        if f.past or not re.search(r"\b(?:tasks?|to-?dos?|to do list|reminders?|assignments?|homework)\b|\b(?:due|overdue|deadlines?)\b|"
                                    r"\b(?:get|be) done\b|\b(?:have|need|got|left) to do\b|\b(?:late|behind) (?:with|on)\b", q, re.I) or \
                not re.search(r"^(?:what|what's|which|do i|have i|is there|are there|any|anything|show|list|how many|am i|read|give|is anything)\b", q, re.I):
            return None
        if f.content({"task", "tasks", "todo", "todos", "do", "list", "due", "overdue", "reminder", "reminders", "ticktick", "open", "outstanding",
                      "behind", "today", "done", "must", "deadline", "deadlines", "missed", "assignment", "assignments", "homework", "late"}):
            return None                                    # "is the rent due": the brain, which knows the notes
        tt = getattr(self.app, "ticktick", None)
        dated = [e for e in self._events(ahead=True, now=f.now) if re.search(r"\b(?:due|deadline)\b", e.title, re.I)]
        if tt is None:
            return None
        tasks = tt.open_tasks()
        lines = []
        if not tasks and not getattr(tt, "connected", False):
            if not getattr(tt, "configured", False) and not dated:
                return None
            lines.append("TickTick isn't connected, so I can't see your tasks. You can connect it in Home Mind under System › Overview."
                         if getattr(tt, "configured", False) else "")
        name = lambda d: d["meta"].get("summary") or d["title"]          # noqa: E731
        due = [(tt._due(d), d) for d in tasks]
        over = [(t, d) for t, d in due if t and t.date() < f.today]
        if f.explicit:
            want = [(t, d) for t, d in due if t and t.date() in f.days and t.date() >= f.today]
            dated = [e for e in dated if any(e.on(d) for d in f.days)]
        else:
            want = [(t, d) for t, d in due if t and f.today <= t.date() <= f.today + timedelta(days=7)]
            dated = [e for e in dated if (e.start.date() - f.today).days <= 7]
        if re.search(r"\b(?:overdue|behind|late|missed)\b", q, re.I):
            want, dated = [], []
            if tasks and not over:
                return {"answer": "Nothing is overdue."}
        if over and (f.today in f.days or not f.explicit):
            lines.append(f"Overdue: {_and(name(d) + f' ({t:%a %b} {t.day})' for t, d in over[:5])}" + (f" and {len(over) - 5} more" if len(over) > 5 else "") + ".")
        if want:
            lines.append("Due: " + "; ".join(f"{name(d)} {daytext(t.date(), f.today)}" for t, d in want[:8]) + ".")
        if dated:
            lines.append("On your calendar: " + "; ".join(f"{e.title} {daytext(e.start.date(), f.today)}" for e in dated[:5]) + ".")
        lines = [x for x in lines if x]
        if re.search(r"\b(?:get|be) done\b|\bto do\b(?! list)", q, re.I) and (days := [d for d in f.days or [f.today] if d >= f.today]):
            evs = [e for e in self._events(now=f.now) if e not in dated and any(e.on(d) for d in days)]
            if evs and len(days) == 1:                      # "what do I have to do today?" is the day's plans as well
                lines.append("On your calendar: " + "; ".join(e.say() for e in evs) + ".")
        if not lines:
            n = sum(1 for t, _d in due if not t)
            lines = [f"Nothing is due {f.label if f.explicit else 'in the next 7 days'}." + (f" You have {n} task{'s' if n != 1 else ''} with no date." if n else "")]
        return {"answer": " ".join(lines)}

    # ---- food ----------------------------------------------------------------------------------------------------------------
    def _food(self, q, f, who):
        if not re.search(r"\b(?:expir\w+|go(?:ing|es)? (?:bad|off)|going to go bad|use up|used up|past (?:its|their) (?:dates?|use.?by|sell.?by|best)|needs? (?:eating|using)|out of date|spoil\w*)\b", q, re.I) or \
                not re.search(r"^(?:what|what's|which|is|are|has|have|do i|any|anything|show|list|how)\b", q, re.I):
            return None
        if f.content({"food", "foods", "expire", "expires", "expiring", "expired", "bad", "off", "use", "used", "past", "dates", "out", "fridge", "pantry",
                      "freezer", "groceries", "soon", "about", "spoil", "spoiling", "spoiled", "eat", "stuff", "items", "kitchen", "gone", "go", "date",
                      "need", "needs", "eating", "using", "by", "sell", "best", "already"}):
            return None                                    # "when does the milk expire": the pantry path knows the item
        p = getattr(self.app, "pantry", None)
        if p is None:
            return None
        items = p.items()
        if not items:
            return {"answer": "Nothing is recorded in your pantry, so I can't tell."}
        horizon = 7 if f.span or not f.explicit else max(0, (f.days[-1] - f.today).days)
        soon = sorted((i for i in items if i["days_left"] is not None and 0 <= i["days_left"] <= horizon + 0.99), key=lambda i: i["days_left"])
        old = sorted((i for i in items if i["days_left"] is not None and i["days_left"] < 0), key=lambda i: -i["days_left"])

        def left(i):
            n = (datetime.fromtimestamp(i["use_by"]).date() - f.today).days
            return "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"
        gone = re.search(r"\b(?:expired|past|already|out of date)\b", q, re.I)
        s = []
        if not gone:
            s.append("Use soon: " + "; ".join(f"{i['name']} ({left(i)})" for i in soon[:6]) + "." if soon else
                     f"Nothing expires in the next {horizon} days." if horizon else "Nothing expires today.")
        if old:
            s.append(f"{'Past their date' if gone else 'Already past their date'}: {_and(i['name'] for i in old[:4])}" + (f" and {len(old) - 4} more" if len(old) > 4 else "") + ".")
        elif gone:
            s.append("Nothing recorded is past its date.")
        return {"answer": " ".join(s)}

    def _meals(self, q, f, who):
        m = re.search(r"\bwhat (?:did|have) i (?:eat|eaten|ate|had|have|has)\b|\bwhat(?:'d| did) i have (?:for|to eat)\b|\bdid i eat\b|\bhave i eaten\b", q, re.I)
        if not m:
            return None
        slot = re.search(r"\b(breakfast|lunch|dinner|supper|snacks?)\b", q, re.I)
        if f.content({"eat", "eaten", "ate", "food", "meal", "meals", "breakfast", "lunch", "dinner", "supper", "snack", "snacks", "so", "far", "yet", "today", "what'd"}):
            return None
        if not slot and not re.search(r"\b(?:eat|eaten|ate)\b", q, re.I):
            return None                                    # "what did I have on Friday": the calendar
        p = getattr(self.app, "pantry", None)
        if p is None or len(f.days) > 1:
            return None
        d = f.days[0] if f.days else f.today
        if f.part == "last night":
            d = f.today - timedelta(days=1)
            slot = slot or re.match(r"(dinner)", "dinner")
        got = p.meals_on(d.isoformat())["meals"]
        when = "last night" if f.part == "last night" else daytext(d, f.today)
        if slot:
            k = slot.group(1).lower().rstrip("s").replace("supper", "dinner")
            lo, hi = {"breakfast": (4, 11), "lunch": (11, 15), "dinner": (16, 24), "snack": (0, 24)}[k]
            tagged = [x for x in got if str(x.get("slot") or x.get("meal") or "").lower() == k]
            got = tagged or [x for x in got if lo <= datetime.fromtimestamp(x["at"]).hour < hi] if k != "snack" else tagged
        if not got:
            return {"answer": f"No {slot.group(1).lower() if slot else 'meals'} logged for {when}, so I can't say.", "personal": True}
        names = [re.sub(r"^Ate:\s*", "", str(x.get("text") or "")).strip() for x in got]
        return {"answer": f"{_cap(when)} you logged " + "; ".join(f"{n} ({clock(datetime.fromtimestamp(x['at']))})" for n, x in zip(names, got) if n) + ".",
                "personal": True}

    # ---- the printer -------------------------------------------------------------------------------------------------------------
    async def _printer(self, q, f, who):
        if f.past or not re.search(r"\b(?:printer|printing|print)\b", q, re.I) or \
                not re.search(r"^(?:what|what's|how|how's|is|when|are)\b", q, re.I):
            return None
        left = {w.lower() for w in f.content({
            "printer", "printers", "print", "printing", "prints", "3d", "doing", "done", "ready", "progress", "far", "along", "finished",
            "finish", "idle", "busy", "status", "running", "take", "job", "percent", "remaining", "complete", "completed", "going", "my", "will"})}
        found = [x for x in (await self._printer_own(f), *await self._printers_ha(f)) if x]    # (name, is it printing, what to say)
        if left:                                            # "is the A1 done?": the one named; any other word is for the brain
            found = [x for x in found if left <= set(re.findall(r"[a-z0-9]+", x[0].lower()))]
        busy = [x for x in found if x[1]]
        return {"answer": " ".join(x[2] for x in busy or found)} if found else None

    async def _printer_own(self, f):
        """The printer Home Mind talks to itself (printing.py)."""
        pr = next((getattr(self.app, n) for n in ("printer", "printing", "prints") if hasattr(getattr(self.app, n, None), "status")), None)
        if pr is None or not (pr.configured() if callable(getattr(pr, "configured", None)) else getattr(pr, "configured", False)):
            return None
        import asyncio
        try:
            s = await asyncio.wait_for(pr.status(), 4)
        except Exception as e:  # noqa: BLE001 - asleep or off: say so, and still ask about the others
            log.info("own facts: the printer: %s", type(e).__name__)
            s = {}
        n = s.get("name") or (s.get("settings") or {}).get("name") or getattr(pr, "load", dict)().get("name") or "3D printer"
        if not s.get("online"):
            return n, False, f"The {n} isn't answering; it's probably off."
        if s.get("printing") or s.get("starting"):
            left = s.get("left_s") or 0
            pc = round(s.get("progress") or 0)
            fin = f.now + timedelta(seconds=left)
            return n, True, (f"The {n} is {str(s.get('status_text') or 'printing').lower()}{' ' + s['file'] if s.get('file') else ''}: {pc}% done" +
                             (f", about {_span(left / 60)} left (done around {clock(fin)})." if left else "."))
        err = f" It reports error {s['error_code']}." if s.get("error_code") else ""
        return n, False, f"The {n} is {str(s.get('status_text') or s.get('status') or 'idle').lower()}, not printing.{err}"

    PRINT_ENT = re.compile(r"^sensor\.(.+?)_(print_status|current_stage|print_progress|remaining_time|time_remaining|task_name|print_state|job_state)$")

    async def _printers_ha(self, f):
        """The printers that integrations put in Home Assistant: their status, progress and time left sensors."""
        ha = getattr(self.app, "ha", None)
        got = {}
        for s in (await ha.states() if ha is not None else None) or []:
            m = self.PRINT_ENT.match(s.get("entity_id", ""))
            if m:
                got.setdefault(m.group(1), {})[m.group(2)] = s
        got = {k: v for k, v in got.items() if any(x in v for x in ("print_status", "print_state", "job_state", "print_progress"))}
        return [self._printer_said(f, k, v) for k, v in sorted(got.items())]

    @staticmethod
    def _printer_said(f, name, v):
        val = lambda *ks: next((v[k]["state"] for k in ks if k in v and v[k].get("state") not in ("unknown", "unavailable", "", None)), None)      # noqa: E731
        name = name.replace("_", " ").title() + " printer"
        st = str(val("print_status", "print_state", "job_state") or "").replace("_", " ").lower()
        if not st:
            return name, False, f"The {name} isn't reporting right now."
        task = re.sub(r"\s*_\s*|\s+", " ", val("task_name") or "").strip()
        if not re.search(r"\b(?:running|printing|prepare|preparing|heating|pause|paused)\b", st):
            done = re.search(r"\b(?:finish\w*|success|complete\w*)\b", st)
            return name, False, (f"The {name} has finished{' ' + task if task else ' and is idle'}." if done else
                    f"The {name} is {st}, not printing.")
        s = f"The {name} is {'paused on' if 'pause' in st else 'printing'} {task or 'something'}"
        try:
            s += f", {round(float(val('print_progress')))}% done"
        except (TypeError, ValueError):
            pass
        try:
            x = next(k for k in ("remaining_time", "time_remaining") if k in v)
            left = float(val(x)) * (60 if str((v[x].get("attributes") or {}).get("unit_of_measurement") or "min").startswith("h") else 1)
            if left > 0:
                s += f", with about {_span(left)} to go once it's resumed" if "pause" in st else \
                    f", about {_span(left)} left (done around {clock(f.now + timedelta(minutes=left))})"
        except (StopIteration, TypeError, ValueError):
            pass
        return name, True, s + "."

    # ---- how warm it got ---------------------------------------------------------------------------------------------------------
    ROOM_KIND = {"temperature": (re.compile(r"\b(?:temperature|temp|warm|hot|cold|cool)\b", re.I), ("°F", "°C", "°"), "temperature"),
                 "humidity": (re.compile(r"\b(?:humid|humidity|damp|dry)\b", re.I), ("%",), "humidity")}

    def _room(self, q, f, who):
        """Low and high of a room's temperature or humidity over a past stretch, from the readings filed as they changed."""
        if not (f.past or (f.explicit and f.days[0] <= f.today and re.search(r"\b(?:highest|lowest|high|low|warmest|coldest|get|got)\b", q, re.I))) or not f.explicit:
            return None
        kinds = [k for k, v in self.ROOM_KIND.items() if v[0].search(q)]
        if len(kinds) != 1 or not re.search(r"^(?:what|what's|how|was|did|were)\b", q, re.I) or re.search(r"\b(?:outside|outdoors?|weather)\b", q, re.I):
            return None
        home = getattr(self.app, "home", None)
        if home is None or not home.catalog:
            return None
        _rx, units, cls = self.ROOM_KIND[kinds[0]]
        words = f.content({"temperature", "temp", "warm", "hot", "cold", "cool", "humid", "humidity", "damp", "dry", "room", "house", "inside", "here", "highest",
                           "lowest", "high", "low", "warmest", "coldest", "hottest", "home", "apartment", "did"})
        areas = getattr(home, "areas", None) or {}
        ids = []
        for e, c in home.catalog.items():
            a = c.get("attrs") or {}
            if e.startswith("sensor.") and (c.get("unit") or "") in units and (a.get("device_class") == cls or cls in _words(c.get("name"))):
                have = _words(c.get("name")) + _words(areas.get(e))
                if all(any(_same(w, h) for h in have) for w in words):
                    ids.append(e)
        if not ids or len(ids) > 3:
            return None
        if f.part == "last night":
            night = f.today if f.now.hour >= 5 else f.today - timedelta(days=1)       # at 1 AM, last night is the one before
            a, b = datetime.combine(night, datetime.min.time()) - timedelta(hours=3), datetime.combine(night, datetime.min.time()) + timedelta(hours=8)
            label = f"last night ({a:%a} 9 PM to {b:%a} 8 AM)"
        else:
            a, b = datetime.combine(f.days[0], datetime.min.time()), datetime.combine(f.days[-1], datetime.min.time()) + timedelta(days=1)
            if isinstance(f.part, tuple) and len(f.days) == 1:
                a, b = a + timedelta(hours=f.part[0]), a + timedelta(hours=f.part[1])
            label = f.label
        b = min(b, f.now)
        st, out = self.app.mind.store, []
        for e in ids:
            rows = []
            for r in st.db.execute("SELECT created, meta FROM items WHERE source='home' AND shelf IN ('home/readings','home/daily') AND created >= ? AND "
                                   "created < ? AND json_extract(meta, '$.entity_id') = ? ORDER BY created", (a.timestamp() - 6 * 3600, b.timestamp(), e)):
                m = json.loads(r["meta"] or "{}")
                try:
                    if not m.get("daily"):
                        rows.append((datetime.fromtimestamp(r["created"]), float(m.get("state"))))
                except (TypeError, ValueError):
                    pass
            inside = [x for x in rows if x[0] >= a]
            before = [x for x in rows if x[0] < a]
            if before:                                          # a reading is filed when it changes: the one before still held
                inside.insert(0, (a, before[-1][1]))
            if not inside:
                continue
            u = home.catalog[e].get("unit") or ""
            u = u if u in ("%", "°F", "°C", "°") else " " + u
            lo, hi = min(inside, key=lambda x: x[1]), max(inside, key=lambda x: x[1])
            n = home.catalog[e].get("name") or e
            if hi[1] - lo[1] < 0.05:
                out.append(f"{n} {label}: steady at {hi[1]:g}{u}")
            else:
                at = (lambda t: f"{t:%a} {clock(t)}" if len(f.days) > 1 else clock(t))
                top, low = f"high {hi[1]:g}{u} at {at(hi[0])}", f"low {lo[1]:g}{u} at {at(lo[0])}"
                only = top if re.search(r"\b(?:highest|warmest|hottest|how (?:hot|warm|humid))\b.*\b(?:get|got)\b|\b(?:highest|warmest|hottest)\b", q, re.I) \
                    else low if re.search(r"\b(?:lowest|coldest)\b|\bhow cold\b.*\b(?:get|got)\b", q, re.I) else f"{top}, {low}"
                out.append(f"{n} {label}: {only}")
        if not out:
            return {"answer": f"I have no {kinds[0]} readings filed for {label}."}
        return {"answer": ". ".join(out) + "."}


def _ago(n):
    return "today" if n == 0 else "yesterday" if n == 1 else f"{n} days ago" if n < 60 else f"about {round(n / 30)} months ago"
