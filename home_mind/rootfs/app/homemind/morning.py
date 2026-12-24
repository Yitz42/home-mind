"""The morning summary: once a day (option morning_time, default 07:30) what today needs from you: what's on and when
to leave, rain, snow or bitter cold, what is due, what went wrong, food to use, and guesses to check. Sent to your
phone (the first mobile_app notify service, or option morning_notify) and as a Home Assistant notification, and kept
on summaries/morning. With nothing to say nothing is sent; what you already know, or were told before, isn't repeated
(briefs.py). Anything filed wrongly can be forgotten from Memory > Recently added.

It also asks about one old fact a day ("Still true? ..."), with Still true / It changed buttons on the phone, so
facts nobody has confirmed in a long time get checked (secret values are never shown, only what they are for)."""
import json
import logging
import re
import time
from datetime import datetime

from . import briefs, nutrition
from .store import MACHINE_SOURCES

log = logging.getLogger("homemind.morning")


class Morning:
    def __init__(self, store, ha, calendars, at="07:30", notify=""):
        self.store, self.ha, self.cal = store, ha, calendars
        self.at = tuple(int(x) for x in (at or "07:30").split(":"))
        self.notify = notify
        self.done_for = None
        self.enabled = True          # the Morning summary switch; off skips the daily send (not a button press)
        self.checkin_on = True       # option checkin_old_facts
        self.checkin_days = 180      # option checkin_after_days: a fact this old and not confirmed since gets asked
        self._checkin = None
        self._info = None            # the forecast, the alarm and when to leave (briefs.live), read before each send
        self.worth, self._brief = True, None

    # ---- old facts: still true? ----------------------------------------------------------------------------------
    SKIP_SOURCES = (*MACHINE_SOURCES, "journal", "test", "pantry", "nutrition")

    def pick_checkin(self):
        """The old fact most worth checking: a current fact you told it (not one it filed from the house), older than
        checkin_days, not confirmed or asked about within that time, most used first."""
        if not self.checkin_on:
            return None
        cut = time.time() - self.checkin_days * 86400
        rows = self.store.db.execute(
            f"SELECT * FROM items WHERE kind='fact' AND status='active' AND created < ? AND source NOT IN "
            f"({','.join('?' * len(self.SKIP_SOURCES))}) AND source NOT LIKE 'pack:%' "
            "ORDER BY use_count DESC, created LIMIT 40", (cut, *self.SKIP_SOURCES)).fetchall()
        from .speakers import visible
        for r in rows:
            d = self.store._row(r)
            m = d["meta"] or {}
            if not visible(m, ""):
                continue        # the summary goes to a shared phone and notifications: no one's personal notes
            if max(m.get("confirmed") or 0, m.get("checked") or 0) >= cut:
                continue
            # an unkeyed fact may have a newer version that the search groups with it: skip those
            if any(h.get("newer") == d["id"] for h in self.store.recall(d["title"], limit=5, touch=False)):
                continue
            return d
        return None

    def _checkin_line(self, d):
        from . import privacy
        when = datetime.fromtimestamp(d["created"]).strftime("%b %Y")
        if privacy.is_sensitive(d["title"] + " " + d["body"], d["meta"]):
            what = re.sub(r"\s+(?:is|are|was|=|:)(?:\s.*)?$", "", d["title"], flags=re.I)
            what = re.sub(r"^(?:the|my|our)\s+", "", what, flags=re.I).strip()
            what = privacy.mask(what, "", lambda x: [], lambda x: set()) or "saved code"
            return f"Still true? The {what} you saved in {when}: has it changed?"
        return f"Still true? {_short(d)} (noted {when})"

    def _mark_checked(self, item_id):
        d = self.store.get(item_id)
        if not d:
            return
        meta = dict(d["meta"] or {}, checked=time.time())
        self.store.db.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(meta), item_id))
        self.store.db.commit()

    async def on_action(self, action):
        """A tapped Still true / It changed button from the morning summary."""
        m = re.fullmatch(r"HM_(STILL|CHANGED)_(\d+)", action or "")
        if not m:
            return None
        i = int(m.group(2))
        d = self.store.get(i)
        if not d:
            return None
        said = briefs.Said(self.store)
        said.clear("still-true")         # answered: the next old fact may be asked tomorrow
        said.commit()
        meta = dict(d["meta"] or {}, checked=time.time())
        if m.group(1) == "STILL":
            meta["confirmed"] = time.time()
            self.store.feedback(i, True, "confirmed still true")
        else:
            meta["doubted"] = time.time()
            self.store.feedback(i, False, "said it changed")
            await self.ha.notify("Home Mind: what changed?", f"You said this changed: {_short(d)}. Tell Jeeves or "
                                 "Home Mind the new value and it will replace the old one.", "hm_changed")
        self.store.db.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(meta), i))
        self.store.db.commit()
        return {"id": i, "answer": m.group(1).lower()}

    def _rows(self, where, args=()):
        return [self.store._row(r) for r in self.store.db.execute(
            f"SELECT * FROM items WHERE {where} ORDER BY created", args).fetchall()]

    def _due(self, structure, now, commit=False):
        """The Due line: each reminder only when its stage changes (due tomorrow, today, a week late; 30, 7 and 1 days
        before an end date), so an overdue chore isn't repeated every morning. Repeating things today or tomorrow are
        always listed."""
        said = self.store.kv_get("due_said") or {}
        keep, new = {}, []
        for it in structure.due_items(self.store, now):
            keep[it["key"]] = it["stage"]
            if said.get(it["key"]) != it["stage"]:
                new.append(it["text"])
        if commit:          # only what is sent counts as said; a preview changes nothing
            self.store.kv_set("due_said", keep)
        chores = {c["verb"] + " the " + c["thing"] for c in structure.chore_states(self.store, now)}
        rep = [x for x in structure.due_lines(self.store, now) if not any(x.startswith(c + " (") for c in chores)]
        if now - float((self.store.kv_get("evening_brief") or {}).get("at") or 0) < 36 * 3600:
            rep = [x for x in rep if not x.endswith("(tomorrow)")]      # the evening brief says those the night before
        return new + rep

    def build(self, hours=24, commit=False):
        """The summary is read on a shared phone, in Home Assistant's notifications and kept as a household note, so
        it is built as an unknown viewer would see memory: household notes only (#48)."""
        from .speakers import VIEWER
        tok = VIEWER.set("")
        try:
            return self._build(hours, commit)
        finally:
            VIEWER.reset(tok)

    def _build(self, hours=24, commit=False):
        from .speakers import visible
        now = self.store.clock()
        said = self._said = briefs.Said(self.store, now)
        b = self._brief = briefs.Brief(said)
        since = time.time() - hours * 3600
        info = self._info or {}

        # today: what's on, when to leave for it, and the weather when it changes what to wear or bring
        day = datetime.now().date()
        today = self.cal.events_on(day) if self.cal else []
        if today:
            def brief(e):
                t = e["meta"].get("summary") or e["title"]
                if e["meta"].get("all_day"):
                    return f"{t} (all day)"
                s = datetime.fromisoformat(e["meta"]["start"])
                go = briefs.leave_by(info, day, s)
                return f"{briefs.clock(s)} {t}" + (f" (leave by {go})" if go else "")
            b.add("Today: " + "; ".join(brief(e) for e in today[:5]) + (f" (+{len(today) - 5})" if len(today) > 5 else ""),
                  must=True)
        briefs.add_weather(b, info.get("weather"), day)

        # what is due
        from . import structure, tidy
        try:
            due = self._due(structure, now, commit)
        except Exception:  # noqa: BLE001
            log.exception("due reminders")
            due = []
        if due:
            b.add("Due: " + "; ".join(due[:6]) + (f" (+{len(due) - 6})" if len(due) > 6 else ""), must=True, pressing=True)
        tt = getattr(self, "ticktick", None)
        if tt:
            try:
                for ln in tt.brief_lines():
                    # due today is said today; what stays overdue, or a connection running out, comes back less often
                    k = "" if ln.startswith("Tasks due today") else "tasks:" + ln.split()[0]
                    sig = re.sub(r"\d+", "", ln)
                    if not k or said.due(k, sig, (3, 7), forever=True):
                        b.add(ln, [(k, sig)] if k else (), must=True)
            except Exception:  # noqa: BLE001
                pass
        briefs.add_failed(b, self._rows("created >= ? AND source='automations' AND shelf='home/automations' AND "
                                        "title LIKE 'Ran %'", (since,)))
        held = [r for r in self.store.review_queue() if r["status"] == "review"]
        sig = max((r["id"] for r in held), default=0)
        if held and said.due("held", sig, (3, 7), forever=True):
            b.add(f"Held for review {len(held)}: notes from conversations that read like instructions to the "
                  "assistant. Approve or drop them in Memory.", [("held", sig)], must=True)

        # food
        pantry = getattr(self, "pantry", None)
        use, past, old = briefs.food(pantry, said, now)
        if use:
            b.add("Use soon: " + briefs.names([f"{i['name']} ({'today' if d == 0 else 'tomorrow' if d == 1 else f'{d} days'})"
                                               for i, d, _, _ in use], 6), [(k, st) for _, _, k, st in use[:6]])
        if past:
            b.add("Past their date, still have them? " + briefs.names([i["name"] for i, *_ in past])
                  + " (tell Jeeves \"I used…\" or \"I tossed…\")", [(k, st) for _, _, k, st in past[:4]])
        if old:
            b.add("Long past their date and still on your list: " + briefs.names([i["name"] for i, *_ in old])
                  + ". Say \"I tossed the…\" to take one off; I won't ask again.", [(k, st) for _, _, k, st in old[:4]])

        # projects, and what today has to do with them
        active_projects = self._projects()
        heads_up = _cross_life_connections(today, pantry, due, active_projects)
        if heads_up:
            b.add("Heads-up: " + "; ".join(heads_up[:2]))
        news = [p for p in active_projects if said.due(f"project:{p['name']}", p["detail"], (7, 14))][:2]
        if news:
            b.add("Projects: " + "; ".join(f"{p['name']} ({p['kind']}: {p['detail']})" for p in news),
                  [(f"project:{p['name']}", p["detail"]) for p in news])
        dig = _digest_highlight(self.store, b.text())
        if dig and said.due(f"digest:{dig}"):
            b.add("Heads-up: " + dig, [(f"digest:{dig}", "")])

        # memory that only you can settle: each once, then a reminder a week later
        pairs = []

        def ask(a, c):
            ok = said.due(f"disagree:{a}-{c}", gaps=(7, 30))
            if ok:
                pairs.append((f"disagree:{a}-{c}", ""))
            return ok
        b.add(tidy.conflict_line(self.store, _short, ask), pairs)     # secret values hidden, as in the rest
        mg = getattr(self, "memgraph", None)
        if mg is not None and hasattr(mg, "contested_links"):
            try:
                from . import privacy
                contested = []
                for c in mg.contested_links(viewer="", limit=2):
                    desc = privacy.mask_all(f"{c.get('source_name')} {c['relation'].lower().replace('_', ' ')} "
                                            f"{c.get('target_name')}")
                    if said.due(f"contested:{desc}", gaps=(7, 30)):
                        contested.append(desc)
                if contested:
                    more = f" (+{len(contested) - 1} more)" if len(contested) > 1 else ""
                    b.add(f"Graph check: \"{contested[0]}\"{more} is contested — confirm or reject in Memory Graph.",
                          [(f"contested:{d}", "") for d in contested])
            except Exception:  # noqa: BLE001
                pass
        self._body_lines(b)

        # what was filed: guesses to check are news; what you said yourself is only an aside, and the evening brief
        # already had it
        from .structure import wanted
        marks = ",".join("?" * len(MACHINE_SOURCES))
        told = [d for d in self._rows(f"created >= ? AND source NOT IN ({marks},'journal') AND source NOT LIKE 'pack:%' "
                                      "AND kind != 'procedure' AND status='active'", (since, *MACHINE_SOURCES))
                if visible(d["meta"]) and wanted(d["source"], d["shelf"])
                and not d["shelf"].startswith(("body", "journal", "health"))]
        overnight = [d for d in told if d["source"] == "overnight"]
        if overnight:
            b.add(f"Learned overnight {len(overnight)} (check these): " + "; ".join(_short(d) for d in overnight[:5]))
        seen_until = float((self.store.kv_get("evening_brief") or {}).get("told") or 0) if hours <= 24 else 0
        facts = [d for d in told if d["source"] != "overnight" and d["created"] > seen_until]
        if facts:
            b.add(f"Remembered {len(facts)}: " + "; ".join(_short(d) for d in facts[:3])
                  + (" …" if len(facts) > 3 else ""), aside=True)

        self._checkin = self.pick_checkin()
        ignored = said.was.get("still-true") or {}
        if self._checkin and int(ignored.get("n") or 0) >= 3 and not said.due("still-true", "", (0, 0, 7), forever=True):
            self._checkin = None        # three of these in a row went unanswered: one a week, until one is answered
        lines = b.lines()
        if self._checkin:
            lines.append(self._checkin_line(self._checkin))
        self.worth = b.worth            # only asides ("Remembered 1: ..."): shown in a preview, never sent by themselves
        if commit:
            if self._checkin and self.worth:
                said.mark("still-true")
            said.commit()
        return "\n".join(lines)

    def _projects(self):
        """Active household projects with their next step."""
        projs, out = getattr(self, "projects", None), []
        if projs is None or not hasattr(projs, "all"):
            return out
        try:
            from . import privacy
            for p in projs.all():
                if str(p.get("status") or "active").lower() in ("done", "completed", "archived", "closed"):
                    continue
                pname = privacy.mask_all(str(p.get("name") or "")).strip()
                if not pname or privacy.is_sensitive(pname):
                    continue
                for key in ("next", "open", "todo", "waiting", "steps"):
                    vals = p.get(key)
                    if isinstance(vals, list) and vals:
                        first = vals[0].get("text") if isinstance(vals[0], dict) else str(vals[0])
                        first = privacy.mask_all(str(first or "")).strip()
                        if first and not privacy.is_sensitive(first):
                            out.append({"name": pname[:45], "kind": key, "detail": first[:55]})
                            break
        except Exception:  # noqa: BLE001
            pass
        return out

    def _body_lines(self, b):
        """The weight trend after a new weigh-in, and the protein goal when it changes."""
        from .speakers import visible
        last_w = self.store.db.execute("SELECT meta FROM items WHERE shelf='body/weight' AND status='active' "
                                       "ORDER BY created DESC LIMIT 1").fetchone()
        body_ok = bool(last_w) and visible(json.loads(last_w["meta"] or "{}"))   # weight is the body owner's (#P6)
        if not body_ok:
            return
        target = nutrition.protein_target(json.loads(last_w["meta"] or "{}").get("weight"))
        fit = getattr(self, "fitness", None)
        if fit:
            try:
                target = fit.protein_goal() or target       # a set protein goal wins over the weight-based one
                if fit.goals().get("weight_target"):
                    for ln in fit.status_lines():
                        sig = ln.split(" lb")[0]
                        if ln.startswith("Weight:") and b.said.due("weight", sig):
                            b.add(ln, [("weight", sig)])
            except Exception:  # noqa: BLE001
                pass
        if target and b.said.due("protein", round(float(target) / 5)):
            b.add(f"Protein: aim for about {target} g a day (1.6 g per kg, the level where muscle gains top out)",
                  [("protein", round(float(target) / 5))])

    async def _framed(self, text):
        """The persona's opening and closing lines around the brief (the facts in between stay as they are,
        verified so no numbers or appointment times are dropped or invented)."""
        pe = getattr(self, "persona", None)
        if pe is None:
            return text
        try:
            tired = bool(await self.tired()) if getattr(self, "tired", None) else False
            ppl = self.people() if getattr(self, "people", None) else []
            who = (ppl[0].get("name") or "").title() or None if len(ppl) == 1 else None   # one person: by name
            framed = pe.frame(text, "morning", who, tired=tired)
            return framed if verify_brief_grounding(text, framed) else text
        except Exception:  # noqa: BLE001 - a brief is never lost to styling
            return text

    async def send(self, text=None):
        before = {k: self.store.kv_get(k) for k in (briefs.Said.KV, "due_said")}
        batch, day = getattr(self, "batch", None), getattr(self, "day", None)
        # a check-in nobody answers doesn't bring a message by itself; with other news it still comes along
        ask = day is not None and day.get() == "unknown"
        listens = ask and _answers_checkins(day)
        why = True
        if text is None:
            self._info = await briefs.live(self.ha)
            text = self.build(commit=True)
            why = self.worth and bool(text)
        # routine notices held since yesterday: as many as today's budget allows (none on a rough day)
        held = batch.take(day.budget() if day is not None else 4) if batch is not None else []
        if not why and not held and not listens:
            self._checkin = None
            for k, v in before.items():
                self.store.kv_set(k, v or {})
            return {"sent_to": None, "text": "", "skipped": "nothing to say this morning", "phone": None, "checkin": None}
        if not why:
            text, self._checkin = "", None
        text = await self._framed(text)
        title = "Home Mind this morning"
        if text:
            await self.ha.notify(title, text + "\n\nReview or forget anything in Home Mind › Memory › Recently added.",
                                 "home_mind_morning")
        target = self.notify or await self._phone()
        pushed = None
        if held:
            text = (text + "\n\nWhile you were away: " + "; ".join(
                f"{h['title']}: {h['message']}" if h["title"] and not h["title"].startswith("Home Mind") else h["message"]
                for h in held)).strip()
        if target:
            data = {"title": title, "message": text}
            if ask:
                # the check-in: one tap (phones show three buttons at most, so it comes first)
                # someone who never answers keeps the buttons, without being asked again
                data["message"] = (text + ("\n\nGood, low or rough today?" if listens else "")).strip()
                data["data"] = {"tag": "hm_morning", "actions": [
                    {"action": "HM_DAY_GOOD", "title": "Good"}, {"action": "HM_DAY_LOW", "title": "Low"},
                    {"action": "HM_DAY_ROUGH", "title": "Rough"}]}
                day.asked()
            elif self._checkin:
                data["data"] = {"tag": "hm_morning", "actions": [
                    {"action": f"HM_STILL_{self._checkin['id']}", "title": "Still true"},
                    {"action": f"HM_CHANGED_{self._checkin['id']}", "title": "It changed"}]}
            try:
                pushed = await briefs.push(self.ha, target, data, why and self._brief is not None and self._brief.pressing)
            except Exception as e:  # noqa: BLE001
                log.warning("morning notify %s: %s", target, e)
                pushed = "error"
        if pushed in briefs.NOT_SEEN:         # a rough day, travel, the daily limit: it hasn't been said yet
            for k, v in before.items():
                self.store.kv_set(k, v or {})
            if held:
                batch.put_back(held)
        elif held:                            # the evening brief leaves these out
            self.store.kv_set("morning_notices", {"at": self.store.clock(), "said": [h["message"] for h in held]})
        if text:
            self.store.remember(text=text, title=f"Morning summary {datetime.now():%a %b %d %Y}", kind="note",
                                shelf="summaries/morning", tags=["summary"], source="morning")
        if self._checkin:
            self._mark_checked(self._checkin["id"])
        return {"sent_to": target or "Home Assistant notifications", "text": text, "phone": pushed,
                "checkin": self._checkin and self._checkin["id"]}

    async def _phone(self):
        svcs = await self.ha.get_json("services") or []
        for d in svcs:
            if d.get("domain") == "notify":
                for name in d.get("services", {}):
                    if name.startswith("mobile_app_"):
                        return f"notify.{name}"
        return None

    async def tick(self):
        now = datetime.now()
        if (now.hour, now.minute) >= self.at and self.done_for != now.date():
            self.done_for = now.date()
            if not self.enabled:
                return
            try:
                r = await self.send()
                log.info("morning summary: %s", r.get("skipped") or f"sent to {r['sent_to']}")
            except Exception:  # noqa: BLE001
                log.exception("morning summary")


