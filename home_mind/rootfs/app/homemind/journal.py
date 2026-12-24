"""The Mind Journal, kept in Home Mind. Entries spoken to Jeeves are saved on the journal shelf (through the
"Remember in Home Mind" script). Every night at 23:30 the day's entries are summarized by a model (Haiku if
connected) with the same instructions the old calendar automation used, and the summary is saved on
journal/summaries. Days with no entries get nothing."""
import json
import logging
from datetime import datetime, timedelta

from .models import default_model

log = logging.getLogger("homemind.journal")

INSTRUCTIONS = ("These are my spoken journal entries from today, with the time of each. Write a short daily summary "
                "(3-6 sentences) in plain language, in second person (\"you\"). Cover the main themes, decisions, and "
                "anything I said I want to do next. Only mention feelings I actually stated. Never infer emotions, add "
                "advice, or comment on the entries themselves (times, labels, how many there are). Use only what I said.")


class Journal:
    def __init__(self, store, models, at="23:30", mind=None):
        self.store, self.models, self.mind = store, models, mind
        self.at = tuple(int(x) for x in at.split(":"))
        self.done_for = self.tried = None

    def entries(self, day):
        start = datetime.combine(day, datetime.min.time()).timestamp()
        end = datetime.combine(day + timedelta(days=1), datetime.min.time()).timestamp()   # 23 or 25 hours on DST days
        rows = self.store.db.execute(
            "SELECT * FROM items WHERE shelf='journal' AND status IN ('active','faded') AND created >= ? AND created < ? "
            "ORDER BY created", (start, end)).fetchall()
        return [self.store._row(r) for r in rows]

    def summarized(self, day):
        return self.store.db.execute(
            "SELECT 1 FROM items WHERE shelf='journal/summaries' AND status IN ('active','faded') AND "
            "json_extract(meta, '$.day') = ? LIMIT 1", (str(day),)).fetchone() is not None

    def late(self, day):
        """Entries said the evening before, after that day's summary was written: they belong to this one."""
        rows = self.store.db.execute("SELECT meta FROM items WHERE shelf='journal/summaries' AND json_extract(meta, '$.day') = ?",
                                     (str(day - timedelta(days=1)),)).fetchall()
        if not rows:
            return []
        had = {i for r in rows for i in (json.loads(r["meta"] or "{}").get("entries") or [])}
        return [e for e in self.entries(day - timedelta(days=1)) if e["id"] not in had]

    async def summarize(self, day=None, model=None):
        day = day or datetime.now().date()
        ents = self.entries(day)
        if ents or day < datetime.now().date():
            ents = self.late(day) + ents
        if not ents:
            return {"day": str(day), "entries": 0, "summary": None}
        names = [n for n in self.models.models if n != "mock"]
        if not model and self.mind is not None and hasattr(self.mind, "private_chain"):
            # journal entries are private: a local model first when one is awake; with private_to_cloud "never"
            # only a local one, and with none awake the summary waits and is tried again
            chain = self.mind.private_chain(["haiku"] if "haiku" in names else names[:1])
            if not chain:
                return {"day": str(day), "entries": len(ents), "summary": None, "skipped": "no local model awake"}
            model = chain[0]
        model = model or default_model(self.models, names)
        if not model:
            return {"error": "no model connected"}
        # a person's personal entries get a summary of their own, personal too; household entries one for everyone
        groups = {}
        for e in ents:
            m = e.get("meta") or {}
            owner = (m.get("owner") or "*") if m.get("scope") == "personal" else None
            groups.setdefault(owner, []).append(e)
        out = None
        for owner, group in sorted(groups.items(), key=lambda kv: kv[0] is not None):
            r = await self._summarize(day, model, group, owner)
            out = out or r
        if len(groups) > 1:
            out = dict(out, summaries=len(groups))
        return out

    async def _summarize(self, day, model, ents, owner):
        from .privacy import is_cloud, mask_all
        lines = "\n".join(f"[{'the night before, ' if datetime.fromtimestamp(e['created']).date() < day else ''}"
                          f"{datetime.fromtimestamp(e['created']).strftime('%I:%M %p').lstrip('0')}] {e['body']}" for e in ents)
        if is_cloud(self.models.get(model)):
            lines = mask_all(lines)        # a summary never needs a code or password, and this one leaves the house
        r = await self.models.get(model).chat("You write short daily journal summaries.",
                                              [{"role": "user", "content": INSTRUCTIONS + "\n\n" + lines}],
                                              max_tokens=400, temperature=0.3)
        n = len(ents)
        title = f"Daily summary {day:%a %b %d %Y} ({n} entr{'y' if n == 1 else 'ies'})"
        at = datetime.combine(day, datetime.min.time()).replace(hour=23, minute=30).timestamp()
        meta = {"day": str(day), "entries": [e["id"] for e in ents], "model": model}
        if owner:
            meta.update(scope="personal", owner=owner)
        out = self.store.remember(text=r["text"].strip(), title=title, kind="note", shelf="journal/summaries",
                                  tags=["journal", "summary"], source="journal", at=min(at, datetime.now().timestamp()),
                                  meta=meta)
        return {"day": str(day), "entries": n, "summary": r["text"].strip(), "id": out.get("id")}

    async def tick(self):
        now = datetime.now()
        before = now.date() - timedelta(days=1)
        if self.tried != (now.date(), now.hour):        # last night's was missed (switched off, no model): in the morning, hourly
            self.tried = (now.date(), now.hour)
            if (now.hour, now.minute) < self.at and self.entries(before) and not self.summarized(before):
                try:
                    await self.summarize(before)
                except Exception:  # noqa: BLE001
                    log.exception("journal summary, the night before")
        if (now.hour, now.minute) >= self.at and self.done_for != now.date():
            self.done_for = now.date()
            if self.summarized(now.date()):
                return          # a restart after tonight's summary: done_for was lost, the summary wasn't
            try:
                r = await self.summarize(now.date())
                log.info("journal summary: %s", {k: v for k, v in r.items() if k != "summary"})
                if r.get("skipped"):
                    self.done_for = None        # try again on the next tick, until midnight
            except Exception:  # noqa: BLE001
                log.exception("journal summary")
