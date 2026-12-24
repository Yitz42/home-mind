"""What the morning summary and the evening brief share: which lines are worth a phone message, and which were already
said.

  Said    the memory of what was put on the phone. Everything that would otherwise repeat day after day (food past its
          date, a suggestion waiting, an overdue task) asks due() first: it is said when it is new or has changed, then
          again after the gaps given (backing off), then never - or, for what must not be dropped, at the last gap for
          as long as it lasts.
  Brief   the lines of one message, most important first. A line is either a reason to send the message or a "by the
          way" (aside); asides alone send nothing. At most MAX_LINES are used, what must be said always is, and only
          what was used counts as said: the rest comes another day.
  live()  the forecast, and when to get up and leave (sensor.home_mind_wake_alarm), read just before sending.
"""
import logging
import re
from datetime import date, datetime

log = logging.getLogger("homemind.briefs")

MAX_LINES = 7
DAY = 86400
NOT_SEEN = ("quiet", "travel", "capped", "error")      # ha.push(): the phone didn't get it, so it isn't said yet


class Said:
    KV = "brief_said"
    KEEP_DAYS = 400

    def __init__(self, store, now=None):
        self.store = store
        self.now = store.clock() if now is None else now
        self.was = store.kv_get(self.KV) or {}
        self.new, self.over = {}, set()

    def due(self, key, sig="", gaps=(), forever=False):
        """Is this worth saying (again)? sig: what it says now; a different sig is news. gaps: days to wait before
        each repeat; after the last one it is dropped, or repeated at that gap when forever."""
        r = self.was.get(key)
        if not r or r.get("sig") != str(sig):
            return True
        n = int(r.get("n") or 1)
        if n > len(gaps) and not (forever and gaps):
            return False
        return self.now - float(r.get("at") or 0) >= (gaps[min(n, len(gaps)) - 1] - 0.5) * DAY

    def mark(self, key, sig=""):
        r = self.was.get(key)
        n = int(r.get("n") or 1) + 1 if r and r.get("sig") == str(sig) else 1
        self.new[key] = {"sig": str(sig), "n": n, "at": self.now}

    def clear(self, key):
        """It's over (the door was closed, the cold ended): the next time is news."""
        if key in self.was:
            self.over.add(key)

    def commit(self):
        if not self.new and not self.over:
            return
        keep = {k: v for k, v in self.was.items() if k not in self.over and
                self.now - float(v.get("at") or 0) < self.KEEP_DAYS * DAY}
        self.store.kv_set(self.KV, {**keep, **self.new})


class Brief:
    def __init__(self, said):
        self.said, self.items, self.pressing = said, [], False

    def add(self, text, marks=(), must=False, aside=False, pressing=False):
        """marks: [(key, sig)] that count as said once this line is used. pressing: a door left open, something due:
        it may not be lost to the day's limit on notifications."""
        if text:
            self.pressing = self.pressing or pressing
            self.items.append((text, list(marks), must, aside))

    def text(self):
        return "\n".join(t for t, *_ in self.items)

    @property
    def worth(self):
        """Is there a reason to send it?"""
        return any(not aside for _, _, _, aside in self.items)

    def lines(self, limit=MAX_LINES):
        must = sum(1 for x in self.items if x[2])
        room = max(0, limit - must)
        out = []
        for text, marks, need, _ in self.items:
            if not need:
                if room <= 0:
                    continue
                room -= 1
            out.append(text)
            for k, sig in marks:
                self.said.mark(k, sig)
        return out


async def push(ha, target, data, pressing):
    """To the phone. The brief is a routine notice (skipped past the day's limit, none on a rough day) unless
    something in it is pressing. A rough day stays quiet either way: the brief then counts as not said yet."""
    day = getattr(ha, "day", None)
    if pressing and not (day is not None and day.get() == "rough"):
        return await ha.push(target, data, tier="important")
    return await ha.push(target, data)


def said_in(notice, text):
    """Does this text already have what a held notice says? A reading's notice holds the first unusual value and the
    brief the last, so up to the number they are the same."""
    said = re.split(r"(?<= is )-?\d", str(notice or ""), maxsplit=1)[0].strip().rstrip(".")
    return bool(said) and said in text          # an empty notice is in every text


def names(items, n=4):
    return ", ".join(items[:n]) + (f" (+{len(items) - n})" if len(items) > n else "")


def clock(t):
    return f"{t:%I:%M %p}".lstrip("0")


# ---- lines both briefs have -----------------------------------------------------------------------------------------
def failed_runs(rows):
    """Names of the automations that failed, from their "Ran ..." notes (meta result "error: ..."; older notes only
    say it in their text)."""
    out = []
    for r in rows:
        m = r.get("meta") or {}
        res = str(m.get("result") or "") if isinstance(m, dict) else ""
        if re.search(r"\b(?:error|fail(?:ed)?)\b", res or str(r.get("body") or ""), re.I):
            name = r["title"][4:].split(" (")[0]
            if name not in out:
                out.append(name)
    return out


def add_failed(b, rows):
    """A run that worked needs nobody; one that failed does, until it works again (that day, 3 days on, then weekly)."""
    due = [n for n in failed_runs(rows) if b.said.due(f"failed:{n}", gaps=(3, 7), forever=True)]
    if due:
        b.add(f"Automation failed: {names(due)}. See Home Mind › Automations.", [(f"failed:{n}", "") for n in due], must=True)


