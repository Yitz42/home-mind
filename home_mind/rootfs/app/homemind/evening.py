"""The evening home brief (#51): at 21:00 (option evening_time) on the phone and in Home Assistant's notifications,
what still needs something tonight and what tomorrow asks: doors left open, what happened in the house that a person
would want to know (house.worth_telling, readings that matter), automations that failed, tomorrow's calendar with the
alarm, what is due, food to use up, and a suggested automation the first time. Routine changes,
runs that worked and the comfort brain's own steps are left out. Nothing is sent on a day with nothing to say.
"""
import json
import logging
import re
from datetime import datetime, timedelta

from . import briefs
from .privacy import mask_all
from .store import MACHINE_SOURCES

log = logging.getLogger("homemind.evening")


class Evening:
    def __init__(self, store, ha, at="21:00", notify="", phone=None):
        self.store, self.ha = store, ha
        self.at = tuple(int(x) for x in (at or "21:00").split(":"))
        self.notify, self.phone = notify, phone
        self.enabled = True
        self.done_for = None
        self._info = None            # tomorrow's alarm, when to leave, the forecast (briefs.live), read before each send
        self.worth, self._pressing = True, False

    def _rows(self, where, args=()):
        return [dict(r, meta=json.loads(r["meta"] or "{}")) for r in
                self.store.db.execute(f"SELECT * FROM items WHERE {where} ORDER BY created", args)]

    def build(self, now=None, commit=False):
        from . import structure
        from .speakers import visible
        now = now or self.store.clock()
        said = briefs.Said(self.store, now)
        b = briefs.Brief(said)
        start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        self._house(b, start, now)
        briefs.add_failed(b, self._rows("created >= ? AND created <= ? AND source='automations' AND shelf='home/automations' "
                                        "AND title LIKE 'Ran %'", (start, now)))
        due_said = self._tomorrow(b, now)
        fit = getattr(self, "fitness", None)
        if fit and any(v not in (None, "") for v in fit.goals().values()):
            try:                                   # only once fitness goals are set (0.28)
                for ln in fit.evening_lines():
                    b.add(ln, must=True)
            except Exception:  # noqa: BLE001
                pass
        # a suggested automation is offered once, once more a week later, and then only waits on the House page
        model = self.store.kv_get("house_model") or {}
        done = self.store.kv_get("suggestions_done") or []
        sug = [x for x in model.get("suggestions") or [] if x["id"] not in done and
               said.due(f"suggest:{x['id']}", gaps=(7,))][:2]
        if sug:
            b.add("Suggested automations: " + "; ".join(x["config"]["alias"] for x in sug)
                  + ". Create or dismiss in Home Mind › House.", [(f"suggest:{x['id']}", "") for x in sug])
        marks = ",".join("?" * len(MACHINE_SOURCES))
        learned = [x for x in self._rows(f"created >= ? AND created <= ? AND status='active' AND kind != 'procedure' AND source "
                                         f"NOT IN ({marks},'journal') AND source NOT LIKE 'pack:%'", (start, now, *MACHINE_SOURCES))
                   if structure.wanted(x["source"], x["shelf"])          # not meals, check-ins, summaries
                   and visible(x["meta"], "")]                           # shared phone: household only
        if learned:
            b.add(f"Remembered {len(learned)}: " + "; ".join(mask_all(x["title"])[:50] for x in learned[:3])
                  + (" …" if len(learned) > 3 else ""), aside=True)
        text = "\n".join(b.lines())
        self._pressing = b.pressing
        self.worth = b.worth            # only "Remembered 1: ...": shown in a preview, never sent by itself
        if commit and self.worth:
            said.commit()
            if due_said:
                self.store.kv_set("due_said", dict(self.store.kv_get("due_said") or {}, **due_said))
        return text

    def _house(self, b, start, now):
        """What still stands open, then what happened that a person would want to know (house.worth_telling), once per
        thing. A reading that stays unusual is said when it starts, 3 days on and a week later; a dangerous one daily."""
        from . import house
        open_now, told, odd = {}, {}, {}
        for r in self._rows("source='home' AND created >= ? AND created <= ? AND shelf IN ('home/devices','home/readings')",
                            (start, now)):
            m = r["meta"]
            eid, state = str(m.get("entity_id") or ""), str(m.get("state") or "")
            name, t = (r["title"] or "").split(":")[0], briefs.clock(datetime.fromtimestamp(r["created"]))
            if house.is_access(eid, name):
                open_now[eid] = (name, state, t)
            if m.get("unusual"):
                if m.get("measures"):       # (without: filed before 0.82, when any reading could be "unusual")
                    odd[eid] = m
            elif house.worth_telling(eid, name, state, m.get("why"), m.get("salience") or 0):
                why = ", ".join(x for x in (m.get("why") or []) if x != "habit")
                told[eid] = f"{t} {r['title']}" + (f" ({why})" if why else "")
        still = []
        for eid, (name, state, t) in open_now.items():
            if state not in ("open", "opening", "unlocked"):
                b.said.clear(f"open:{eid}")
            elif eid in told:
                told[eid] += ", still open"
            elif b.said.due(f"open:{eid}", gaps=(1, 3, 7), forever=True):
                still.append((f"{name} (since {t})", (f"open:{eid}", "")))
        if still:
            b.add("Still open: " + ", ".join(x for x, _ in still), [k for _, k in still], must=True, pressing=True)
        am = self.store.kv_get("morning_notices") or {}         # what the morning summary said happened last night
        am = am.get("said") or [] if float(am.get("at") or 0) >= start else []
        lines, marks = [x for x in told.values() if x.endswith("still open") or not any(briefs.said_in(m, x) for m in am)], []
        for eid, m in odd.items():
            sig = "high" if "higher" in m["unusual"] else "low"
            if m.get("danger") or b.said.due(f"odd:{eid}", sig, (3, 7)):
                lines.append(m["unusual"].rstrip("."))
                marks.append((f"odd:{eid}", sig))
        if lines:
            b.add("House: " + "; ".join(lines[:6]) + (f" (+{len(lines) - 6})" if len(lines) > 6 else ""), marks, must=True, pressing=True)

    def _tomorrow(self, b, now):
        """Tomorrow's calendar with the alarm, snow, and what to do about it tonight. Returns the
        due reminders used ({key: stage}), so the morning doesn't say them again."""
        from . import structure
        from .speakers import VIEWER
        day = datetime.fromtimestamp(now).date() + timedelta(days=1)
        info, cal = self._info or {}, getattr(self, "cal", None)
        events, parts = [], []
        if cal is not None:
            try:
                events = cal.events_on(day) or []
            except Exception:  # noqa: BLE001
                events = []
        for e in events:
            meta = e.get("meta") or {}
            title = mask_all(str(meta.get("summary") or e.get("title") or "")).strip()[:50]
            try:
                s = None if meta.get("all_day") or not meta.get("start") else datetime.fromisoformat(meta["start"])
            except ValueError:
                parts.append(title)
                continue
            if s is None:
                parts.append(f"{title} (all day)")
                continue
            parts.append(f"{briefs.clock(s)} {title}")
        if parts:
            at = briefs.alarm(info, day)
            b.add("Tomorrow: " + "; ".join(parts[:5]) + (f" (+{len(parts) - 5})" if len(parts) > 5 else "") + "."
                  + (f" Alarm {at}." if at else ""), must=True)
        briefs.add_weather(b, info.get("weather"), day, only="snow")
        prep, marks, used = [], [], {}
        tok = VIEWER.set("")                # a shared phone: household reminders only
        try:
            was = self.store.kv_get("due_said") or {}
            due = [i for i in structure.due_items(self.store, now) if i["stage"] in ("soon", "1") and was.get(i["key"]) != i["stage"]]
            again = [x for x in structure.due_lines(self.store, now) if x.endswith(" (tomorrow)")]
            chores = {i["text"] for i in structure.due_items(self.store, now)}
            used = {i["key"]: i["stage"] for i in due}
            prep += [mask_all(re.sub(r"\s*\(?tomorrow\b.*$", "", i["text"]))[:60] for i in due]
            prep += [mask_all(x[:-len(" (tomorrow)")])[:60] for x in again if x not in chores]
        except Exception:  # noqa: BLE001
            log.exception("due tomorrow")
        finally:
            VIEWER.reset(tok)
        if prep:
            b.add("Due tomorrow: " + "; ".join(prep), must=True, pressing=True)
        try:
            use, _, _ = briefs.food(getattr(self, "pantry", None), b.said, now, ahead=1)
            if use:
                b.add("Use up: " + briefs.names([f"{mask_all(str(i['name']))} ({'tonight' if d == 0 else 'tomorrow'})"
                                                 for i, d, _, _ in use]), [(k, st) for _, _, k, st in use[:4]])
        except Exception:  # noqa: BLE001
            pass
        return used

    async def _framed(self, text):
        """The persona's opening and closing lines around the brief (the facts in between stay as they are,
        verified so no numbers or appointment times are dropped or invented)."""
        pe = getattr(self, "persona", None)
        if pe is None:
            return text
        try:
            from .morning import verify_brief_grounding
            tired = bool(await self.tired()) if getattr(self, "tired", None) else False
            ppl = self.people() if getattr(self, "people", None) else []
            who = (ppl[0].get("name") or "").title() or None if len(ppl) == 1 else None   # one person: by name
            framed = pe.frame(text, "evening", who, tired=tired)
            return framed if verify_brief_grounding(text, framed) else text
        except Exception:  # noqa: BLE001 - a brief is never lost to styling
            return text

    async def send(self, text=None):
        before = {k: self.store.kv_get(k) for k in (briefs.Said.KV, "due_said")}
        seen = dict(self.store.kv_get("evening_brief") or {}, at=self.store.clock())     # the morning leaves some to this
        self.store.kv_set("evening_brief", seen)
        if text is None:
            self._info = await briefs.live(self.ha)
            text = self.build(commit=True)
            text = text if self.worth else ""
        if not text:
            return {"sent_to": None, "text": "", "skipped": "nothing to say today"}
        text = await self._framed(text)
        title = "Home Mind this evening"
        await self.ha.notify(title, text, "home_mind_evening")
        target = self.notify or (await self.phone() if self.phone else None)
        pushed = None
        if target:
            try:
                pushed = await briefs.push(self.ha, target, {"title": title, "message": text}, self._pressing)
            except Exception as e:  # noqa: BLE001
                log.warning("evening notify %s: %s", target, e)
                pushed = "error"
        if pushed in briefs.NOT_SEEN:         # a rough day, travel, the daily limit: it hasn't been said yet
            for k, v in before.items():
                self.store.kv_set(k, v or {})
        else:
            self.store.kv_set("evening_brief", dict(seen, told=seen["at"]))
            self._drop_held(text)
        self.store.remember(text=text, title=f"Evening brief {datetime.now():%a %b %d %Y}", kind="note",
                            shelf="summaries/evening", tags=["summary"], source="evening")
        return {"sent_to": target or "Home Assistant notifications", "text": text, "phone": pushed}

    def _drop_held(self, text):
        """House notices waiting for the morning that this brief has just said."""
        b = getattr(self.ha, "batcher", None)
        if b is None:
            return
        held = self.store.kv_get(b.KV) or []
        left = [i for i in held if not briefs.said_in(i.get("message"), text)]
        if len(left) < len(held):
            self.store.kv_set(b.KV, left)

    async def tick(self):
        now = datetime.now()
        if (now.hour, now.minute) >= self.at and self.done_for != now.date():
            self.done_for = now.date()
            if not self.enabled:
                return
            try:
                r = await self.send()
                log.info("evening brief: %s", r.get("skipped") or f"sent to {r['sent_to']}")
            except Exception:  # noqa: BLE001
                log.exception("evening brief")