def _short(d):
    """A note's title for the summary, with any secret value hidden (the summary shows on a phone's lock screen)."""
    from . import privacy
    t = d["title"]
    if privacy.is_sensitive(t + " " + (d.get("body") or ""), d.get("meta")):
        # everything after the secret word goes ("Guest wifi password sunflower88" -> "Guest wifi password [hidden]")
        cut = re.sub(rf"(\b{privacy.SECRET_WORDS}\b).*$", r"\1 [hidden]", t, flags=re.I)
        t = cut if cut != t else privacy.mask(t, "", lambda x: [], lambda x: set())
    return t if len(t) <= 60 else t[:57] + "…"


_BRIEF_STOP = {
    "today", "tomorrow", "meeting", "call", "with", "about", "home", "house", "check", "update",
    "weekly", "daily", "morning", "evening", "work", "time", "from", "into", "this", "that", "your",
}


def _distinct_words(text):
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _BRIEF_STOP}


def _answers_checkins(day, run=3):
    """Has the morning check-in been answered at least once in the last `run` days it was asked?"""
    asked = [v for k, v in sorted(day._all().items()) if any(x.startswith("?") for x in v)][-run:]
    return len(asked) < run or any(not k.startswith("?") for v in asked for k in v)


def _digest_highlight(store, text):
    """The overnight digest's finding for the household, unless the summary already says it in other words."""
    from . import privacy
    try:
        dig = store.kv_get("overnight_digest")
        if not isinstance(dig, dict) or "upkeep" not in dig or (time.time() - float(dig.get("at") or 0)) > 24 * 3600:
            return None             # (a digest from before 0.82 mixed its own bookkeeping in)
        have = _distinct_words(text)
        for item in dig.get("highlights") or []:
            clean = privacy.mask_all(str(item or "")).strip()[:110]
            tail = _distinct_words(re.split(r":| with ", clean, maxsplit=1)[-1])
            if clean and not (tail & have):
                return clean
    except Exception:  # noqa: BLE001
        pass
    return None