OLD_FOOD = 30           # days past its date: probably long gone, or fine and forgotten; asked about once


def food_days(item, now):
    """Whole days until an item's date (0 = today, negative = past), by the calendar, not by hours."""
    if item.get("use_by"):
        return (date.fromtimestamp(item["use_by"]) - date.fromtimestamp(now)).days
    return int(item["days_left"] // 1)


def _food_key(i):
    return f"food:{str(i['name']).lower()}:{int(i.get('use_by') or 0) // DAY}"


def food(pantry, said, now, ahead=2):
    """(use, past, old): [(item, days, key, stage)] worth mentioning now. Using it up is said when it comes within
    `ahead` days and on its last day; past its date twice; long past its date once, ever."""
    use, past, old = [], [], []
    for i in (pantry.soon(max(ahead, 2)) if pantry is not None else []):
        d, k = food_days(i, now), _food_key(i)
        if d > ahead:
            continue
        stage, gaps, to = (("last", (), use) if d == 0 else ("soon", (), use) if d > 0 else
                           ("past", (4,), past) if d >= -OLD_FOOD else ("old", (), old))
        if said.due(k, stage, gaps):
            to.append((i, d, k, stage))
    return use, past, old


# ---- the weather, when it changes what to wear or bring ------------------------------------------------------------
SNOW = {"snowy", "snowy-rainy", "hail"}
RAIN = {"rainy", "pouring", "lightning-rainy"}
FROST, HEAT = {"F": (28, 15), "C": (-2, -9)}, {"F": 95, "C": 35}     # (day's high at most, or an hour as cold as)


def _at(t):
    try:
        d = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone().replace(tzinfo=None) if d.tzinfo else d


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def add_weather(b, wx, day, only=None):
    """Rain, snow, bitter cold or great heat on `day`, in a few words; nothing on any other day. Cold and heat that
    last are said when they start, then now and then. only: the kinds wanted (the evening only warns of snow)."""
    if not wx:
        return
    unit = "C" if "C" in str(wx.get("unit") or "").upper() else "F"
    hours = [(t, h) for h in wx.get("hourly") or [] for t in [_at(h.get("t"))] if t and t.date() == day]
    whole = next((d for d in wx.get("daily") or [] if (_at(d.get("t")) or datetime.min).date() == day), {})

    def first(kinds, chance=None):
        for n, (t, h) in enumerate(hours):
            if h.get("state") in kinds or (chance and (_num(h.get("rain")) or 0) >= chance):
                return "" if n == 0 else f" from about {clock(t)}"
        return "" if not hours and whole.get("state") in kinds else None

    snow = first(SNOW)
    if snow is not None:
        b.add(f"Snow{snow}: boots, and leave extra time.", must=True)
    elif not only:
        rain = first(RAIN, 60)
        if rain is not None:
            b.add(f"Rain{rain}: take an umbrella.", must=True)
    if only:
        return
    temps = [x for x in (_num(h.get("temp")) for _, h in hours) if x is not None]
    hi = _num(whole.get("hi"))
    hi = hi if hi is not None else max(temps, default=None)
    cold = (hi is not None and hi <= FROST[unit][0]) or (temps and min(temps) <= FROST[unit][1])
    hot = hi is not None and hi >= HEAT[unit]
    for key, on, text in (("cold", cold, "Very cold today"), ("hot", hot, "Very hot today")):
        if not on:
            b.said.clear(f"weather:{key}")
        elif b.said.due(f"weather:{key}", gaps=(3, 7), forever=True):
            low = f", low {min(temps):.0f}°" if key == "cold" and temps and min(temps) < (hi or 0) else ""
            b.add(text + (f": high {hi:.0f}°{low}" if hi is not None else "") + ".", [(f"weather:{key}", "")])


def leave_by(info, day, start):
    """"8:35 AM" when the event starting then is the one the wake alarm was worked out from and needs travel."""
    x = ((info or {}).get("leave") or {}).get(day.isoformat()) or {}
    return x.get("at") if x.get("start") == clock(start) else None


def alarm(info, day):
    a = ((info or {}).get("alarms") or {}).get(day.isoformat())
    return a if a and re.match(r"\d", str(a)) else None


async def live(ha):
    """{"weather": {"unit", "hourly", "daily"}, "alarms": {day: "7:05 AM"}, "leave": {day: {"at", "start"}}}; whatever
    can't be read is left out."""
    out = {}
    try:
        from .wakealarm import SENSOR
        a = ((await ha.state(SENSOR)) or {}).get("attributes") or {}
        out["alarms"] = {k: v for k, v in a.items() if re.fullmatch(r"\d{4}-\d\d-\d\d", k)}
        out["leave"] = a.get("leave") if isinstance(a.get("leave"), dict) else {}
    except Exception as e:  # noqa: BLE001 - a brief is never lost to an extra
        log.debug("wake alarm: %s", e)
    try:
        from .home_ctrl import WEATHER, forecasts
        s = await ha.state(WEATHER)
        if s:
            out["weather"] = dict(await forecasts(ha), unit=(s.get("attributes") or {}).get("temperature_unit") or "")
    except Exception as e:  # noqa: BLE001
        log.debug("forecast: %s", e)
    return out


