"""Direct actions from the Home Ask bar, Talk, and Voice (notes, shopping/to-dos, pantry/meals, existing
automations, calendar events, timers, weigh-ins, fitness goals, nudges, and admin system controls).

Every handler reuses Home Mind's existing backend methods and enforces scope/guest checks before touching state.
Questions (ending in '?' or starting with interrogatives like 'what'/'do you') are never intercepted as writes.
"""
import asyncio
import logging
import json
import re
import time
from datetime import date, datetime, timedelta, timezone

log = logging.getLogger("homemind.ask_actions")

_POLITE = r"^\s*(?:please\s+|can you\s+|could you\s+|would you\s+)?"

_POLITE_START = re.compile(r"^\s*(?:can you|could you|would you)\b", re.I)

# ---- 1. Remember / save a note -----------------------------------------------------------------------------------
REMEMBER_RX = re.compile(
    r"^\s*(?:please\s+)?"
    r"(?:remember(?:\s+(privately|for me))?\s+(?!to\b|(?:what|where|which|who|whose|whether|how|if)\b(?!.*:))(?:that\s+)?|"
    r"(?:make a |save (?:a |this )?|file (?:a |this )?)?note(?:\s+(privately))?\s*(?:that\s+|:\s*)|"
    r"don'?t forget\s+(?!to\b)(?:that\s+)?)"
    r"(.+)$|"
    r"^\s*(?:can you|could you|would you)\s+"
    r"(?:remember(?:\s+(privately|for me))?\s+that\s+|"
    r"(?:make a |save (?:a |this )?|file (?:a |this )?)?note(?:\s+(privately))?\s*(?:that\s+|:\s*))"
    r"(.+)$",
    re.I,
)

# ---- 2. Shopping list & reminders / to-dos -----------------------------------------------------------------------
SHOP_ADD_RX = re.compile(
    _POLITE + r"(?:add|put)\s+(.+?)\s+(?:to|on|onto)\s+(?:my\s+|the\s+)?(?:shopping|grocery|groceries)\s*list\s*[.!?]?$",
    re.I,
)
TODO_DONE_RX = re.compile(
    _POLITE + r"(?:check off|cross off|mark\s+(?:as\s+)?done|complete|remove)\s+(.+?)"
    r"(?:\s+(?:from|off|on)\s+(?:my\s+|the\s+)?(shopping|grocery|groceries|to-?do|reminders?|tasks?)\s*list)?\s*[.!?]?$",
    re.I,
)
REMINDER_ADD_RX = re.compile(
    _POLITE + r"(?:remind me(?:\s+to)?\s+|remember to\s+|"
    r"(?:add|set|create|make)\s+(?:me\s+)?(?:a\s+)?(?:to-?do|task|reminder)(?:\s+to|\s*:)?\s+(?!lists?\b|automation\b))(.+?)\s*[.!?]?$",
    re.I,
)
# "remind me what time the dentist is": a question, asked with "remind me" and heard without its question mark
REMIND_ASKS = re.compile(r"\bremind me\s+(?:again\s+)?(?:what|where|who|whose|which|why|how|if|whether|when)\b", re.I)
_HOME = r"(?:i\s+(?P<ev>get|arrive|come|am|leave|go\s+out)(?:\s+back)?(?:\s+(?:home|the\s+house))?|i'?m\s+home)"
REMIND_PLACE_RX = re.compile(_POLITE + rf"remind me(?:\s+to)?\s+(?P<a>.+?)\s+(?:when|once|as soon as)\s+{_HOME}\s*[.!?]?$", re.I)
PLACE_REMIND_RX = re.compile(rf"^\s*(?:when|once|as soon as)\s+{_HOME},?\s+(?:please\s+)?remind me\s+(?:to\s+)?(?P<a>.+?)\s*[.!?]?$", re.I)
PLACE_MID_RX = re.compile(_POLITE + rf"remind me\s+(?:when|once|as soon as)\s+{_HOME},?\s+to\s+(?P<a>.+?)\s*[.!?]?$", re.I)
TT_DONE_RX = re.compile(
    _POLITE + r"(?:check off|cross off|mark|complete|finish(?:ed)?|i (?:just )?(?:finished|did))\s+(.+?)"
    r"(?:\s+(?:as\s+)?(?:done|complete|completed|finished))?\s+(?:in|on|from)\s+(?:my\s+)?tick\s?tick\s*[.!?]?$",
    re.I,
)
TODO_LIST_ADD_RX = re.compile(
    _POLITE + r"(?:add|put)\s+(.+?)\s+(?:to|on|onto)\s+(?:my\s+|the\s+)?(?:to-?do|reminders?|tasks?)\s*list\s*[.!?]?$",
    re.I,
)

# ---- 3. Food eaten & pantry stock --------------------------------------------------------------------------------
MEAL_SLOT = r"(?:breakfast|lunch|dinner|supper|brunch|snack)"
ATE_RX = re.compile(
    r"^\s*(?:(?:i\s+)?(?:just\s+)?ate\s+(.+?)|"
    r"log\s+(?:a\s+)?(?:meal|food)\s*:?\s*(.+?)|"
    r"(?:i\s+)?(?:just\s+)?had\s+(.+?)\s+for\s+(" + MEAL_SLOT + r")|"
    r"for\s+(" + MEAL_SLOT + r")\s+(?:i\s+)?(?:just\s+)?(?:had|ate)\s+(.+?))\s*[.!]?$",
    re.I,
)
PANTRY_ADD_RX = re.compile(
    r"^\s*(?:(?:i|we)\s+(?:just\s+)?(?:bought|picked up|restocked)\s+(.+?)"
    r"(?:\s+(?:for|in|into)\s+(?:the\s+)?(fridge|freezer|pantry))?|"
    + _POLITE[1:] + r"(?:add|put)\s+(.+?)\s+(?:to|in|into)\s+(?:my\s+|the\s+)?(fridge|freezer|pantry))\s*[.!?]?$",
    re.I,
)
PANTRY_USE_RX = re.compile(
    r"^\s*(?:(?:we(?:'re| are)|i(?:'m| am))\s+out of\s+(.+?)|"
    r"(?:i|we)\s+(?:just\s+)?(finished|used up|ran out of|tossed|threw out|threw away)\s+(?:the\s+)?(.+?)|"
    r"(?:mark|remove)\s+(?:the\s+)?(.+?)\s+(?:as\s+)?(used|finished|tossed|gone)"
    r"(?:\s+from\s+(?:the\s+)?(?:pantry|fridge|freezer))?)\s*[.!]?$",
    re.I,
)
PANTRY_PART_RX = re.compile(
    r"^\s*(?:i|we)\s+(?:only\s+)?(?:just\s+)?(?:used|took)\s+"
    r"(half|a half|quarter|a quarter|a third|third|two thirds|three quarters|part|some|a bit|a little|"
    r"\d+(?:\.\d+)?(?:/\d+)?\s*(?:%|lb|lbs|pounds?|oz|ounces?|kg|g|grams?|cups?|tbsp|tsp|pieces?|slices?)?)\s+"
    r"(?:of\s+)?(?:the\s+|my\s+|our\s+)?(.+?)"
    r"(?:\s+from\s+(?:the\s+)?(?:pantry|fridge|freezer))?\s*[.!]?$",
    re.I,
)

# ---- 4. Controlling existing automations -------------------------------------------------------------------------
AUTO_CTRL_RX = re.compile(
    _POLITE + r"(turn off|disable|pause|turn on|enable|resume|run|trigger)\s+"
    r"(?:(?:the\s+|my\s+)?(.+?)\s+automation|(?:the\s+|my\s+)?automation\s+(.+?))\s*(?:\bnow)?\s*[.!?]?$",
    re.I,
)

# ---- 5. Calendar event creation & timers -------------------------------------------------------------------------
CAL_ADD_RX = re.compile(
    _POLITE + r"(?:add|put|schedule|create)\s+(?:an?\s+(?:event|appointment|meeting)\s+)?(.+?)\s+"
    r"(?:on|to|onto)\s+(?:my\s+|the\s+)?calendar\b(.*?)\s*[.!?]?$",
    re.I,
)
CAL_SCHED_RX = re.compile(
    _POLITE + r"(?:schedule|book)\s+(?:an?\s+)?(.+?)\s+(?:(?:for|on)\s+)?"
    r"((?:today|tomorrow|next\s+\w+|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}|\d{4}-\d{2}-\d{2}).*?)\s*[.!?]?$",
    re.I,
)
TIMER_START_RX = re.compile(
    _POLITE + r"(?:set|start)\s+(?:an?\s+)?(?:(.+?)\s+timer(?:\s+(?:for|named|called)\s+(.+))?|"
    r"timer\s+for\s+(.+))\s*[.!?]?$",
    re.I,
)
# "set time for ten minutes": how a microphone hears "timer"
TIME_FOR_RX = re.compile(r"^(.*?\b(?:set|start)\s+(?:an?\s+|the\s+)?)time(\s+for\s+\S+(?:\s+\S+){0,3}\s+(?:seconds?|minutes?|hours?)\s*[.!]?)$", re.I)
TIMER_CTRL_RX = re.compile(
    _POLITE + r"(cancel|stop|pause|resume)\s+(?:the\s+|my\s+)?(?:(.+?)\s+)?timer\s*[.!?]?$",
    re.I,
)