def _cross_life_connections(today_events, pantry, due, active_projects):
    """Pure-code cross-life connections linking calendar load, expiring pantry, due upkeep and active projects —
    zero LLM hallucination and strictly masked for shared phones."""
    from . import privacy
    notes = []
    timed = [e for e in (today_events or []) if not (e.get("meta") or {}).get("all_day")]

    # 1. Busy calendar day + food expiring today/tomorrow
    if len(timed) >= 3 and pantry is not None:
        try:
            exp_now = [i for i in (pantry.soon(1) or []) if 0 <= i.get("days_left", 99) <= 1]
            if exp_now:
                names = ", ".join(privacy.mask_all(str(i["name"])) for i in exp_now[:2])
                notes.append(f"busy day ({len(timed)} events) and {names} expiring soon — plan a quick meal")
        except Exception:  # noqa: BLE001
            pass

    # 2. Today's calendar event overlaps an active project or due item
    for e in (today_events or [])[:8]:
        etitle = privacy.mask_all(str((e.get("meta") or {}).get("summary") or e.get("title") or "")).strip()
        ew = _distinct_words(etitle)
        if not ew:
            continue
        matched = False
        for p in (active_projects or []):
            if ew & _distinct_words(p.get("name") or ""):
                notes.append(f"today's \"{etitle[:36]}\" ties into project {p['name']}")
                matched = True
                break
        if matched:
            break
        for d in (due or []):
            if ew & _distinct_words(d):
                notes.append(f"today's \"{etitle[:36]}\" overlaps due item \"{privacy.mask_all(d)[:40]}\"")
                matched = True
                break
        if matched:
            break
    return notes


_CLOCK_RX = re.compile(r"\b(\d{1,2}:\d{2})(?:\s*(?:am|pm))?\b", re.I)


def verify_brief_grounding(plain, framed):
    """Verify a framed or LLM-polished brief neither invented numbers nor dropped clock times or core content."""
    p = (plain or "").strip()
    f = (framed or "").strip()
    if not p:
        return True
    if not f or len(f) < int(len(p) * 0.7):
        return False
    from .connect import numbers_ok
    if numbers_ok(f, p):
        return False
    plain_times = {t.lstrip("0") or "0" for t in _CLOCK_RX.findall(p)}
    framed_times = {t.lstrip("0") or "0" for t in _CLOCK_RX.findall(f)}
    if plain_times and not (plain_times <= framed_times):
        return False
    return True