# ---- 6. Weigh-ins, fitness goals & nudges ------------------------------------------------------------------------
WEIGH_RX = re.compile(
    r"^\s*(?:(?:i\s+)?(?:weigh|weighed(?:\s+in\s+at)?)|my\s+weight\s+is|log\s+(?:my\s+)?weight(?:\s+of)?|"
    r"weight\s*:)\s*(\d{2,3}(?:\.\d+)?)\s*(lb|lbs|pounds?|kg|kilograms?)?"
    r"(?:\s+(?:today|this\s+morning|tonight|right\s+now|now))?\s*[.!]?$",
    re.I,
)
FITNESS_GOAL_RX = re.compile(
    _POLITE + r"(?:set|change|update)\s+(?:my\s+)?(protein|calories?|kcal|carbs?|fiber|sugar|fat|steps?|"
    r"workouts?(?:\s+per\s+week)?|target\s+weight|weight\s+target|weight\s+goal|body\s+fat(?:\s+target|\s+goal)?|"
    r"sleep(?:\s+hours?|\s+goal)?|bedtime)\s*(?:goal|target)?\s*(?:to|at)\s*"
    r"([0-9:.,]*[0-9](?:\s*(?:am|pm|g|grams?|kcal|cal|lb|lbs|pounds?|kg|kilograms?|%|h|hrs?|hours?))?)\s*[.!?]?$",
    re.I,
)
NUDGE_TIME_RX = re.compile(
    _POLITE + r"nudge me(?:\s+to)?\s+(.+?)\s+at\s+(\d{1,2}(?::\d{2})?\s*(?:[ap]\.?\s?m)?)\s*[.!?]*$",
    re.I,
)
NUDGE_PLACE_RX = re.compile(
    _POLITE + r"nudge me(?:\s+to)?\s+(.+?)\s+when\s+i\s+(arrive(?:\s+home)?|get\s+home|leave(?:\s+home)?)\s*[.!?]?$",
    re.I,
)

# ---- 7. System / privacy actions (admin) -------------------------------------------------------------------------
MODE_RX = re.compile(
    _POLITE + r"(?:switch|change|set)(?:\s+(?:my\s+|the\s+)?(?:model\s+)?mode)?\s+to\s+"
    r"(private|balanced|cloud)(?:\s+mode)?\s*[.!?]?$",
    re.I,
)
BACKUP_RX = re.compile(
    _POLITE + r"(?:run|start|do)\s+(?:an?\s+)?(?:off-?site\s+)?backup(?:\s+now)?\s*[.!?]?$",
    re.I,
)
EMAIL_RX = re.compile(
    _POLITE + r"check\s+(?:my\s+|the\s+)?(?:e-?mail|inbox)(?:\s+now)?\s*[.!?]?$",
    re.I,
)

_QUESTION_START = re.compile(r"^\s*(?:(?:what|which|where|when|who|why|how|did|does|is|are|was|were|has)\b|"
                             r"(?:do|have)\s+(?:i|we|you|they|he|she|it|the|my|our|any)\b)", re.I)


def _strip_polite_q(text):
    t = (text or "").replace("’", "'").strip()
    if t.endswith("?"):
        if not _POLITE_START.match(t):
            return ""
        t = t.rstrip("?").strip()
    return t


def claims_command(text):
    """True when `text` starts with a voice.COMMAND verb ('set', 'turn', 'switch', 'run', 'start', 'stop', 'pause',
    'resume') that belongs to an Ask action rather than a house device command in App.do()."""
    t = _strip_polite_q(text)
    if not t:
        return False
    return bool(
        AUTO_CTRL_RX.match(t)
        or TIMER_START_RX.match(t)
        or TIMER_CTRL_RX.match(t)
        or FITNESS_GOAL_RX.match(t)
        or MODE_RX.match(t)
        or BACKUP_RX.match(t)
        or (re.match(r"(?:please\s+)?set\b", t, re.I) and REMINDER_ADD_RX.match(t))
    )


def _split_items(raw):
    """Split 'milk, eggs and avocados' into ['milk', 'eggs', 'avocados'] cleanly."""
    from .pantry import COMBOS
    raw = raw or ""
    for c in COMBOS:                        # "mac and cheese" is one thing to buy
        raw = re.sub(rf"\b{c}\b", lambda m: re.sub(r"\s+and\s+", " & ", m.group(), flags=re.I), raw, flags=re.I)
    parts = [p.replace(" & ", " and ") for p in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", raw.strip(), flags=re.I)]
    out = []
    for p in parts:
        s = re.sub(r"^(?:some|a|an|the)\s+", "", p.strip().rstrip(".!"), flags=re.I).strip()
        if s and s.lower() not in {x.lower() for x in out}:
            out.append(s)
    return out


def _parse_clock(raw):
    """Parse '3pm', '10:30 pm', '15:00' -> (hour, minute) or None."""
    raw = re.sub(r"([ap])\.\s?m\b\.?", r"\1m", raw or "", flags=re.I)
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", raw, re.I)
    if not m:
        return None
    h, mn, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if mn > 59 or h > 23 or (ap and (h < 1 or h > 12)):
        return None
    if ap == "pm" and h != 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    return (h, mn)


def _parse_duration(raw):
    """Parse '10 minutes', '1 hour 30 minutes', '45s', 'half an hour' -> total seconds or None."""
    from .langs import digits
    s = digits((raw or "").strip().lower())             # "ten minutes", "twenty five minutes"
    if not s:
        return None
    if re.search(r"\bhour and a half\b", s):
        return 5400
    if re.search(r"(?<!and a )\bhalf\s+(?:an?\s+)?hour\b", s):
        return 1800
    s = re.sub(r"\b(\d+) and a half\b", r"\1.5", s)     # "two and a half minutes"
    s = re.sub(r"\ban? (?=(?:hour|minute|second)\b)", "1 ", s)      # "an hour and 10 minutes"
    if re.fullmatch(r"(?:an?\s+)?hour", s):
        return 3600
    if re.fullmatch(r"(?:a\s+)?minute", s):
        return 60
    total = 0.0
    found = False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", s):
        found = True
        v = float(num)
        if unit.startswith("h"):
            total += v * 3600
        elif unit.startswith("m"):
            total += v * 60
        else:
            total += v
    if not found or total <= 0 or total > 86400:
        return None
    return int(round(total))


def _fmt_hms(secs):
    h, rem = divmod(int(secs), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _fmt_dur_words(secs):
    h, rem = divmod(int(secs), 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour" + ("s" if h != 1 else ""))
    if m:
        parts.append(f"{m} minute" + ("s" if m != 1 else ""))
    if s and not h:
        parts.append(f"{s} second" + ("s" if s != 1 else ""))
    return " ".join(parts) or f"{secs}s"


_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
           "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


_NUM_UNIT = r"(?=\s+(?:minutes?|mins?|hours?|hrs?|days?|weeks?|months?|o'?clock|[ap]\.?m\b))"
_PART_AT = {"morning": (9, 0), "afternoon": (14, 0), "evening": (18, 0), "night": (20, 0)}
_DAYWORD = r"(?:today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_MONTH = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
          r"nov(?:ember)?|dec(?:ember)?")


def _plain_times(s):
    """The same words in the forms read below: "ten minutes" -> "10 minutes", "3 p.m." -> "3pm", "at five" -> "at 5"."""
    from .langs import digits
    words_ = r"(?:(?:twenty|thirty|forty|fifty)(?:[ -](?:one|two|three|four|five|six|seven|eight|nine))?|one|two|three|four|five|six|" \
             r"seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
    s = re.sub(rf"\b{words_}\b{_NUM_UNIT}", lambda m: digits(m.group()), s, flags=re.I)
    s = re.sub(rf"\bat {words_}\b(?! (?:of|people))", lambda m: digits(m.group()), s, flags=re.I)
    return re.sub(r"(\d)\s*([ap])\.\s?m\b\.?", r"\1\2m", s, flags=re.I)


def _near(h, mn, now, day=None, part=None):
    """A clock time said without am or pm -> (hour, minute, days on from `day` or today). On a day ahead: 7 to 11 is the
    morning, 12 to 6 the afternoon. Today: the next time it comes round between 7 AM and 11 PM."""
    if h > 12 or h == 0:
        pick = [h]
    elif part:
        return (h % 12 if part == "morning" else h % 12 + 12), mn, 0
    elif day is not None and day != now.date():
        return (h if 7 <= h <= 11 else h % 12 + 12), mn, 0
    else:
        pick = [x for x in (h % 12, h % 12 + 12) if 7 <= x <= 22]
    ahead = [x for x in pick if (x, mn) > (now.hour, now.minute)]
    if ahead or day is not None:
        return (ahead or pick[-1:])[0], mn, 0
    return pick[0], mn, 1


def _extract_when(text, now_dt=None):
    """Extract (clean_text, date_obj_or_None, (h, m)_or_None, duration_secs) from a phrase like
    'dentist Tuesday at 2pm for 30 minutes', 'check the oven in 20 minutes' or 'lunch tomorrow 12-1pm'."""
    now = now_dt or datetime.now()
    now = now.replace(tzinfo=None)
    today = now.date()
    box = {"s": _plain_times((text or "").strip())}
    dur, d_obj, hm, bare, part = 3600, None, None, False, None

    def take(rx):
        """The first match, cut out of the words."""
        m = re.search(rx, box["s"], re.I)
        if m:
            box["s"] = re.sub(r"\s+", " ", box["s"][:m.start()] + " " + box["s"][m.end():]).strip()
        return m

    # "in 20 minutes", "in an hour and a half", "in 3 days"
    m = take(r"\bin\s+(an?\s+hour\s+and\s+a\s+half|half\s+an?\s+hour|(?:\d+(?:\.\d+)?|an?|a\s+couple(?:\s+of)?|a\s+few)\s+"
             r"(minutes?|mins?|hours?|hrs?|days?|weeks?|months?))\b(?!\s+(?:ago|or))")
    if m:
        unit = (m.group(2) or "hour").lower()
        num = re.match(r"\d+(?:\.\d+)?", m.group(1))
        n = 1.5 if "and a half" in m.group(1).lower() else 0.5 if m.group(1).lower().startswith("half") else float(num.group()) if num else \
            2 if "couple" in m.group(1).lower() else 3 if "few" in m.group(1).lower() else 1
        if unit[0] in "h" or unit.startswith("min"):
            at = now + timedelta(minutes=min(n, 10000) * (60 if unit[0] == "h" else 1))
            return _tidy_when(box["s"]), at.date(), (at.hour, at.minute), dur
        d_obj = today + timedelta(days=int(min(n, 3650) * (7 if unit[0] == "w" else 30 if unit.startswith("month") else 1)))

    # "2-3pm", "from 2pm to 4pm", "from 2 to 4"
    m = take(r"\b(?:from\s+|at\s+)?(\d{1,2}(?::\d{2})?)\s*(am|pm)?\s*(?:-|\u2013|to|until|till)\s*(\d{1,2}(?::\d{2})?)\s*(am|pm)\b") or \
        take(r"\bfrom\s+(\d{1,2}(?::\d{2})?)()\s*(?:-|\u2013|to|until|till)\s*(\d{1,2}(?::\d{2})?)()\b")
    if m:
        ap1, ap2 = (m.group(2) or "").lower(), (m.group(4) or "").lower()
        end = _parse_clock(m.group(3) + ap2)
        start = _parse_clock(m.group(1) + (ap1 or ap2))
        if start and end:
            if not ap2:                         # "from 2 to 4"
                start, end, bare = (start[0], start[1]), (end[0], end[1]), True
            elif not ap1 and start > end:       # "11-1pm"
                start = ((start[0] + 12) % 24, start[1])
            hm = start
            span = ((end[0] * 60 + end[1]) - (start[0] * 60 + start[1])) % (12 * 60 if bare else 24 * 60)
            dur = span * 60 or dur

    m = take(r"\bfor\s+(an?\s+hour\s+and\s+a\s+half|\d+(?:\.\d+)?\s*(?:hours?|hrs?|minutes?|mins?)|an?\s+hour|half\s+an?\s+hour)\b")
    if m:
        dur = _parse_duration(m.group(1)) or dur

    if hm is None:
        m = take(r"\b(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm))\b")
        if m:
            hm = _parse_clock(m.group(1))
    if hm is None:
        m = take(r"\b(?:at\s+)?(noon|midnight)\b")
        if m:
            hm = (12, 0) if m.group(1).lower() == "noon" else (0, 0)
    if hm is None:
        m = take(rf"\bat\s+(\d{{1,2}}:\d{{2}}|\d{{1,2}}(?=\s*(?:o'?clock\b|$|[,.;!?]|on\b|to\b|this\b|in the\b|next\b|{_DAYWORD}\b)))(?:\s*o'?clock)?")
        if m:
            hm = _parse_clock(m.group(1))
            bare = hm is not None and not m.group(1).startswith("0")

    # the part of the day: "tonight", "tomorrow morning", "in the evening"
    if take(r"\btonight\b"):
        d_obj, part = d_obj or today, "night"
        if hm is not None and not bare and hm[0] < 5:
            d_obj = today + timedelta(days=1)       # "at midnight tonight" is tomorrow's date
    else:
        m = re.search(rf"\b({_DAYWORD})\s+(morning|afternoon|evening|night)\b", box["s"], re.I)
        if m:
            part = m.group(2).lower()
            box["s"] = box["s"][:m.end(1)] + box["s"][m.end():]
        else:
            m = take(r"\b(?:first thing\s+)?(this|in the|at)\s+(morning|afternoon|evening|night)\b")
            if m:
                part = m.group(2).lower()
                d_obj = d_obj or (today if m.group(1).lower() == "this" else None)

    m_iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", box["s"])
    if d_obj is None and m_iso:
        try:
            d_obj = date.fromisoformat(m_iso.group(1))
            take(r"\b(?:on\s+)?\d{4}-\d{2}-\d{2}\b")
        except ValueError:
            pass
    if d_obj is None and take(r"\b(?:on\s+)?(?:the\s+)?day after tomorrow\b"):
        d_obj = today + timedelta(days=2)
    if d_obj is None:
        m = take(r"\b(?:on\s+)?(today|tomorrow)\b")
        if m:
            d_obj = today if m.group(1).lower() == "today" else today + timedelta(days=1)
    if d_obj is None:
        for rx, md in ((rf"\b(?:on\s+)?({_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(\d{{4}}))?\b", (1, 2)),
                       (rf"\b(?:on\s+)?(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH})\b(?:,?\s*(\d{{4}}))?", (2, 1)),
                       (r"\b(?:on|by)\s+(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?\b", (1, 2))):
            m = re.search(rx, box["s"], re.I)
            if not m:
                continue
            g = m.group(md[0])
            yr = int(m.group(3)) if m.group(3) else None
            yr = yr + 2000 if yr is not None and yr < 100 else yr
            cand = _date(yr or today.year, int(g) if g.isdigit() else _MONTHS[g[:3].lower()], int(m.group(md[1])))
            if cand and yr is None and cand < today:
                cand = _date(today.year + 1, cand.month, cand.day)
            if cand:
                d_obj = cand
                box["s"] = (box["s"][:m.start()] + " " + box["s"][m.end():]).strip()
                break
    if d_obj is None:
        m = re.search(r"\b(?:on\s+)?the\s+(\d{1,2})(?:st|nd|rd|th)(?=\s*(?:$|[,.;!?]|at\b|to\b|by\b|for\b))", box["s"], re.I)
        if m:
            d_obj = _next_dom(today, int(m.group(1)))
            if d_obj:
                box["s"] = (box["s"][:m.start()] + " " + box["s"][m.end():]).strip()
    if d_obj is None:
        m_wd = take(r"\b(?:on\s+)?(?:(next|this)\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b")
        if m_wd:
            d_obj = today + timedelta(days=(_WEEKDAYS[m_wd.group(2).lower()] - today.weekday()) % 7 or 7)
        elif take(r"\bnext week\b"):
            d_obj = today + timedelta(days=7 - today.weekday())

    if hm is not None and bare:
        h, mn, on = _near(hm[0], hm[1], now, d_obj, part)
        hm = (h, mn)
        if on:
            d_obj = today + timedelta(days=1)
    elif hm is None and part:
        hm = _PART_AT[part]
    if hm is not None and d_obj is None and hm <= (now.hour, now.minute):
        d_obj = today + timedelta(days=1)       # "at 8am" said in the afternoon
    return _tidy_when(box["s"]), d_obj, hm, dur


def _date(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _next_dom(today, n):
    """The next 15th (today counts), skipping months too short for it."""
    y, m = today.year, today.month
    for _ in range(4):
        d = _date(y, m, n)
        if d and d >= today:
            return d
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return None


def _tidy_when(s):
    s = re.sub(r"\s+", " ", s).strip(" ,.-")
    s = re.sub(r"\b(?:on|at|for|by|from)\s*$", "", s, flags=re.I).strip(" ,.-")
    return re.sub(r"^(?:(?:for|on|at|by)\s+)*to\s+", "", s, flags=re.I)


# ---- 1b. Ideas and journal entries, by voice or typed (0.39) -------------------------------------------------------
# "idea for the book: ...", "project idea, ...", "I have an idea: ...", "journal: ...", "dear journal ...",
# "note to self: ..." land on the shelf script.home_mind_remember uses, so they're saved even when the conversation
# agent is Home Mind itself (which never calls that script).
CAPTURE_RX = re.compile(
    r"^\s*(?:(?:save|log|add|file|capture|record|remember|take)\s+(?:down\s+)?(?:an?\s+|this\s+|my\s+|the\s+)?)?"
    r"(?:(?:i\s+(?:have|had|got)\s+an?|here'?s\s+an?|new|another|quick)\s+)?"
    r"(?:(?P<kind>book|framework|religion|project|app|pebble|random|business)\s+)?"
    r"(?P<what>idea|journal(?:\s+entry)?|note\s+to\s+self)"
    r"(?:\s+(?:for|about|on)\s+(?:the\s+|my\s+|a\s+|an\s+)?(?P<topic>[^:,;.!?\u2014-]{1,40}?))?"
    r"\s*(?::|,|;|\u2014|\s-\s|\.\s|\s+that\s+|\s+is\s+)\s*(?P<text>\S.{1,})$", re.I)
DEAR_JOURNAL_RX = re.compile(r"^\s*(?:dear\s+journal|add\s+to\s+my\s+journal|journal\s+this)\b[\s,:.-]*(?P<text>\S.{1,})$",
                             re.I)
_BOOK = re.compile(r"\b(?:book|framework|religion|secular|ideology|chapter|philosoph\w*)\b", re.I)
_PROJECT = re.compile(r"\b(?:project|app|apps|pebble|watch\w*|home mind|jeeves|robot\w*|rc|game|code|build|website|"
                      r"plugin|feature|firmware|lora|print|3d|cad|design|invention|business|startup|product)\b", re.I)
IDEA_SHELVES = {"book": ("ideas/book-and-framework", "Idea (book and framework)", "book ideas"),
                "projects": ("ideas/projects", "Idea (projects)", "project ideas"),
                "random": ("ideas/random", "Idea", "ideas")}


def capture_parse(text):
    """(shelf, saved text, spoken place) for an idea / journal / note-to-self, or None."""
    t = (text or "").strip()
    m = DEAR_JOURNAL_RX.match(t)
    if m:
        body = m.group("text").strip()
        return ("journal", "Journal entry: " + body, "your journal") if len(body) >= 2 else None
    m = CAPTURE_RX.match(t)
    if not m:
        return None
    body = m.group("text").strip()
    if len(body) < 2 or body.endswith("?"):
        return None                     # "idea, what should I cook?" is a question
    what = m.group("what").lower()
    if what.startswith("journal"):
        return "journal", "Journal entry: " + body, "your journal"
    if what.startswith("note"):
        return "notes", body, "your notes"
    kind, topic = (m.group("kind") or "").lower(), (m.group("topic") or "").strip()
    probe = " ".join([kind, topic, body])
    which = "book" if _BOOK.search(kind + " " + topic) else "projects" if (_PROJECT.search(kind) or topic) else \
        "book" if _BOOK.search(probe) else "projects" if _PROJECT.search(probe) else "random"
    shelf, prefix, place = IDEA_SHELVES[which]
    label = f"{prefix} for {topic}" if topic and which != "book" else prefix
    return shelf, f"{label}: {body}", f"your {place}"


async def _handle_capture(app, text, who, voice):
    parsed = capture_parse(text)
    if not parsed:
        return None
    st = getattr(getattr(app, "mind", None), "store", None)
    if st is None:
        return None
    shelf, body, place = parsed
    meta = {"said_by": who} if who else {}
    if shelf == "journal":
        meta.update(scope="personal", owner=who or "*")     # a journal is its writer's own (personal_rule first_person)
    out = st.remember(text=body, kind="note", shelf=shelf, tags=["voice"] if voice else None,
                      source="voice" if voice else "ask", meta=meta or None)
    return {"answer": f"Saved to {place}.", "hits": [], "model": None, "remembered": out, "via": "action",
            "captured": shelf}


# ---- handlers ----------------------------------------------------------------------------------------------------
async def _handle_remember(app, text, who, voice):
    m = REMEMBER_RX.match(text)
    if not m:
        return None
    private = bool(m.group(1) or m.group(2) or m.group(4) or m.group(5))
    note = (m.group(3) or m.group(6) or "").strip()
    if len(note) < 2:
        return None
    st = getattr(getattr(app, "mind", None), "store", None)
    if st is None:
        return None
    meta = {"said_by": who} if who else {}
    if private:
        meta.update(scope="personal", owner=who or "*")     # "*": the household's own people, never a guest
    out = st.remember(text=note, kind="note", shelf="inbox",
                      source="voice" if voice else "ask", meta=meta or None)
    label = "private note" if private else "note"
    return {"answer": f"Saved {label}: {note}", "hits": [], "model": None,
            "remembered": out, "via": "action"}


async def _did(ha, dom, svc, data):
    """Call a service; False when Home Assistant refused it or didn't answer, so nothing is said to be done that wasn't."""
    try:
        status = await ha.call(dom, svc, data)
    except Exception as e:  # noqa: BLE001
        log.warning("%s.%s: %s", dom, svc, e)
        return False
    return not (isinstance(status, int) and status >= 400)


def _not_done(what):
    return {"answer": f"Home Assistant didn't take that, so {what}.", "hits": [], "model": None, "error": "refused"}


def _todo_match(target, names):
    """The list item these words mean, or None: the same words, else one that holds all of them or is held by them (whole
    words, so "tea" isn't in "steak"), the closest in length."""
    def ws(x):
        return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z0-9']+", x.lower())} - {"the", "a", "an", "my", "some"}
    want = ws(target)
    same = [n for n in names if n.lower().strip() == target.lower().strip()] or [n for n in names if want and ws(n) == want]
    near = [n for n in names if want and ws(n) and (want <= ws(n) or ws(n) <= want)]
    return same[0] if same else min(near, key=lambda n: abs(len(ws(n)) - len(want))) if near else None


async def _pick_reminder_list(ha):
    """First non-shopping HA todo.* entity, or None."""
    from .hub import SHOPPING
    if not (ha and getattr(ha, "available", False)):
        return None
    try:
        ents = [s["entity_id"] for s in (await ha.states() or [])
                if str(s.get("entity_id", "")).startswith("todo.") and s["entity_id"] != SHOPPING]
        return ents[0] if ents else None
    except Exception:  # noqa: BLE001
        return None


async def _handle_todo(app, text, who, voice, now_dt=None):
    ha = getattr(app, "ha", None)
    ha_ok = bool(ha and getattr(ha, "available", False))
    from .hub import SHOPPING, _todo

    # 1. Add to shopping list
    ms = SHOP_ADD_RX.match(text)
    if ms:
        items = _split_items(ms.group(1))
        if not items:
            return None
        pantry = getattr(app, "pantry", None)
        if pantry is not None and ha_ok:
            added = await pantry.add_to_shopping(items)
            if added:
                return {"answer": f"Added {', '.join(added)} to your shopping list.",
                        "hits": [], "model": None, "shopping_added": added, "via": "action"}
        if ha_ok:
            if pantry is None:
                added = [it for it in items if await _did(ha, "todo", "add_item", {"entity_id": SHOPPING, "item": it})]
                if added:
                    return {"answer": f"Added {', '.join(added)} to your shopping list.",
                            "hits": [], "model": None, "shopping_added": added, "via": "action"}
            return _not_done("nothing was added to your shopping list")
        return {"answer": "Home Assistant isn't reachable right now, so I couldn't update your shopping list.",
                "hits": [], "model": None}

    # 2. Check off / complete an item on shopping or to-do list (a TickTick task first, when it is connected)
    tt = getattr(app, "ticktick", None)
    tt_on = bool(tt is not None and tt.connected)
    mt = TT_DONE_RX.match(text) if tt_on else None
    if mt:
        return await _tt_complete(tt, mt.group(1), required=True)
    md = TODO_DONE_RX.match(text)
    if md:
        raw_item = (md.group(1) or "").strip()
        which_list = (md.group(2) or "").lower()
        # Only intercept bare "remove X" if a list was named, or if verb was explicitly "check off"/"cross off"
        if not which_list and not re.match(_POLITE + r"(?:check off|cross off)\b", text, re.I):
            md = None
    if md:
        if tt_on and which_list not in ("shopping", "grocery", "groceries"):
            got = await _tt_complete(tt, raw_item, required=bool(which_list) or not ha_ok)
            if got:
                return got
        if not ha_ok:
            return {"answer": "Home Assistant isn't reachable right now, so I couldn't check off that item.",
                    "hits": [], "model": None}
        target = raw_item.lower().strip(" .!")
        if which_list in ("shopping", "grocery", "groceries"):
            lists = [SHOPPING]
        else:
            try:
                all_todo = [s["entity_id"] for s in (await ha.states() or [])
                            if str(s.get("entity_id", "")).startswith("todo.")]
            except Exception:  # noqa: BLE001
                all_todo = [SHOPPING]
            lists = ([e for e in all_todo if e != SHOPPING] + [SHOPPING]) if which_list else \
                ([SHOPPING] + [e for e in all_todo if e != SHOPPING])
        for ent in lists[:5]:
            found = {(it.get("summary") or "").strip(): it for it in await _todo(ha, ent) if (it.get("summary") or "").strip()}
            summary = _todo_match(target, list(found))
            if summary:
                    if not await _did(ha, "todo", "update_item", {"entity_id": ent, "item": found[summary].get("uid") or summary, "status": "completed"}):
                        return _not_done(f"{summary} is still on the list")
                    return {"answer": f"Checked off {summary}.", "hits": [], "model": None,
                            "todo_done": {"entity": ent, "item": summary}, "via": "action"}
        return {"answer": f"I couldn't find '{raw_item}' on your list.", "hits": [], "model": None}

    # 3. Add a reminder / to-do
    placed = PLACE_MID_RX.match(text) or REMIND_PLACE_RX.match(text)
    if REMIND_ASKS.search(text) and not placed:
        return None                     # a question for the brain
    if placed and getattr(app, "tracking", None) is not None:
        return _place_reminder(app, placed, who)
    mr = REMINDER_ADD_RX.match(text) or TODO_LIST_ADD_RX.match(text)
    if mr:
        raw = (mr.group(1) or "").strip()
        if not raw:
            return None
        clean, d_obj, hm, _ = _extract_when(raw, now_dt)
        item = (clean or raw)[:200]
        opts = getattr(app, "opts", None) or {}
        if tt_on and opts.get("ticktick_reminders", True) is not False:
            try:
                await tt.add(item, d_obj, hm)
                when_str = f", due {d_obj.strftime('%a %b %d')}" if d_obj else ""
                if hm:
                    when_str += f" at {datetime(2000, 1, 1, hm[0], hm[1]).strftime('%I:%M %p').lstrip('0')}"
                return {"answer": f"Added to TickTick: {item}{when_str}.", "hits": [], "model": None,
                        "ticktick_added": item, "via": "action"}
            except Exception as e:  # noqa: BLE001
                log.warning("ticktick add: %s", e)      # falls back to the Home Assistant list below
        ent = await _pick_reminder_list(ha)
        if ent and ha_ok:
            payload = {"entity_id": ent, "item": item}
            if d_obj and hm:
                payload["due_datetime"] = f"{d_obj.isoformat()} {hm[0]:02d}:{hm[1]:02d}:00"
            elif d_obj:
                payload["due_date"] = d_obj.isoformat()
            elif hm:
                today_d = (now_dt or datetime.now()).date()
                payload["due_datetime"] = f"{today_d.isoformat()} {hm[0]:02d}:{hm[1]:02d}:00"
            if not await _did(ha, "todo", "add_item", payload):
                return _not_done("the reminder wasn't saved")
            when_str = f" for {d_obj.strftime('%a %b %d')}" if d_obj else ""
            if hm:
                when_str += f" at {datetime(2000, 1, 1, hm[0], hm[1]).strftime('%I:%M %p').lstrip('0')}"
            return {"answer": f"Added reminder: {item}{when_str}.", "hits": [], "model": None,
                    "todo_added": {"entity": ent, "item": item}, "via": "action"}
        st = getattr(getattr(app, "mind", None), "store", None)
        if st is not None:
            meta = {"said_by": who} if who else {}
            if d_obj:
                meta["due"] = d_obj.isoformat()
            out = st.remember(text=raw, title=item[:80], kind="task", shelf="tasks",
                              source="voice" if voice else "ask", meta=meta or None)
            return {"answer": f"Saved task: {raw}.", "hits": [], "model": None,
                    "remembered": out, "via": "action"}
    return None


def _place_reminder(app, m, who):
    """"... when I get home" / "... when I leave": sent once, the next time that happens."""
    typ = "leave" if (m.group("ev") or "").lower().startswith(("leave", "go")) else "arrive"
    msg = m.group("a").strip()
    nid = app.tracking.add_nudge(goal=msg, trigger={"type": typ, "place": "home", "once": True}, message=msg, owner=who or None)
    return {"answer": f"I'll remind you to {msg} when you {'leave' if typ == 'leave' else 'get home'}." if not msg.lower().startswith("about ") else
            f"I'll remind you {msg} when you {'leave' if typ == 'leave' else 'get home'}.",
            "hits": [], "model": None, "nudge_id": nid, "via": "action"}


async def _tt_complete(tt, words, required=False):
    """Complete the one open TickTick task the words name. required: say so when none matches (a list was named);
    otherwise None lets the Home Assistant lists try."""
    found = tt.find(words)
    if len(found) == 1:
        try:
            name = await tt.complete(found[0])
        except Exception as e:  # noqa: BLE001
            return {"answer": f"I couldn't check that off in TickTick: {e}", "hits": [], "model": None}
        return {"answer": f"Checked off {name} in TickTick.", "hits": [], "model": None,
                "ticktick_done": name, "via": "action"}
    if len(found) > 1:
        names = [d["meta"].get("summary") or d["title"] for d in found[:4]]
        return {"answer": "More than one task matches: " + "; ".join(names) + ". Which one?", "hits": [],
                "model": None}
    if required:
        return {"answer": f"I couldn't find an open TickTick task called '{words.strip()}'.", "hits": [], "model": None}
    return None


SLOT_AT = {"breakfast": (8, 0), "brunch": (11, 0), "lunch": (12, 30), "dinner": (18, 30), "supper": (18, 30)}
# bought, but not to eat ("I bought a new car" went into the pantry)
NOT_FOOD = re.compile(r"\b(?:cars?|trucks?|bikes?|tickets?|house|home|condo|phones?|laptops?|computers?|tablets?|ipads?|games?|books?|shirts?|shoes?|"
                      r"pants|jeans|clothes|dress(?:es)?|jackets?|coats?|socks|gifts?|presents?|gas|gasoline|stocks|shares|printers?|filament|tvs?|chairs?|"
                      r"tables?|desks?|lamps?|beds?|mattress(?:es)?|tools?|drills?|screws|paper towels|toilet paper|tissues|napkins|batter(?:y|ies)|soap|"
                      r"shampoo|toothpaste|detergent|bleach|cleaner|trash bags|light ?bulbs?|filters?|flowers|plants?|furniture|headphones|watch(?:es)?|"
                      r"(?:dog|cat|pet) food|toys?|insurance|subscription|flights?|course|supplies)\b", re.I)


def _eaten_at(food, slot, now):
    """(the food, when it was eaten or None for now): "pizza last night", "eggs yesterday", breakfast told in the evening."""
    day = now.date()
    m = re.search(r"\s*\b(yesterday|last night)\b", food, re.I)
    if m:
        day -= timedelta(days=1)
        food = (food[:m.start()] + food[m.end():]).strip()
        h, mn = SLOT_AT.get(slot) or ((20, 0) if m.group(1).lower() == "last night" else (12, 30))
    elif slot in SLOT_AT and now.hour * 60 + now.minute > SLOT_AT[slot][0] * 60 + SLOT_AT[slot][1] + 180:
        h, mn = SLOT_AT[slot]
    else:
        return food, None
    return food, datetime(day.year, day.month, day.day, h, mn).timestamp()


async def _handle_pantry(app, text, who, voice, now_dt=None):
    pantry = getattr(app, "pantry", None)
    if pantry is None:
        return None
    src = "voice" if voice else "ask"

    # 1. Meal eaten
    now = now_dt or datetime.now()
    ma = ATE_RX.match(text)
    if ma:
        food = (ma.group(1) or ma.group(2) or ma.group(3) or ma.group(6) or "").strip()
        slot = (ma.group(4) or ma.group(5) or "").strip().lower()
        if food and len(food) >= 2:
            food, at = _eaten_at(food, slot, now)
            full = f"{food} ({slot})" if slot else food
            try:
                out = pantry.ate(full, source=src, when=at)
            except ValueError:
                return None             # a question, not a meal: it is answered instead
            if out.get("id") and hasattr(app, "_spawn"):
                mid = out["id"]
                app._spawn(f"estimate:{mid}", lambda: pantry.estimate(mid, full))
            return {"answer": f"Logged meal: {full}.", "hits": [], "model": None,
                    "meal_logged": out, "via": "action"}

    # 2. Pantry stocked / bought
    mp = PANTRY_ADD_RX.match(text)
    if mp:
        raw = (mp.group(1) or mp.group(3) or "").strip()
        loc = (mp.group(2) or mp.group(4) or "").strip().lower() or None
        parsed = pantry.parse_list(raw)
        if not mp.group(3) and not loc:
            parsed = [(n, a) for n, a in parsed if not NOT_FOOD.search(n)]
        if parsed:
            added = [pantry.add(n, a, loc, source=src) for n, a in parsed]
            names = ", ".join(x.get("name") or n for x, (n, _) in zip(added, parsed))
            where = f" ({loc})" if loc else ""
            return {"answer": f"Added to pantry{where}: {names}.", "hits": [], "model": None,
                    "pantry_added": added, "via": "action"}

    # 3a. Pantry partial consumption ("I used half the milk", "I took 2 eggs", "I only used part of the chicken")
    from .langs import digits
    mpt = PANTRY_PART_RX.match(re.sub(r"\b(used|took)\s+an?\s+(?!half|quarter|third|bit|little|dozen)", r"\1 1 ", digits(text), flags=re.I))
    if mpt:
        used_s = (mpt.group(1) or "").strip()
        item_name = (mpt.group(2) or "").strip()
        if item_name and hasattr(pantry, "use_part"):
            res = pantry.use_part(name=item_name, used=used_s)
            if res.get("found"):
                if res.get("partial"):
                    ans = f"Updated {res['name']}: {res['amount']}."
                else:
                    ans = f"Marked {res['name']} as used up."
                return {"answer": ans, "hits": [], "model": None,
                        "pantry_part": res, "via": "action"}
            # not something in the pantry: "I took 2 ibuprofen", "I took some photos" are somebody else's to answer

    # 3. Pantry used / finished / tossed
    mu = PANTRY_USE_RX.match(text)
    if mu:
        verb = (mu.group(2) or mu.group(5) or "used").lower()
        raw = (mu.group(1) or mu.group(3) or mu.group(4) or "").strip()
        status = "tossed" if any(w in verb for w in ("toss", "threw")) else "used"
        names = [n for n, _ in pantry.parse_list(raw)] or _split_items(raw)
        if names:
            done = [pantry.use(n, status) for n in names]
            label = "tossed" if status == "tossed" else "used up"
            gone = [d["name"] for d in done if d.get("found")]
            if not gone:
                if not mu.group(1):
                    return None             # "I finished my homework"
                return {"answer": f"I didn't have {_say_list(names)} in the pantry list, so there was nothing to take off.", "hits": [],
                        "model": None, "pantry_used": done, "via": "action"}
            return {"answer": f"Marked as {label}: {', '.join(gone)}.", "hits": [], "model": None,
                    "pantry_used": done, "via": "action"}
    return None


SENSITIVE_AUTO = re.compile(r"\block\b|\bunlock|\balarm|\barm\b|\bdisarm|\bdoor|\bgarage|\bgate|\bsecurity|"
                            r"\bvalve|\bwater main|\bopener|\blatch|\bbuzzer|\bentry|\bheater|\bstove|\boven", re.I)
SENSITIVE_CFG = re.compile(r"\b(?:lock|alarm_control_panel|valve)\.|\bcover\.(?:open|toggle|set_cover_position)|"
                           r"\bscript\.|\bscene\.(?:create|apply)|\bautomation\.(?:trigger|turn_on|turn_off)|"
                           r"unlock|disarm|garage|gate|opener|latch|buzzer|heater", re.I)


def automation_is_sensitive(eid, name, cfg):
    """Does running (or stopping) this automation touch a lock, the alarm, a door, a valve, a heater, or a script whose
    steps can't be seen? An automation whose config can't be read is judged by its name."""
    if SENSITIVE_AUTO.search(f"{eid} {name}".replace("_", " ")):
        return True
    if cfg is None:
        return False
    return bool(SENSITIVE_CFG.search(json.dumps(cfg, default=str)))


async def _handle_automation_ctrl(app, text):
    m = AUTO_CTRL_RX.match(text)
    if not m:
        return None
    verb = m.group(1).lower()
    target = (m.group(2) or m.group(3) or "").strip()
    if not target:
        return None
    ha = getattr(app, "ha", None)
    eng = getattr(app, "engine", None)
    candidates = {}
    if eng is not None:
        for eid, info in (getattr(eng, "autos", None) or {}).items():
            candidates[eid] = info.get("name") or info.get("alias") or eid
    if ha and getattr(ha, "available", False):
        try:
            for s in await ha.states() or []:
                eid = s.get("entity_id") or ""
                if eid.startswith("automation."):
                    candidates.setdefault(eid, (s.get("attributes") or {}).get("friendly_name") or eid)
        except Exception:  # noqa: BLE001
            pass
    if not candidates:
        return {"answer": "I couldn't load your Home Assistant automations right now.", "hits": [], "model": None}

    q_low = target.lower()
    q_toks = set(re.findall(r"[a-z0-9]+", q_low))
    exact = [e for e, n in candidates.items() if n.lower() == q_low or e.lower() == q_low or e.lower() == f"automation.{q_low}"]
    hits = exact or [e for e, n in candidates.items() if q_low in n.lower() or q_low in e.lower()]
    if not hits and q_toks:
        hits = [e for e, n in candidates.items() if q_toks <= set(re.findall(r"[a-z0-9]+", f"{n} {e}".lower()))]
    if not hits:
        return {"answer": f"I couldn't find an automation matching '{target}'.", "hits": [], "model": None}
    if len(hits) > 1:
        names = [candidates[e] for e in hits[:5]]
        return {"answer": f"Which automation: {', '.join(names)}?", "which": names, "hits": [], "model": None}

    eid = hits[0]
    name = candidates[eid]
    owned = eng is not None and eid in (getattr(eng, "owned", None) or ())
    # red-team: running an automation that unlocks, opens or disarms (or switching off one that locks or arms) by a
    # spoken or typed request skipped every safety layer; those are left to the Home Assistant app
    cfg = ((getattr(eng, "autos", None) or {}).get(eid) or {}).get("config") if eng is not None else None
    if cfg is None and ha and getattr(ha, "available", False) and hasattr(ha, "automation_config"):
        try:
            cfg = await ha.automation_config(eid)
        except Exception:  # noqa: BLE001
            cfg = None
    if automation_is_sensitive(eid, name, cfg):
        return {"answer": f"{name} works a lock, the alarm, a door or a script I can't see inside, so I won't "
                          f"{'run it' if verb in ('run', 'trigger') else verb.split()[0] + ' it ' + ' '.join(verb.split()[1:])}".rstrip() + 
                          " from here. Use the Home Assistant app.",
                "hits": [], "model": None, "refused": "sensitive automation", "via": "action"}
    if verb in ("run", "trigger"):
        if owned:
            await eng.run_now(eid)
        elif ha and getattr(ha, "available", False):
            if not await _did(ha, "automation", "trigger", {"entity_id": eid}):
                return _not_done("it didn't run")
        else:
            return {"answer": "Home Assistant isn't reachable right now.", "hits": [], "model": None}
        return {"answer": f"Triggered automation {name}.", "hits": [], "model": None,
                "automation_action": {"entity_id": eid, "op": "trigger"}, "via": "action"}
    if verb in ("turn off", "disable", "pause"):
        if owned:
            await eng.retire([eid])
        elif ha and getattr(ha, "available", False):
            if not await _did(ha, "automation", "turn_off", {"entity_id": eid}):
                return _not_done("it's still on")
        else:
            return {"answer": "Home Assistant isn't reachable right now.", "hits": [], "model": None}
        return {"answer": f"Turned off automation {name}.", "hits": [], "model": None,
                "automation_action": {"entity_id": eid, "op": "turn_off"}, "via": "action"}
    # turn on / enable / resume
    if ha and getattr(ha, "available", False):
        if not await _did(ha, "automation", "turn_on", {"entity_id": eid}):
            return _not_done("it's still off")
        return {"answer": f"Turned on automation {name}.", "hits": [], "model": None,
                "automation_action": {"entity_id": eid, "op": "turn_on"}, "via": "action"}
    return {"answer": "Home Assistant isn't reachable right now.", "hits": [], "model": None}


async def _pick_calendar(app):
    ha = getattr(app, "ha", None)
    if not (ha and getattr(ha, "available", False)):
        return None, None
    try:
        states = await ha.states() or []
    except Exception:  # noqa: BLE001
        return None, None
    cals = [(s["entity_id"], (s.get("attributes") or {}).get("friendly_name") or s["entity_id"])
            for s in states if str(s.get("entity_id", "")).startswith("calendar.")]
    # one that takes events: a subscribed feed or a holiday calendar can only be read (CREATE_EVENT is feature 1)
    can = {s["entity_id"]: (s.get("attributes") or {}).get("supported_features") for s in states}
    cals = [(e, n) for e, n in cals if can.get(e) is None or int(can[e]) & 1]
    if not cals:
        return None, None
    # Prefer a writable personal/household calendar over journal/holiday/birthday calendars
    skip = re.compile(r"journal|holiday|birthday|week_number|trash|garbage", re.I)
    for eid, name in cals:
        if not skip.search(f"{eid} {name}"):
            return eid, name
    return cals[0]


async def _handle_calendar(app, text, now_dt=None):
    m = CAL_ADD_RX.match(text)
    if m:
        combined = f"{m.group(1)} {m.group(2)}".strip()
    else:
        m = CAL_SCHED_RX.match(text)
        if not m:
            return None
        combined = f"{m.group(1)} {m.group(2)}".strip()
    title, d_obj, hm, dur = _extract_when(combined, now_dt)
    if not title or d_obj is None:
        if hm is not None and title:
            d_obj = (now_dt or datetime.now()).date()
        else:
            return None
    eid, cname = await _pick_calendar(app)
    if not eid:
        return {"answer": "I couldn't find a Home Assistant calendar that takes new events.",
                "hits": [], "model": None}
    payload = {"entity_id": eid, "summary": title[:200]}
    if hm is not None:
        start = datetime(d_obj.year, d_obj.month, d_obj.day, hm[0], hm[1])
        end = start + timedelta(seconds=dur)
        payload["start_date_time"] = start.strftime("%Y-%m-%d %H:%M:%S")
        payload["end_date_time"] = end.strftime("%Y-%m-%d %H:%M:%S")
        when_str = f"{start.strftime('%a %b %d')} at {start.strftime('%I:%M %p').lstrip('0')}"
    else:
        payload["start_date"] = d_obj.isoformat()
        payload["end_date"] = (d_obj + timedelta(days=1)).isoformat()
        when_str = f"{d_obj.strftime('%a %b %d')} (all day)"
    if not await _did(app.ha, "calendar", "create_event", payload):
        return _not_done("the event wasn't added")
    cal_mod = getattr(app, "calendars", None)
    if cal_mod is not None and hasattr(app, "_spawn"):
        app._spawn("cal_sync", cal_mod.sync)
    return {"answer": f"Added '{title}' to {cname} on {when_str}.", "hits": [], "model": None,
            "calendar_event": payload, "via": "action"}


async def _ha_timers(ha):
    if not (ha and getattr(ha, "available", False)):
        return []
    try:
        return [s for s in (await ha.states() or []) if str(s.get("entity_id", "")).startswith("timer.")]
    except Exception:  # noqa: BLE001
        return []


def _timer_name(s):
    return (s.get("attributes") or {}).get("friendly_name") or s["entity_id"]


def _said_timer(label):
    return f"{label} timer" if label.lower() != "timer" else "the timer"


def _start_local(app, label, secs, words, who):
    """A timer kept here: a notification when it's done. app._ask_timers holds the running tasks, _ask_timer_info when each
    ends, or what was left of one that is paused."""
    ha = getattr(app, "ha", None)
    timers, info = app.__dict__.setdefault("_ask_timers", {}), app.__dict__.setdefault("_ask_timer_info", {})
    old = timers.pop(label, None)
    if old and not old.done():
        old.cancel()

    async def _ring():
        try:
            await asyncio.sleep(secs)
            msg = f"{label} ({words}) is done."
            if ha and getattr(ha, "available", False):
                await ha.notify("Timer done", msg, nid="home_mind_timer")
                phone = app.phone_of(who) if who and hasattr(app, "phone_of") else None
                if phone:
                    await ha.push(phone, {"title": "Timer done", "message": msg}, tier="important", now=True)
        except asyncio.CancelledError:
            pass
        finally:
            if timers.get(label) is asyncio.current_task():     # not the new timer that replaced this one
                timers.pop(label, None)
                info.pop(label, None)

    info[label] = {"ends": time.time() + secs, "left": None, "words": words, "who": who}
    timers[label] = asyncio.ensure_future(_ring())


async def _change_timer(app, op, label):
    """Cancel, pause or resume the timer that's meant, never another one."""
    ha = getattr(app, "ha", None)
    timers, info = app.__dict__.setdefault("_ask_timers", {}), app.__dict__.setdefault("_ask_timer_info", {})
    want = {"pause": ("active",), "resume": ("paused",)}.get(op, ("active", "paused"))
    going = [(_timer_name(s), s["entity_id"]) for s in await _ha_timers(ha) if s.get("state") in want]
    for k in set(timers) | set(info):
        state = "paused" if (info.get(k) or {}).get("left") is not None else "active"
        if state in want:
            going.append((k, None))
    if label:
        going = [g for g in going if label in g[0].lower()]
    if not going:
        return {"answer": f"There isn't {'a ' + label + ' timer' if label else 'an active timer'} to change right now.", "hits": [], "model": None}
    if len(going) > 1:
        names = [n for n, _ in going]
        return {"answer": f"Which timer: {', '.join(names[:5])}?", "which": names, "hits": [], "model": None}
    name, eid = going[0]
    past = {"pause": "Paused", "resume": "Resumed"}.get(op, "Cancelled")
    if eid:
        svc = {"pause": "pause", "resume": "start"}.get(op, "cancel")
        if not await _did(ha, "timer", svc, {"entity_id": eid}):
            return _not_done(f"{name} is as it was")
        return {"answer": f"{past} {name}.", "hits": [], "model": None, "timer": {"entity_id": eid, "op": svc}, "via": "action"}
    if op == "resume":
        i = info[name]
        _start_local(app, name, max(1, round(i["left"])), i["words"], i["who"])
    else:
        task = timers.pop(name, None)
        if task and not task.done():
            task.cancel()
        if op == "pause":
            info[name]["left"] = max(1, info[name]["ends"] - time.time())
        else:
            info.pop(name, None)
    return {"answer": f"{past} {_said_timer(name)}.", "hits": [], "model": None,
            "timer": {"name": name, "op": "cancel" if past == "Cancelled" else op}, "via": "action"}


async def _handle_timer(app, text, who):
    ha = getattr(app, "ha", None)
    mc = TIMER_CTRL_RX.match(text)
    if mc:
        return await _change_timer(app, mc.group(1).lower(), (mc.group(2) or "").strip().lower())

    from .langs import digits
    ms = TIMER_START_RX.match(TIME_FOR_RX.sub(r"\1timer\2", digits(text)))
    if not ms:
        return None
    if ms.group(3):
        dur_raw = ms.group(3)
        name = "Timer"
    else:
        first, second = (ms.group(1) or "").strip(), (ms.group(2) or "").strip()
        if _parse_duration(first):
            dur_raw = first
            rem = re.sub(r"\b\d+(?:\.\d+)?\s*-?\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b|\bhalf\s+an?\s+hour\b|\band\b",
                         "", first, flags=re.I).strip(" ,.-")
            name = second or rem or "Timer"
        elif _parse_duration(second):
            dur_raw = second
            name = first or "Timer"
        else:
            dur_raw = first
            name = "Timer"
    secs = _parse_duration(dur_raw)
    if not secs:
        return None
    hms = _fmt_hms(secs)
    words = _fmt_dur_words(secs)
    label = name.strip() or "Timer"

    # a Home Assistant timer when one is free: the one called that, or any for a timer without a name. One that's
    # already running is never started over
    free = [s for s in await _ha_timers(ha) if s.get("state") == "idle"]
    pick = next((s for s in free if label != "Timer" and label.lower() in _timer_name(s).lower()), None) or \
        (free[0] if free and label == "Timer" else None)
    if pick and await _did(ha, "timer", "start", {"entity_id": pick["entity_id"], "duration": hms}):
        return {"answer": f"Started {_timer_name(pick)} for {words}.", "hits": [], "model": None,
                "timer": {"entity_id": pick["entity_id"], "duration": hms, "seconds": secs}, "via": "action"}

    _start_local(app, label, secs, words, who)
    title_lbl = f"{label} timer" if label.lower() != "timer" else "a timer"
    return {"answer": f"Started {title_lbl} for {words}.", "hits": [], "model": None,
            "timer": {"name": label, "duration": hms, "seconds": secs, "local": True}, "via": "action"}


async def _handle_weigh_in(app, text, who, voice):
    m = WEIGH_RX.match(text)
    if not m:
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "lb").lower()
    from .body import KG_LB, note_text
    lb = val * KG_LB if unit.startswith("k") else val
    if not (50 <= lb <= 600):
        return None
    st = getattr(getattr(app, "mind", None), "store", None)
    if st is None:
        return None
    when = datetime.now().astimezone()
    ts = when.astimezone(timezone.utc).isoformat()
    vals = {"weight": round(lb, 1)}
    note = note_text(when, vals)
    meta = {"weigh_in": ts, "series": "weigh-in", "weight": round(lb, 1)}
    meta.update({"said_by": who} if who else {}, scope="personal", owner=who or "*")     # never a guest's to hear
    out = st.remember(text=note, title=note.split(": my ")[0] + f": {lb:.1f} lb",
                      kind="fact", shelf="body/weight", tags=["weight", "scale", "body"],
                      source="voice" if voice else "ask", meta=meta, at=when.timestamp())
    return {"answer": f"Logged weigh-in: {lb:.1f} lb.", "hits": [], "model": None,
            "weigh_in": out, "via": "action"}


_GOAL_MAP = {
    "protein": ("protein_g", "g"),
    "calorie": ("calories", "kcal"),
    "calories": ("calories", "kcal"),
    "kcal": ("calories", "kcal"),
    "carb": ("carbs_g", "g"),
    "carbs": ("carbs_g", "g"),
    "fiber": ("fiber_g", "g"),
    "sugar": ("sugar_g", "g"),
    "fat": ("fat_g", "g"),
    "step": ("steps", "steps"),
    "steps": ("steps", "steps"),
    "workout": ("workouts_per_week", "workouts/week"),
    "workouts": ("workouts_per_week", "workouts/week"),
    "workouts per week": ("workouts_per_week", "workouts/week"),
    "target weight": ("weight_target", "lb"),
    "weight target": ("weight_target", "lb"),
    "weight goal": ("weight_target", "lb"),
    "body fat": ("body_fat_target", "%"),
    "body fat target": ("body_fat_target", "%"),
    "body fat goal": ("body_fat_target", "%"),
    "sleep": ("sleep_hours", "hours"),
    "sleep hours": ("sleep_hours", "hours"),
    "sleep goal": ("sleep_hours", "hours"),
    "bedtime": ("bedtime", ""),
}


async def _handle_fitness_goal(app, text):
    m = FITNESS_GOAL_RX.match(text)
    if not m:
        return None
    fit = getattr(app, "fitness", None)
    if fit is None:
        return None
    metric = re.sub(r"\s+", " ", m.group(1).lower().strip())
    raw_val = re.sub(r"(?<=\d),(?=\d{3})", "", m.group(2).strip())           # "2,000"
    metric = {"workout per week": "workouts per week", "sleep hour": "sleep hours"}.get(metric, metric)
    key, unit = _GOAL_MAP.get(metric, (None, None))
    if not key:
        return None
    if key == "bedtime":
        hm = _parse_clock(raw_val)
        if hm is None:
            return None
        if not re.search(r"[ap]m", raw_val, re.I) and 6 <= hm[0] <= 12:
            hm = ((hm[0] + 12) % 24, hm[1])         # in bed by 11 is 11 PM, by 12 midnight
        val = f"{hm[0]:02d}:{hm[1]:02d}"
    else:
        nm = re.match(r"^(\d+(?:\.\d+)?)\s*([a-z%]*)$", raw_val, re.I)
        if not nm:
            return None
        num = float(nm.group(1))
        if key == "weight_target" and nm.group(2).lower().startswith("k"):
            from .body import KG_LB
            num = round(num * KG_LB, 1)
        val = num
    try:
        goals = fit.set_goals({key: val})
    except ValueError as e:
        return {"answer": f"Couldn't update that goal: {e}", "hits": [], "model": None}
    shown = goals.get(key, val)
    suffix = f" {unit}" if unit else ""
    return {"answer": f"Updated {metric} goal to {shown}{suffix}.", "hits": [], "model": None,
            "goals": goals, "via": "action"}


async def _handle_nudge(app, text, who, now_dt=None):
    tk = getattr(app, "tracking", None)
    if tk is None:
        return None
    mt = NUDGE_TIME_RX.match(text)
    if mt:
        msg = mt.group(1).strip()
        hm = _parse_clock(mt.group(2))
        if msg and hm is not None:
            if not re.search(r"[ap]\.?\s?m", mt.group(2), re.I) and not mt.group(2).startswith("0"):
                hm = _near(hm[0], hm[1], now_dt or datetime.now())[:2]
            at = f"{hm[0]:02d}:{hm[1]:02d}"
            nid = tk.add_nudge(goal=msg, trigger={"type": "time", "at": at}, message=msg, owner=who or None)
            pretty = datetime(2000, 1, 1, hm[0], hm[1]).strftime("%I:%M %p").lstrip("0")
            return {"answer": f"Added nudge: '{msg}' at {pretty}.", "hits": [], "model": None,
                    "nudge_id": nid, "via": "action"}
    mp = NUDGE_PLACE_RX.match(text)
    if mp:
        msg = mp.group(1).strip()
        ev = mp.group(2).lower()
        typ = "leave" if "leave" in ev else "arrive"
        if msg:
            nid = tk.add_nudge(goal=msg, trigger={"type": typ, "place": "home"}, message=msg, owner=who or None)
            when_str = "when you leave home" if typ == "leave" else "when you get home"
            return {"answer": f"Added nudge: '{msg}' {when_str}.", "hits": [], "model": None,
                    "nudge_id": nid, "via": "action"}
    return None


async def _handle_system(app, text, who):
    mm = MODE_RX.match(text)
    if mm:
        modes = getattr(app, "modes", None)
        if modes is None:
            return None
        mode = mm.group(1).lower()
        set_to = modes.set_mode(mode, who or None)
        return {"answer": f"Switched model mode to {set_to}.", "hits": [], "model": None,
                "mode": set_to, "via": "action"}
    if BACKUP_RX.match(text):
        off = getattr(app, "offsite", None)
        if off is None:
            return None
        res = await off.run()
        if isinstance(res, dict) and res.get("error"):
            return {"answer": f"Backup couldn't run: {res['error']}", "hits": [], "model": None}
        fname = (res or {}).get("file") or "backup"
        return {"answer": f"Backup complete ({fname}).", "hits": [], "model": None,
                "backup": res, "via": "action"}
    if EMAIL_RX.match(text):
        mb = getattr(app, "mailbox", None)
        if mb is None:
            return None
        if not getattr(mb, "on", False):
            return {"answer": "Email isn't configured yet — set email_host, email_user, and email_password in options.",
                    "hits": [], "model": None}
        res = await asyncio.to_thread(mb.run)
        filed = (res or {}).get("filed", 0)
        read = (res or {}).get("read", 0)
        return {"answer": f"Checked email: {read} read, {filed} filed.", "hits": [], "model": None,
                "email": res, "via": "action"}
    return None


# ---- 0. The time and the date (no model needed) ---------------------------------------------------------------
CLOCK_RX = re.compile(
    r"^\s*(?:(?:hey|ok(?:ay)?|so)[,\s]+)?(?:(?:can|could)\s+you\s+tell\s+me\s+)?(?:"
    r"what\s+time\s+is\s+it|what(?:'s|\s+is)\s+the\s+time|"
    r"what(?:'s|\s+is)\s+(?:the\s+|today'?s\s+)?date|what\s+date\s+is\s+it|"
    r"what\s+day\s+is\s+(?:it|today)|what(?:'s|\s+is)\s+today"
    r")(?:\s+(?:now|right\s+now|today|please))*\s*[?.!]*\s*$",
    re.I,
)


# ---- Files (0.56, drive.py): "find my lease", "where's the dishwasher manual", "send my lease to my phone" -------
FILE_STRONG = re.compile(r"\b(?:files?|documents?|docs?|pdfs?|scans?|scanned|paperwork|spreadsheets?|uploads?|"
                         r"attachments?)\b", re.I)
_DET = r"(?:(?:my|the|our|a|an|that|this|any)\s+)?"
FILE_SEND_RX = re.compile(r"^\s*(?:please\s+|can you\s+|could you\s+|would you\s+)?(?:send|text|push|share)\s+"
                          r"(?:me\s+)?" + _DET + r"(.+?)(\s+to\s+(?:me|my\s+(?:phone|iphone|cell|mobile)))?\s*[.!?]?$", re.I)
FILE_FIND_RX = re.compile(r"^\s*(?:please\s+|can you\s+|could you\s+|would you\s+)?(?:find|pull up|bring up|look for|"
                          r"look up|search for|search my files for|show me|open|get(?: me)?|fetch)\s+(?:me\s+)?" + _DET +
                          r"(.+?)\s*[.!?]?$", re.I)
FILE_WHERE_RX = re.compile(r"^\s*(?:where(?:'s|\s+is|\s+are|\s+did\s+(?:i|we)\s+(?:put|save|keep|store)|'d\s+(?:i|we)\s+"
                           r"(?:put|save))|do\s+(?:i|we)\s+have|have\s+(?:i|we)\s+got|is\s+there)\s+" + _DET +
                           r"(.+?)\s*[.!?]?$", re.I)
FILE_LIST_RX = re.compile(r"^\s*(?:(?:what|which)\s+files\s+(?:do\s+(?:i|we)\s+have|are\s+there)|list\s+(?:my|the|our)\s+"
                          r"files|what'?s\s+in\s+(?:my|the|our)\s+(.+?)\s+folder)(?:\s+in\s+(?:my\s+|the\s+|our\s+)?"
                          r"(.+?)(?:\s+folder)?)?\s*[.!?]?$", re.I)
FILE_IT_RX = re.compile(r"^\s*(?:please\s+)?(?:send|text|push)\s+(?:it|that|that file|this|that one)(?:\s+to\s+(?:me|my\s+"
                        r"(?:phone|iphone|cell|mobile)))?(?:\s+please)?\s*[.!?]?$", re.I)
FILE_YES_RX = re.compile(r"^\s*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please|please do|do it|go ahead|send it)"
                         r"(?:\s+please)?\s*[.!]?$", re.I)
FILE_LAST_SECONDS = 600
FILE_YES_SECONDS = 180


def _when(ts):
    try:
        d = datetime.fromtimestamp(float(ts))
    except (TypeError, ValueError, OSError):
        return ""
    if d.date() == date.today():
        return "today"
    if d.date() == date.today() - timedelta(days=1):
        return "yesterday"
    return f"{d:%b} {d.day}" + ("" if d.year == date.today().year else f", {d.year}")


def _where_said(d):
    return f"in your {d['folder'].replace('/', ', ')} folder" if d.get("folder") else "in your files"


def _say_list(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _remember_file(app, who, d, asked, conv):
    app.mind.store.kv_set(f"drive_last:{(who or '').lower()}", {"id": d["id"], "at": time.time(), "asked": asked,
                                                                 "conv": conv or ""})


def _last_file(app, who, seconds, conv=None, asked=False):
    v = app.mind.store.kv_get(f"drive_last:{(who or '').lower()}") or {}
    if not v or time.time() - float(v.get("at") or 0) > seconds:
        return None
    if asked and not v.get("asked"):
        return None
    if asked and conv and v.get("conv") and v["conv"] != conv:
        return None
    try:
        return app.drive.get(v["id"])
    except (KeyError, ValueError):
        return None


async def _app_slug(app):
    """This app's slug, for the panel link (/hassio/ingress/<slug>): asked of the Supervisor once."""
    s = getattr(app, "_own_slug", None)
    if s:
        return s
    import os
    try:
        from .ha import SUPERVISOR
        import aiohttp
        async with app.ha.session.get(f"{SUPERVISOR}/addons/self/info",
                                      headers={"Authorization": f"Bearer {app.ha.token}"},
                                      timeout=aiohttp.ClientTimeout(total=5)) as r:
            if r.status == 200:
                s = ((await r.json()).get("data") or {}).get("slug")
    except Exception:  # noqa: BLE001
        s = None
    if not s:
        s = (os.environ.get("HOSTNAME") or "home-mind").replace("-", "_")
    app._own_slug = s
    return s


async def _phone_target(app, who):
    t = app.phone_of(who) if who and hasattr(app, "phone_of") else None
    if t:
        return t
    try:
        for d in await app.ha.get_json("services") or []:
            if d.get("domain") == "notify":
                for name in sorted(d.get("services", {})):
                    if name.startswith("mobile_app_"):
                        return f"notify.{name}"
    except Exception:  # noqa: BLE001
        return None
    return None


async def send_file(app, d, who):
    """A phone notification that opens the file in the Home Mind panel. Returns an answer dict."""
    target = await _phone_target(app, who)
    if not target:
        return {"answer": f"I couldn't find a phone to send it to. {d['name']} is {_where_said(d)} on the Files page.",
                "hits": [], "model": None, "via": "files", "file": {"id": d["id"], "name": d["name"]}}
    link = f"/hassio/ingress/{await _app_slug(app)}/files/{d['id']}"
    status = await app.ha.push(target, {"title": "Home Mind", "message": f"{d['name']}: tap to open it.",
                                        "data": {"url": link, "clickAction": link, "tag": f"hm_file_{d['id']}"}},
                               tier="important", now=True)
    app.mind.store.kv_set("drive_sent", {"id": d["id"], "name": d["name"], "at": time.time()})
    ok = status not in ("failed", "duplicate", "capped", "quiet", "travel")
    return {"answer": "Sent it to your phone. Tap the notification to open it." if ok else
            f"I couldn't send it to your phone just now. It's {_where_said(d)} on the Files page.",
            "hits": [], "model": None, "via": "files", "file": {"id": d["id"], "name": d["name"]}, "sent": ok}


async def _handle_files(app, b, raw, who, voice, scope="admin"):
    """Find or send a file kept in Files. None when the words aren't about a file Home Mind has."""
    dv = getattr(app, "drive", None)
    if dv is None or not dv.ready:
        return None
    from .tokens import allows
    t = (raw or "").replace("’", "'").strip()
    conv = b.get("conversation_id")
    can_send = allows(scope, "write")       # a notification is sent: not for a read-only token
    if FILE_IT_RX.match(t) and can_send:
        d = _last_file(app, who, FILE_LAST_SECONDS)
        return await send_file(app, d, who) if d else None
    if FILE_YES_RX.match(t) and can_send:
        d = _last_file(app, who, FILE_YES_SECONDS, conv, asked=True)
        if d:
            _remember_file(app, who, d, False, conv)
            return await send_file(app, d, who)
        return None
    m = FILE_LIST_RX.match(t)
    if m:
        await asyncio.to_thread(dv.scan_if_stale, 60)
        folder = (m.group(1) or m.group(2) or "").strip()
        fs = []
        if folder:
            want = folder.lower()
            known = [f["folder"] for f in dv.folders() if f["folder"]]
            hits = ([f for f in known if f.lower() == want] or
                    sorted((f for f in known if f.lower().endswith("/" + want)), key=len))
            if hits:
                folder = hits[0]
                fs = dv.list(folder, deep=True)     # "what's in my Taxes folder" includes Taxes/2025
        else:
            fs = dv.list(recent=True, limit=8)
        if not fs:
            return {"answer": f"There are no files in a {folder} folder." if folder else "There are no files yet. Add "
                    "them on the Files page.", "hits": [], "model": None, "via": "files"}
        from .drive import spoken_name
        def label(f):
            sub = f["folder"][len(folder) + 1:] if folder and f["folder"] != folder else ""
            name = spoken_name(f["name"]) if voice else f["name"]
            return f"{name} (in {sub})" if sub else name
        names = [label(f) for f in fs[:8]]
        more = f", and {len(fs) - 8} more" if len(fs) > 8 else ""
        head = f"In {folder}: " if folder else "Your newest files: "
        return {"answer": head + "; ".join(names) + more + ".", "hits": [], "model": None, "via": "files",
                "files": [{"id": f["id"], "name": f["name"]} for f in fs[:8]]}
    send = FILE_SEND_RX.match(t) if can_send else None
    find = None if send else (FILE_FIND_RX.match(t) or FILE_WHERE_RX.match(t))
    m = send or find
    if not m:
        return None
    phrase = m.group(1).strip()
    strong = bool(FILE_STRONG.search(phrase))
    verb = t.split()[0].lower() if t.split() else ""
    if find and verb in ("open", "get", "fetch") and not FILE_STRONG.search(phrase):
        return None                     # "open the garage", "get the lights": house words, not files
    await asyncio.to_thread(dv.scan_if_stale, 60)
    best, rest = await asyncio.to_thread(dv.find, phrase)
    if best is not None and not best["named"] and not strong:
        best, rest = None, []           # only the words inside matched: say so only when a file was asked for
    if best is None:
        if strong:
            what = re.sub(FILE_STRONG, "", phrase).strip(" ,.") or phrase
            return {"answer": f"I don't see a file for {what} in your files.", "hits": [], "model": None,
                    "via": "files"}
        return None
    from .drive import spoken_name
    nm = spoken_name(best["name"]) if voice else best["name"]
    if send:
        _remember_file(app, who, best, False, conv)
        r = await send_file(app, best, who)
        if rest:
            r["answer"] = (f"I sent {nm}. " if r.get("sent") else f"I meant {nm}. ") + (r["answer"].split(". ", 1)[-1] if r.get("sent") else r["answer"])
        return r
    added = _when(best.get("added"))
    if rest:
        others = _say_list([spoken_name(x["name"]) if voice else x["name"] for x in rest[:3]])
        ans = f"The best match is {nm}, {_where_said(best)}. There's also {others}."
    else:
        ans = f"Found it: {nm}, {_where_said(best)}" + (f", added {added}." if added else ".")
    if best.get("snippet") and not best.get("named"):
        ans += f" It says: {re.sub(r'[][]', '', best['snippet']).strip(' …')}."
    if voice and can_send:
        ans += " Want me to send it to your phone?"
    _remember_file(app, who, best, bool(voice and can_send), conv)
    return {"answer": ans, "hits": [], "model": None, "via": "files", "file": {"id": best["id"], "name": best["name"]},
            "continue": bool(voice and can_send)}



def clock_answer(text, now_dt=None):
    """'What time is it?' -> "It's 8:37 PM." and 'what's the date' -> "It's Tuesday, December 1." or None."""
    m = CLOCK_RX.match(text or "")
    if not m:
        return None
    now = now_dt or datetime.now().astimezone()
    if re.search(r"\btime\b", text, re.I):
        return f"It's {now.strftime('%I:%M %p').lstrip('0')}."
    return f"It's {now.strftime('%A, %B')} {now.day}."


async def dispatch(app, b, who, other=None, scope="admin", now_dt=None):
    """Try to handle `b['question']` as a direct Ask action. Returns a reply dict or None if it's a normal question."""
    from .tokens import allows
    if other or b.get("use_brain") is False:
        return None
    said = clock_answer(b.get("question") or "", now_dt)
    if said:
        return {"answer": said, "hits": [], "model": None, "via": "action"}
    if who == "":
        return None
    if allows(scope, "read"):
        try:
            fr = await _handle_files(app, b, b.get("question") or "", who, bool(b.get("voice")), scope)
        except Exception:  # noqa: BLE001 - a broken files folder never stops an answer
            log.exception("files")
            fr = None
        if fr is not None:
            return fr
    text = _strip_polite_q(b.get("question") or "")
    placed = PLACE_REMIND_RX.match(text or "")
    if placed and allows(scope, "write") and getattr(app, "tracking", None) is not None:
        return _place_reminder(app, placed, who)
    if not text or len(text) > 400 or _QUESTION_START.match(text):
        return None
    voice = bool(b.get("voice"))

    # Admin-only actions (existing automations & system controls)
    if allows(scope, "admin"):
        for fn in (
            lambda: _handle_system(app, text, who),
            lambda: _handle_automation_ctrl(app, text),
        ):
            r = await fn()
            if r is not None:
                return r

    # Write-scope actions (notes, shopping/to-dos, pantry/food, calendar, timers, weigh-ins, goals, nudges)
    if not allows(scope, "write"):
        return None
    for fn in (
        lambda: _handle_todo(app, text, who, voice, now_dt=now_dt),
        lambda: _handle_capture(app, text, who, voice),
        lambda: _handle_remember(app, text, who, voice),
        lambda: _handle_pantry(app, text, who, voice, now_dt),
        lambda: _handle_calendar(app, text, now_dt=now_dt),
        lambda: _handle_timer(app, text, who),
        lambda: _handle_weigh_in(app, text, who, voice),
        lambda: _handle_fitness_goal(app, text),
        lambda: _handle_nudge(app, text, who, now_dt),
    ):
        r = await fn()
        if r is not None:
            return r
    return None
