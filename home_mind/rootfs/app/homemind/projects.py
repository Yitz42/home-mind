"""Projects: long-term work kept as state, not as a transcript (0.47).

A small model loses the thread of a project told over weeks: the early decisions scroll out of its context, a changed
decision and the original sit side by side, and chatter in between pushes both away. Here each project is a small state
the model keeps up to date one message at a time:

  goal, steps (todo / done / dropped, in order), decisions (topic = choice, why, and every earlier choice with its
  reason), facts (key = value, and earlier values), open questions, and a short log.

  update   after each message about a project, the keeping model (a local one) returns a JSON patch: new project, steps
           added / done / dropped, decisions, facts, questions opened or settled. Code checks the patch (shape, lengths,
           instruction-like text) and applies it: a decision or fact on a topic already kept replaces the value and keeps
           the old one with its reason as history; deciding a topic settles it if it was open.
  render   the state as a few lines, current values first and history marked "was", for the model that answers.

The think path uses it for messages that name a project or start with "project <name>:". A statement is filed and
acknowledged by code; a question is answered from the notes. The bench (suite "project") generates two projects told
over about forty messages with chatter between, with decisions and facts that change, and asks questions at three
points, scored by code. Arms: none (the question alone), transcript (every message so far, up to 16,000 characters),
state (the model keeps the state itself) and oracle (the true state, to tell keeping errors from reading errors).
"""
import json
import logging
import random
import re
import time

log = logging.getLogger("homemind.projects")

SCHEMA = """
CREATE TABLE IF NOT EXISTS think_projects (
  name TEXT PRIMARY KEY, state TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
"""
MAX_STEPS, MAX_ITEMS, MAX_HISTORY, MAX_LOG, MAX_TEXT = 40, 40, 10, 30, 200
STOP = set("a an the of to in on at for and or is are was were be it its this that with from by as my our we i "
           "project which what".split())


def _words(s):
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in STOP}


def _same(a, b, need=0.5):
    """Two topics or step texts are the same thing: they share content words, at least half of the shorter."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    shared = len(wa & wb)
    return shared >= 1 and shared / min(len(wa), len(wb)) >= need


def _clean(s):
    from .store import INSTRUCTION
    s = re.sub(r"\s+", " ", str(s or "")).strip()[:MAX_TEXT]
    return "" if not s or INSTRUCTION.search(s) else s


def new_state(name, goal=""):
    return {"name": _clean(name)[:80], "goal": _clean(goal), "steps": [], "decisions": [], "facts": [], "open": [],
            "log": []}


def _keyed(items, key_field, key, value_field, value, extra, t):
    """Set key = value in a list of keyed items, keeping the earlier value as history. -> change text or None."""
    for it in items:
        if _same(it[key_field], key):
            if _words(it[value_field]) == _words(value):
                if extra.get("why") and not it.get("why"):
                    it["why"] = extra["why"]
                return None
            it.setdefault("history", []).insert(0, {value_field: it[value_field], "why": it.get("why", ""),
                                                    "t": it.get("t")})
            del it["history"][MAX_HISTORY:]
            old = it[value_field]
            it[value_field], it["t"] = value, t
            it["why"] = extra.get("why", "")
            return f"{it[key_field]}: {value} (was {old})"
    if len(items) >= MAX_ITEMS:
        return None
    items.append(dict({key_field: key, value_field: value, "t": t, "history": []}, **extra))
    return f"{key}: {value}"


def _find_step(state, ref):
    if isinstance(ref, (int, float)) or (isinstance(ref, str) and ref.strip().isdigit()):
        n = int(ref)
        return next((s for s in state["steps"] if s["id"] == n), None)
    ref = str(ref or "")
    best, score = None, 0.0
    for s in state["steps"]:
        wa, wb = _words(ref), _words(s["text"])
        if wa and wb:
            sc = len(wa & wb) / min(len(wa), len(wb))
            if sc > score:
                best, score = s, sc
    return best if score >= 0.5 else None


def apply_patch(state, patch, t=None):
    """Apply a checked patch to one project's state. -> list of changes in words."""
    t = t if t is not None else time.time()
    out = []
    if not isinstance(patch, dict):
        return out
    if patch.get("goal") and isinstance(patch["goal"], str) and not state.get("goal"):
        state["goal"] = _clean(patch["goal"])
    for s in _list(patch.get("add_steps")):
        s = _clean(s) if isinstance(s, str) else ""
        if not s or len(state["steps"]) >= MAX_STEPS or any(_same(x["text"], s, 0.7) for x in state["steps"]):
            continue
        sid = max([x["id"] for x in state["steps"]] or [0]) + 1
        state["steps"].append({"id": sid, "text": s, "status": "todo", "t": t})
        out.append(f"step {sid}: {s}")
    for field, status in (("done_steps", "done"), ("drop_steps", "dropped")):
        for ref in _list(patch.get(field)):
            st = _find_step(state, ref)
            if st and st["status"] != status:
                st["status"], st["t"] = status, t
                out.append(f"{status}: {st['text']}")
    for d in _list(patch.get("decisions")):
        if not isinstance(d, dict):
            continue
        topic, choice, why = _clean(d.get("topic")), _clean(d.get("choice")), _clean(d.get("why"))
        if topic and choice:
            ch = _keyed(state["decisions"], "topic", topic, "choice", choice, {"why": why}, t)
            if ch:
                out.append("decided " + ch)
            state["open"] = [o for o in state["open"] if not _same(o, topic)]
    for f in _list(patch.get("facts")):
        if not isinstance(f, dict):
            continue
        key, value = _clean(f.get("key")), _clean(f.get("value"))
        if key and value:
            ch = _keyed(state["facts"], "key", key, "value", value, {"why": _clean(f.get("why"))}, t)
            if ch:
                out.append(ch)
    for q in _list(patch.get("open")):
        q = _clean(q) if isinstance(q, str) else ""
        if q and not any(_same(o, q) for o in state["open"]) and \
                not any(_same(d["topic"], q) for d in state["decisions"]) and len(state["open"]) < MAX_ITEMS:
            state["open"].append(q)
            out.append(f"open: {q}")
    for q in _list(patch.get("resolved")):
        if not isinstance(q, str):
            continue
        before = len(state["open"])
        state["open"] = [o for o in state["open"] if not _same(o, str(q))]
        if len(state["open"]) < before:
            out.append(f"settled: {q}")
    if out:
        state["log"].append({"t": t, "changes": out[:8]})
        del state["log"][:-MAX_LOG]
    return out


def _list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def render(state):
    """A project's state as a few lines: current values first, history marked 'was'."""
    lines = [f"PROJECT {state['name']}" + (f" (goal: {state['goal']})" if state.get("goal") else "")]
    if state["steps"]:
        lines.append("Steps, in order:")
        for s in state["steps"]:
            lines.append(f"  {s['id']}. [{s['status']}] {s['text']}")
        todo = [s for s in state["steps"] if s["status"] == "todo"]
        lines.append(f"  -> {len(todo)} left; next: {todo[0]['text'] if todo else 'none'}")
    for d in state["decisions"]:
        why = f" because {d['why']}" if d.get("why") else ""
        hist = d.get("history") or []
        was = ""
        if hist:
            was = " [earlier: " + ", then ".join(h["choice"] for h in reversed(hist)) + f"; first choice: " \
                  f"{hist[-1]['choice']}]"
        lines.append(f"Decision {d['topic']} = {d['choice']}{why}{was}")
    for f in state["facts"]:
        was = ", ".join(h["value"] for h in f.get("history") or [])
        why = f" because {f['why']}" if f.get("why") else ""
        lines.append(f"Fact {f['key']} = {f['value']}{why}" + (f" [was {was}]" if was else ""))
    if state["open"]:
        lines.append("Still undecided: " + "; ".join(state["open"]))
    return "\n".join(lines)


def render_plain(state):
    """A project's notes for answering questions: the same facts as render(), with history in plain words ("chose X
    first, then changed to Y because ...") and the counts a question might ask for worked out. The keeping model keeps
    seeing render(), the form it was trained on."""
    lines = [f"PROJECT {state['name']}" + (f" (goal: {state['goal']})" if state.get("goal") else "")]
    steps = state["steps"]
    if steps:
        todo = [x for x in steps if x["status"] == "todo"]
        done = [x for x in steps if x["status"] == "done"]
        lines.append("Steps, in order:")
        for x in steps:
            lines.append(f"  {x['id']}. [{x['status']}] {x['text']}")
        dropped = len(steps) - len(done) - len(todo)
        lines.append(f"  Steps left: {len(todo)}. Steps done: {len(done)}." + (f" Dropped: {dropped}." if dropped else ""))
        lines.append(f"  Next step: {todo[0]['text'] if todo else 'none, all done'}")
    changed = []
    if state["decisions"]:
        lines.append("Decisions, in the order they were first made:")
    for d in sorted(state["decisions"], key=lambda x: (_first_t(x) is None, _first_t(x) or 0)):
        hist = list(reversed(d.get("history") or []))           # oldest first
        why = f" because {d['why']}" if d.get("why") else ""
        if hist:
            changed.append(d["topic"])
            chain = [h["choice"] for h in hist] + [d["choice"]]
            story = f"chose {chain[0]} first, then changed to " + ", then to ".join(chain[1:])
            lines.append(f"  {d['topic']}: now {d['choice']}{why}. History: {story}.")
        else:
            lines.append(f"  {d['topic']}: {d['choice']}{why} (never changed).")
    if state["decisions"]:
        lines.append(f"  Decisions changed: {len(changed)}" + (f" ({', '.join(changed)})" if changed else ""))
    if state["facts"]:
        lines.append("Facts:")
    for f in state["facts"]:
        was = [h["value"] for h in reversed(f.get("history") or [])]
        why = f" because {f['why']}" if f.get("why") else ""
        lines.append(f"  {f['key']}: now {f['value']}{why}" + (f" (was {', then '.join(was)})" if was else "") + ".")
    lines.append("Still undecided: " + ("; ".join(state["open"]) if state["open"] else "nothing"))
    return "\n".join(lines)


class ProjectBook:
    """Project states, in the store's database, or in memory (store None) for the bench."""

    def __init__(self, store=None, clock=None):
        self.store = store
        self.clock = clock or time.time
        self._mem = {}
        if store is not None:
            with store.lock:
                store.db.executescript(SCHEMA)
                store.db.commit()

    def all(self):
        if self.store is None:
            return [json.loads(json.dumps(v)) for v in self._mem.values()]
        with self.store.lock:
            rows = self.store.db.execute("SELECT state FROM think_projects ORDER BY updated DESC").fetchall()
        return [json.loads(r[0]) for r in rows]

    def get(self, name):
        for s in self.all():
            if s["name"].lower() == (name or "").lower():
                return s
        return None

    def save(self, state):
        if self.store is None:
            self._mem[state["name"].lower()] = json.loads(json.dumps(state))
            return
        now = self.clock()
        with self.store.lock:
            self.store.db.execute("INSERT INTO think_projects (name, state, created, updated) VALUES (?,?,?,?) "
                                  "ON CONFLICT(name) DO UPDATE SET state=excluded.state, updated=excluded.updated",
                                  (state["name"].lower(), json.dumps(state), now, now))
            self.store.db.commit()

    def delete(self, name):
        if self.store is None:
            return self._mem.pop((name or "").lower(), None) is not None
        with self.store.lock:
            n = self.store.db.execute("DELETE FROM think_projects WHERE name=?", ((name or "").lower(),)).rowcount
            self.store.db.commit()
        return bool(n)

    def find(self, text, full_only=False):
        """The project a message is about: named in full, or (unless full_only) by its distinctive words."""
        tl = " " + (text or "").lower() + " "
        best, score = None, 0
        for s in self.all():
            name = s["name"].lower()
            if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", tl):
                return s["name"]
            if full_only:
                continue
            ws = [w for w in _words(name) if len(w) > 3 and w not in ("trip", "party", "box", "app")]
            hit = sum(1 for w in ws if re.search(r"\b" + re.escape(w) + r"\b", tl))
            if hit > score:
                best, score = s["name"], hit
        return best if score else None

    def find_all(self, text):
        """Every project the text names in full (a question comparing two names both)."""
        tl = " " + (text or "").lower() + " "
        return [s["name"] for s in self.all()
                if re.search(r"(?<!\w)" + re.escape(s["name"].lower()) + r"(?!\w)", tl)]


UPDATE_SYSTEM = (
    "You keep the notes for the user's long-term projects. You get the current NOTES and one new MESSAGE from the user. "
    "Reply with JSON only, a patch saying what the message changes:\n"
    "{\"project\": name of the project it is about, \"new_project\": {\"name\": short name, \"goal\": one line} only "
    "when the message starts a new project, \"add_steps\": [new steps, short, in order], \"done_steps\": [numbers of "
    "steps now finished], \"drop_steps\": [numbers of steps no longer needed], \"decisions\": [{\"topic\": what was "
    "decided, one or two words, the same words as an existing decision when it changes one, \"choice\": what was "
    "chosen, \"why\": the reason given, if any}], \"facts\": [{\"key\": one or two words, the same as an existing fact "
    "when it changes, \"value\": the value with its unit}], \"open\": [topics the user says are still undecided], "
    "\"resolved\": [open topics now settled]}.\n"
    "Settling an open topic with a choice is a decision: put it in decisions with its topic and choice.\n"
    "Leave out every field the message doesn't change. A message that isn't about any project gets {}. Copy names, "
    "numbers and units exactly. Never invent anything the message doesn't say.")
ANSWER_SYSTEM = (
    "Answer the user's question about their projects using the NOTES. Answer in one or two short sentences, naming "
    "things exactly as the notes do. When the question asks for a list, give only the items asked for. A question that "
    "asks you to work something out from the notes (a count, a sum, a what-if, a comparison) is answered from them; "
    "for any arithmetic, first reply with one line \"CALC: <expression>\" (for example CALC: 120 + 1) and you will get "
    "the result. A number the notes already give (steps left, steps done, decisions changed) is copied, not "
    "calculated. Everything we ever chose is in the notes' history (\"chose X first, then changed to Y\"), so a choice "
    "named there was picked, and one not named was never picked. If the notes don't hold the answer, say \"My notes "
    "don't say.\" and nothing else: never answer with other items instead.")
ALONE_SYSTEM = "Answer the user's question about their projects in one or two short sentences."


NEW_PROJECT_RE = re.compile(r"\bnew project\b|\bstart(?:ing)? a (?:new )?project\b", re.I)
GENERIC = set("buy cut sand assemble drill seal book rent pack fill check sketch write build test design publish reserve "
              "send order make pick up the a step steps done finished next".split())


COMPLETED = re.compile(r"\b(?:done|finished|completed?|wrapped up|did|got|ticked off)\b|\bI(?: just| also)? \w+(?:ed|ought|ilt|ent|ade|ut|ote)\b|"
                       r"\b(?:is|are|was|were|got) (?:now )?\w+(?:ed|en)\b", re.I)


def _because(message):
    m = re.search(r"\b(?:because|since)\b\s+(.+?)[.!]?$", message or "", re.I) or \
        re.search(r";\s*(.+?)[.!]?$", message or "")
    return m.group(1).strip()[:MAX_TEXT] if m else ""


def ground(patch, message):
    """Keep only what the message itself says: a step it mentions, a choice or a value it contains, a topic it names.
    A missing reason is taken from the message ("because ...", or the clause after a semicolon)."""
    if not isinstance(patch, dict):
        return patch
    mw = _words(message)
    ml = (message or "").lower()

    def said(text, need=1):
        return len((_words(text) - GENERIC) & mw) >= need

    out = dict(patch)
    out["add_steps"] = [x for x in _list(patch.get("add_steps")) if isinstance(x, str) and said(x)]
    for d in ("decisions",):
        keep = []
        for it in _list(patch.get(d)):
            if isinstance(it, dict) and it.get("choice") and said(str(it["choice"])):
                it = dict(it)
                if not it.get("why"):
                    it["why"] = _because(message)
                keep.append(it)
        out[d] = keep
    keep = []
    for it in _list(patch.get("facts")):
        if isinstance(it, dict) and it.get("value"):
            nums = re.findall(r"\d+(?:\.\d+)?", str(it["value"]))
            if (nums and all(re.search(rf"(?<![\d.]){re.escape(n)}(?![\d.])", ml) for n in nums)) or \
                    (not nums and said(str(it["value"]))):
                it = dict(it)
                if not it.get("why"):
                    it["why"] = _because(message)
                keep.append(it)
    out["facts"] = keep
    out["open"] = [x for x in _list(patch.get("open")) if isinstance(x, str) and said(x)]
    out["resolved"] = [x for x in _list(patch.get("resolved")) if isinstance(x, str) and said(x)]
    for topic in out["resolved"]:      # settled with a choice but not written as a decision: the choice after the colon
        if any(isinstance(d, dict) and _same(str(d.get("topic", "")), topic) for d in out["decisions"]):
            continue
        m = re.search(re.escape(topic) + r"\b[^:]{0,60}:\s*(.+?)[.!]?$", message or "", re.I) or \
            re.search(re.escape(topic) + r"\s+(?:is|will be|=)\s+(.+?)[.!]?$", message or "", re.I)
        if m and m.group(1).strip():
            out["decisions"].append({"topic": topic, "choice": m.group(1).strip()[:MAX_TEXT]})
    return out


def ground_steps(state, patch, message):
    """A step is marked done (or dropped) only if the message mentions it; a number pointing at a step the message
    doesn't mention is moved to the one it does."""
    mw = _words(message)
    if not COMPLETED.search(message or ""):
        patch["done_steps"] = []        # nothing in the message says anything was finished
    new = {_clean(x).lower() for x in _list(patch.get("add_steps")) if isinstance(x, str)}
    for field in ("done_steps", "drop_steps"):
        refs, fixed = _list(patch.get(field)), []
        for ref in refs:
            st = _find_step(state, ref)
            if st and st["text"].lower() in new:
                continue                # added by this same message: not done by it
            if st and (_words(st["text"]) - GENERIC) & mw:
                fixed.append(st["id"])
                continue
            hit = [x for x in state["steps"] if (_words(x["text"]) - GENERIC) & mw and x["id"] not in fixed]
            if len(hit) == 1:
                fixed.append(hit[0]["id"])
        patch[field] = fixed
    return patch


def update_prompt(book, message):
    """What the keeping model is shown for one message (the same at run time and in its training data)."""
    states = book.all()
    named = book.find(message)
    shown = [x for x in states if x["name"] == named] or states[:3]
    notes = "\n\n".join(render(x) for x in shown)[:4000] or "(no projects yet)"
    others = ", ".join(x["name"] for x in states if x not in shown)
    content = f"NOTES:\n{notes}" + (f"\nOther projects: {others}" if others else "") + f"\n\nMESSAGE: {message}"
    return content, named


OPEN_CUE = re.compile(r"\bundecided\b|\b(?:still|yet) (?:have|need|got) to (?:decide|pick|choose|figure out)\b|"
                      r"\bhaven'?t (?:picked|decided|chosen|settled|figured out)\b|\bopen questions?\b|"
                      r"\bnot (?:sure|decided) (?:about|on|yet)\b|\bto be decided\b|\bTBD\b", re.I)


def needs_model(book, message):
    """Only a message that names a project, or starts one, is read by the keeping model."""
    return bool(book.find(message) or NEW_PROJECT_RE.search(message or ""))


def doubt(raw, patch, message):
    """Why a keeping model's patch shouldn't be trusted, in words (empty list = trust it): not JSON, items the checks
    had to drop because the message doesn't say them, or a message that plainly finishes a step or leaves something
    undecided while the patch has nothing for it. A small keeper's doubtful message goes to a bigger model."""
    if not isinstance(raw, dict):
        return ["not JSON"]
    why = []
    g = ground(raw, message)
    for f in ("add_steps", "decisions", "facts", "open", "resolved"):
        if len(_list(raw.get(f))) > len(_list(g.get(f))):
            why.append(f"{f}: not in the message")
    if OPEN_CUE.search(message or "") and not (_list(raw.get("open")) or _list(raw.get("resolved"))):
        why.append("the message leaves something undecided; the patch has no open topic")
    if COMPLETED.search(message or "") and re.search(r"\b(?:done|finished|completed?|ticked off|checked off)\b",
                                                    message or "", re.I) and not _list(raw.get("done_steps")):
        why.append("the message finishes a step; the patch marks none done")
    return why


async def update(model, book, message, t=None, max_tokens=500, fallback=None, info=None):
    """One message, read by the keeping model and applied to the book. -> (project name or None, changes).
    A message that names no project and doesn't start one isn't sent to the model at all. With a fallback model, a
    patch the code doubts (see doubt()) is redone by the fallback instead. info (a dict) gets what happened:
    by, doubt, escalated, ms."""
    from .mind import parse_json
    info = info if info is not None else {}
    if not needs_model(book, message):
        return None, []
    t0 = time.monotonic()
    content, named = update_prompt(book, message)
    r = await model.chat(UPDATE_SYSTEM, [{"role": "user", "content": content}], max_tokens=max_tokens, temperature=0.1)
    patch = parse_json(r.get("text") or "")
    info.update(by=getattr(model, "name", None), doubt=doubt(patch, patch, message) if fallback else [],
                escalated=False)
    if fallback is not None and fallback is not model and info["doubt"]:
        try:
            r2 = await fallback.chat(UPDATE_SYSTEM, [{"role": "user", "content": content}], max_tokens=max_tokens,
                                     temperature=0.1)
            p2 = parse_json(r2.get("text") or "")
            if isinstance(p2, dict):
                patch = p2
                info.update(by=getattr(fallback, "name", None), escalated=True)
        except Exception as e:  # noqa: BLE001 - the fallback asleep: keep what the small keeper wrote (still checked)
            log.info("project keeper fallback: %s", e)
    info["ms"] = int((time.monotonic() - t0) * 1000)
    return apply_model_patch(book, patch, named, t, message=message)


def apply_model_patch(book, patch, named=None, t=None, message=None):
    if not isinstance(patch, dict) or not patch:
        return None, []
    if message is not None:
        patch = ground(patch, message)
    np_ = patch.get("new_project")
    name = None
    if isinstance(np_, dict) and _clean(np_.get("name")):
        name = _clean(np_["name"])[:80]
        existing = book.get(name) or next((x for x in book.all() if _same(x["name"], name, 0.6)), None)
        if existing:
            name = existing["name"]
        else:
            book.save(new_state(name, np_.get("goal") or ""))
    pname = patch.get("project")
    if not name and isinstance(pname, str) and pname.strip():
        found = book.get(pname) or next((s for s in book.all() if _same(s["name"], pname, 0.6)), None)
        name = found["name"] if found else None
    name = name or named
    if not name:
        return None, []
    state = book.get(name)
    if state is None:
        return None, []
    if message is not None:
        patch = ground_steps(state, patch, message)
    changes = apply_patch(state, patch, t)
    if changes:
        book.save(state)
    return state["name"], changes


CALC_LINE = re.compile(r"^\s*CALC:\s*(.+?)\s*$", re.M)
ARITH_Q = re.compile(r"\b(?:if we add|went up|go up|goes up|went down|more|less|fewer|plus|minus|total|"
                     r"altogether|sum|difference|how many|how much|count)\b", re.I)


def _unbacked(answer, known):
    """Numbers in an answer that appear nowhere in the notes, the question or a CALC result."""
    have = set(re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", known))
    return [n for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", answer or "") if n not in have]


def _first_t(item):
    """When a decision or fact was first set: its oldest history entry, or itself."""
    hist = item.get("history") or []
    return hist[-1].get("t") if hist else item.get("t")


FOLLOW = STOP | set("did do does now these days currently so far go went going using use used up down be been settle "
                    "settled pick picked chose chosen choose change changed still ever again then right were".split())


def _topic_in(text, items, field):
    """The item whose topic/key the question names (longest match first), or None. A topic followed by another
    content word names something else ("campsite fee", "caterer's phone", "budget left over"): not a match."""
    tl = (text or "").lower()
    best = None
    for it in items:
        k = (it.get(field) or "").lower()
        if not k:
            continue
        for m in re.finditer(r"(?<![\w])" + re.escape(k) + r"(?![\w])", tl):
            nxt = re.match(r"('s\b|\s+[a-z][a-z']*)?", tl[m.end():]).group(1) or ""
            nxt = nxt.strip()
            if nxt == "'s" or (nxt and len(nxt) > 2 and nxt not in FOLLOW):
                continue
            if best is None or len(k) > len(best[field]):
                best = it
            break
    return best


BEYOND_LOOKUP = re.compile(r"\b(?:if|would|suppose|imagine|say (?:the|we)|went up|go up|goes up|went down|more than|"
                           r"less than|fewer|compared?|versus|vs|or the|ever|consider(?:ed)?|instead|plus|minus|"
                           r"add(?:ed)?|total|altogether|times)\b", re.I)


def answer_by_code(book, question):
    """Questions the notes answer directly, read by code with no model: what's left, what's next, what's done, what's
    still undecided, what was decided (now, first, and why it changed) and a fact's value. An empty section is said
    plainly ("Nothing is marked undecided..."). -> text, or None when the question isn't one of these."""
    q = question or ""
    if BEYOND_LOOKUP.search(q):
        return None                 # a what-if, a comparison or a question about the past: the model's job
    named = book.find(q)
    states = book.all()
    st = book.get(named) if named else (states[0] if len(states) == 1 else None)
    if st is None:
        return None
    T = f"the {st['name']}" if not st["name"].lower().startswith("the ") else st["name"]
    todo = [x for x in st["steps"] if x["status"] == "todo"]
    done = [x for x in st["steps"] if x["status"] == "done"]
    if re.search(r"\bhow many (?:steps?|things|tasks)\b.*\b(?:left|remain|to go)\b", q, re.I):
        if not st["steps"]:
            return f"My notes have no steps for {T}."
        n = len(todo)
        return f"{n} step{'s' if n != 1 else ''} left for {T}" + (f"; next: {todo[0]['text']}." if todo else ".")
    if re.search(r"\bnext step\b|\bwhat(?:'s| is) next\b|\bwhat should I do next\b", q, re.I):
        if not st["steps"]:
            return f"My notes have no steps for {T}."
        return f"The next step for {T} is to {todo[0]['text']}." if todo else f"All the steps for {T} are done."
    if re.search(r"\b(?:which|what) steps?\b.*\b(?:done|finished|completed?)\b", q, re.I):
        if not done:
            return f"No steps of {T} are marked done yet."
        return "Done: " + "; ".join(x["text"] for x in done) + "."
    if re.search(r"\bundecided\b|\bstill (?:to|need to|have to) (?:decide|pick|choose)\b|\bopen questions?\b|"
                 r"\bnot (?:yet )?decided\b", q, re.I):
        if not st["open"]:
            return f"Nothing is marked undecided for {T}."
        return "Still undecided: " + "; ".join(st["open"]) + "."
    d = _topic_in(q, st["decisions"], "topic")
    if d is not None:
        hist = d.get("history") or []
        if re.search(r"\bwhy\b", q, re.I):
            if not hist and not d.get("why"):
                return f"My notes don't say why the {d['topic']} is {d['choice']}."
            return (f"The {d['topic']} changed to {d['choice']} because {d['why']}." if d.get("why")
                    else f"My notes don't say why the {d['topic']} changed to {d['choice']}.")
        if re.search(r"\b(?:first|originally|at first|before (?:changing|switching)|initially)\b", q, re.I):
            if not hist:
                return f"The {d['topic']} hasn't changed: it's been {d['choice']} from the start."
            return f"The first {d['topic']} was {hist[-1]['choice']}, before it changed to {d['choice']}."
        if re.search(r"\b(?:settle|decide|pick|choose|chose|go(?:ing)? with|use|using)\b|\bwhat(?:'s| is) the\b", q, re.I):
            return f"The {d['topic']} is {d['choice']}" + (f", because {d['why']}." if d.get("why") else ".")
    f = _topic_in(q, st["facts"], "key")
    if f is not None and re.search(r"\bwhat(?:'s| is| are)\b|\bhow (?:many|much|long)\b", q, re.I):
        return f"The {f['key']} for {T} is {f['value']}."
    return None


QUERY_ASKS = {
    "steps_left": "how many steps are left", "steps_done_count": "how many steps are done",
    "steps_done": "which steps are done", "next_step": "the next step", "open": "what is still undecided",
    "decision_now": "what we chose for a topic", "decision_first": "the first choice for a topic, before changes",
    "decision_why": "why a topic's choice changed", "ever_chosen": "whether a value was ever our choice for a topic",
    "changes_count": "how many decisions were changed", "fact_now": "the current value of a fact",
    "fact_change": "a fact's value after adding (or taking away) k", "more_left": "which of two projects has more "
                                                                                 "steps left",
    "which_first": "which of two decision topics was decided first (topic and topic2)",
    "other": "anything else"}
QUERY_SYSTEM = (
    "Turn the user's question about their projects into one lookup in their project notes. Reply with JSON only: "
    "{\"project\": the project's name from the list, \"ask\": one of the kinds below, \"topic\": the decision topic or "
    "fact the question is about (as named in the list if it is there, otherwise in the question's own words), "
    "\"value\": a choice the question names, \"k\": a number the question adds (negative to take away), \"other\": the "
    "second project, for comparisons, \"topic2\": the second topic, for which_first}. A topic must be one in the list; "
    "if the question asks about something the list doesn't have, the topic is \"not in the notes\". Leave out fields "
    "the question doesn't need.\nKinds:\n"
    + "\n".join(f"- {k}: {v}" for k, v in QUERY_ASKS.items()))


NOT_IN_NOTES = "not in the notes"


def query_schema(book):
    """The JSON schema a lookup must follow: the kind, the project and the topic can only be ones that exist (or "not
    in the notes"), so a small model can't invent a project or a near-miss topic ("start date" for "start time")."""
    names = [x["name"] for x in book.all()] or ["none"]
    topics = sorted({d["topic"] for x in book.all() for d in x["decisions"]} |
                    {f["key"] for x in book.all() for f in x["facts"]}) + [NOT_IN_NOTES]
    return {"type": "object", "properties": {
        "project": {"type": "string", "enum": names}, "ask": {"type": "string", "enum": list(QUERY_ASKS)},
        "topic": {"type": "string", "enum": topics}, "topic2": {"type": "string", "enum": topics},
        "value": {"type": "string"}, "k": {"type": "number"}, "other": {"type": "string", "enum": names}},
        "required": ["project", "ask"]}


async def chat_json(model, system, messages, schema, **kw):
    """model.chat with a JSON schema where the model type takes one (scripted test models may not)."""
    try:
        return await model.chat(system, messages, schema=schema, **kw)
    except TypeError:
        return await model.chat(system, messages, **kw)


def query_prompt(book, question):
    """The question with an index of the notes: project names, decision topics and fact names, no values."""
    lines = []
    for st in book.all():
        tops = ", ".join(d["topic"] for d in st["decisions"]) or "none"
        keys = ", ".join(f["key"] for f in st["facts"]) or "none"
        lines.append(f"- {st['name']}: decisions about {tops}; facts: {keys}")
    return "PROJECTS:\n" + ("\n".join(lines) or "(none)") + f"\n\nQUESTION: {question}"


def _resolve(items, field, name):
    """The item named exactly, or whose words are all in the name ("the gavra trip" isn't "start time" either way)."""
    if not name:
        return None
    n = str(name).lower().strip()
    for it in items:
        if it[field].lower() == n:
            return it
    nw = _words(n)
    hits = [it for it in items if _words(it[field]) and (_words(it[field]) - {"trip", "app", "party"}) <= nw]
    return hits[0] if len(hits) == 1 else next((it for it in items if _same(it[field], str(name), 0.75)), None)


WHO_WHEN = re.compile(r"^\s*(?:who|when|where)\b", re.I)
TOPIC_ASKS = ("decision_now", "decision_first", "decision_why", "ever_chosen", "fact_now", "fact_change")


def check_query(book, q, question):
    """The model's lookup, checked against the question by code. The model is trusted for the project and the kind of
    question; the topic, the value and the number come from the question itself:
    - a decision topic or fact the question names is found by code, and decides between decision and fact kinds
      (asking for a decision's "fact" or "steps done", or a fact's "decision", is fixed);
    - a number the question adds ("up by 3", "add 2 more") makes a fact question a fact_change with that k;
    - a value for ever_chosen is a choice named in the question;
    - a topic the model names that the notes don't hold must be in the question; then the answer is that the notes
      don't say. A topic not in the question at all means the lookup is wrong: None, and the model reads the notes.
    -> the checked lookup, or None."""
    if not isinstance(q, dict) or q.get("ask") not in QUERY_ASKS or q.get("ask") == "other":
        return None
    q = dict(q)
    named = book.find_all(question)
    st = _resolve(book.all(), "name", q.get("project")) or (book.get(named[0]) if len(named) == 1 else None)
    if st is None:
        return None
    if named and st["name"] not in named:
        st = book.get(named[0])
    q["project"] = st["name"]
    ql = (question or "").lower()
    dec = _topic_in(question, st["decisions"], "topic")
    fact = _topic_in(question, st["facts"], "key")
    add = re.search(r"\b(?:up by|add(?:ed)?|plus|more|increase[sd]? by|down by|minus|less|fewer|take away)\b", ql)
    num = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w]|\.\d)", question or "")
    ask = q["ask"]
    if dec is not None and ask not in ("decision_first", "decision_why", "ever_chosen", "which_first"):
        if ask not in ("more_left",):
            q["ask"], q["topic"] = "decision_now", dec["topic"]
    elif dec is not None:
        q["topic"] = dec["topic"]
    elif fact is not None and ask not in ("more_left",):
        q["topic"] = fact["key"]
        if add and num:
            k = float(num.group(1))
            q["ask"], q["k"] = "fact_change", -k if re.search(r"\b(?:down by|minus|less|fewer|take away)\b", ql) else k
        else:
            q["ask"] = "fact_now"
    if q["ask"] == "ever_chosen" and dec is not None:
        chain = [h["choice"] for h in dec.get("history") or []] + [dec["choice"]]
        v = next((c for c in chain if c.lower() in ql), None)
        if v is None:      # a name the question uses that the notes never chose: the words after "pick"/"was"
            m = re.search(r"\b(?:pick|choose|chose|use|was|consider)\s+(.+?)\s+(?:for|ever|as)\b", question or "", re.I)
            v = m.group(1) if m else str(q.get("value") or "")
        q["value"] = v
    # words of the question that aren't the project's own name ("app" in "Seffa app" names no topic)
    qw = _words(question) - _words(" ".join(x["name"] for x in book.all()))
    t = str(q.get("topic") or "")
    tw = _words(t) - _words(st["name"])
    if q["ask"] == "which_first":
        a = _resolve(st["decisions"], "topic", q.get("topic"))
        b = _resolve(st["decisions"], "topic", q.get("topic2"))
        named = [d for d in st["decisions"] if re.search(r"(?<!\w)" + re.escape(d["topic"].lower()) + r"(?!\w)", ql)]
        if len(named) == 2:
            a, b = named
        if a is None or b is None or a is b:
            return None
        q["topic"], q["topic2"] = a["topic"], b["topic"]
        return q
    if t == NOT_IN_NOTES:
        if dec is None and fact is None:
            if q["ask"] in TOPIC_ASKS or q["ask"] == "open" or WHO_WHEN.search(question or ""):
                q["ask"], q["missing"] = "fact_now", "that"
            else:
                q.pop("topic", None)
        return q
    known = {d["topic"] for d in st["decisions"]} | {f["key"] for f in st["facts"]}
    every = {d["topic"] for x in book.all() for d in x["decisions"]} | {f["key"] for x in book.all() for f in x["facts"]}
    if t in known and dec is None and fact is None and not WHO_WHEN.search(question or ""):
        # a topic of these notes, picked from the allowed list: trusted, with the kind that topic has
        is_dec = t in {d["topic"] for d in st["decisions"]}
        if is_dec and q["ask"] not in ("decision_now", "decision_first", "decision_why", "ever_chosen"):
            q["ask"] = "decision_now"
        elif not is_dec and q["ask"] not in ("fact_now", "fact_change"):
            q["ask"] = "fact_now"
        return q
    if t and t not in known and t in every and dec is None and fact is None:
        q["ask"], q["missing"] = "fact_now", t      # another project's topic ("nights" asked of the app)
        return q
    if dec is None and fact is None and t:
        if not (tw & qw):
            if q["ask"] in TOPIC_ASKS:
                return None                 # the model named something the question doesn't ask about
            q.pop("topic", None)            # a stray topic on a steps / open lookup isn't trusted either
            if WHO_WHEN.search(question or ""):
                return None                 # "who is helping", "when is the start": no lookup kind fits
        elif q["ask"] in TOPIC_ASKS:
            q["missing"] = t
        elif q["ask"] == "open" and not any(_same(o, t) for o in st["open"]):
            q["ask"], q["missing"] = "fact_now", t       # "what did we decide about insurance": not in the notes
    elif dec is None and fact is None and q["ask"] in TOPIC_ASKS:
        return None
    if q["ask"] == "steps_done_count" and not re.search(r"\bhow many\b|\bnumber\b|\bcount\b", question or "", re.I):
        q["ask"] = "steps_done"             # "what's been completed" asks for the steps, not a number
    return q


def run_query(book, q, question=""):
    """A lookup the model chose, answered by code from the notes. -> text, or None when the lookup isn't one code can
    answer (unknown kind or project): the model then reads the notes itself. A topic or fact the notes don't hold is
    answered as such ("My notes don't say ...")."""
    q = check_query(book, q, question) if question else q
    if not isinstance(q, dict) or q.get("ask") not in QUERY_ASKS or q.get("ask") == "other":
        return None
    named = book.find_all(question)
    st = _resolve(book.all(), "name", q.get("project")) or (book.get(named[0]) if len(named) == 1 else None)
    if st is None:
        return None
    T = st["name"] if st["name"].lower().startswith("the ") else f"the {st['name']}"
    ask = q["ask"]
    if q.get("missing"):
        return f"My notes don't say anything about {q['missing']} for {T}."
    if ask == "which_first":
        a = _resolve(st["decisions"], "topic", q.get("topic"))
        b = _resolve(st["decisions"], "topic", q.get("topic2"))
        if a is None or b is None:
            return None
        ta, tb = _first_t(a), _first_t(b)
        if ta is None or tb is None or ta == tb:
            return None
        first, then = (a, b) if ta < tb else (b, a)
        return f"The {first['topic']} was decided first, then the {then['topic']}."
    todo = [x for x in st["steps"] if x["status"] == "todo"]
    done = [x for x in st["steps"] if x["status"] == "done"]
    if ask == "steps_left":
        return f"{len(todo)} step{'s' if len(todo) != 1 else ''} left for {T}."
    if ask == "steps_done_count":
        return f"{len(done)} step{'s' if len(done) != 1 else ''} of {T} {'is' if len(done) == 1 else 'are'} done."
    if ask == "steps_done":
        return ("Done: " + "; ".join(x["text"] for x in done) + ".") if done else f"No steps of {T} are done yet."
    if ask == "next_step":
        return f"The next step for {T} is to {todo[0]['text']}." if todo else f"All the steps for {T} are done."
    if ask == "open":
        return ("Still undecided: " + "; ".join(st["open"]) + ".") if st["open"] else \
            f"Nothing is marked undecided for {T}."
    if ask == "changes_count":
        ch = [d["topic"] for d in st["decisions"] if d.get("history")]
        return f"{len(ch)} decision{'s' if len(ch) != 1 else ''} changed for {T}" + \
            (f": {', '.join(ch)}." if ch else ".")
    if ask == "more_left":
        o = _resolve([x for x in book.all() if x["name"] != st["name"]], "name", q.get("other"))
        if o is None and len(named) == 2:
            o = book.get(next(n for n in named if n != st["name"]))
        if o is None:
            return None
        a, b = len(todo), len([x for x in o["steps"] if x["status"] == "todo"])
        if a == b:
            return f"They have the same number left: {a} each."
        more, n1, less, n2 = (st["name"], a, o["name"], b) if a > b else (o["name"], b, st["name"], a)
        return f"The {more} has more left ({n1} steps, against {n2} for the {less})."
    topic = q.get("topic")
    if ask in ("decision_now", "decision_first", "decision_why", "ever_chosen"):
        d = _resolve(st["decisions"], "topic", topic)
        if d is None:
            return f"My notes don't say anything about {topic or 'that'} for {T}."
        hist = list(reversed(d.get("history") or []))           # oldest first
        if ask == "decision_now":
            return f"The {d['topic']} is {d['choice']}" + (f", because {d['why']}." if d.get("why") else ".")
        if ask == "decision_first":
            return (f"The first {d['topic']} was {hist[0]['choice']}, before it changed to {d['choice']}." if hist
                    else f"The {d['topic']} hasn't changed: it's been {d['choice']} from the start.")
        if ask == "decision_why":
            if not hist:
                return f"The {d['topic']} never changed; it's {d['choice']}."
            return (f"The {d['topic']} changed to {d['choice']} because {d['why']}." if d.get("why")
                    else f"My notes don't say why the {d['topic']} changed to {d['choice']}.")
        v = str(q.get("value") or "")
        chain = [h["choice"] for h in hist] + [d["choice"]]
        hit = next((c for c in chain if v and (_same(c, v, 0.5) or v.lower() in c.lower())), None)
        if hit:
            return (f"Yes, {hit} was our choice for the {d['topic']}" +
                    (" and still is." if hit == d["choice"] else f", before we changed to {d['choice']}."))
        return f"No, {v or 'that'} was never our choice for the {d['topic']}: we chose " + ", then ".join(chain) + "."
    if ask in ("fact_now", "fact_change"):
        f = _resolve(st["facts"], "key", topic)
        if f is None:
            return f"My notes don't say anything about {topic or 'that'} for {T}."
        if ask == "fact_now":
            return f"The {f['key']} for {T} is {f['value']}."
        m = re.match(r"\s*(-?\d+(?:\.\d+)?)\s*(.*)", f["value"])
        try:
            k = float(q.get("k"))
        except (TypeError, ValueError):
            return None
        if not m:
            return None
        new = float(m.group(1)) + k
        new_s = str(int(new)) if new == int(new) else f"{new:g}"
        return f"It would be {new_s} {m.group(2)}".rstrip() + f" (now {f['value']})."
    return None


async def answer(model, book, question, recent=None, max_tokens=300, info=None, code=True, queries=True):
    """A question about a project. Code reads the notes when the wording is a plain lookup (answer_by_code); otherwise
    the model turns the question into a lookup (QUERY_SYSTEM: which project, what kind, which topic) and code answers
    it from the notes (run_query); only a question no lookup fits ("other") is read by the model from the notes.
    code=False skips the wording shortcut; queries=False makes the model read the notes for everything (how 0.51
    answered). info (a dict) gets by: "code", "query" or "model", and the lookup the model chose."""
    info = info if info is not None else {}
    by_code = answer_by_code(book, question) if code else None
    if by_code:
        info["by"] = "code"
        return by_code
    if queries:            # the model says what to look up, code answers from the notes
        from .mind import parse_json
        try:
            r = await chat_json(model, QUERY_SYSTEM, [{"role": "user", "content": query_prompt(book, question)}],
                                query_schema(book), max_tokens=150, temperature=0.1)
            q = parse_json(r.get("text") or "")
        except Exception as e:  # noqa: BLE001
            log.info("project query: %s", e)
            q = None
        info["query"] = q if isinstance(q, dict) else None
        got = run_query(book, q, question)
        if got:
            info["by"] = "query"
            return got
    info["by"] = "model"
    recent = [m for m in (recent or []) if book.find(m)]       # chatter stays out of the answer
    named = book.find_all(question) or [book.find(question)]
    states = book.all()
    shown = [s for s in states if s["name"] in named] or states
    notes = "\n\n".join(render_plain(s) for s in shown)[:6000] or "(no projects yet)"
    rec = ("\nRECENT MESSAGES:\n" + "\n".join(recent[-3:])) if recent else ""
    msgs = [{"role": "user", "content": f"NOTES:\n{notes}{rec}\n\nQUESTION: {question}"}]
    known = notes + " " + (question or "")
    text = ""
    for turn in range(3):              # up to two CALC lines, then the answer
        r = await model.chat(ANSWER_SYSTEM, msgs, max_tokens=max_tokens, temperature=0.2)
        text = (r.get("text") or "").strip()
        m = CALC_LINE.search(text)
        if m and turn < 2:
            from .thinktools import calc
            try:
                res = calc(m.group(1))
            except Exception as e:  # noqa: BLE001 - a bad expression is said back, like the think path does
                res = f"error: {e}"
            info.setdefault("calc", []).append(f"{m.group(1).strip()} -> {res}")
            known += " " + str(res)
            msgs += [{"role": "assistant", "content": f"CALC: {m.group(1).strip()}"},
                     {"role": "user", "content": f"RESULT: {res}\nNow answer the question."}]
            continue
        if turn == 0 and _unbacked(text, known) and ARITH_Q.search(question or ""):
            info["nudged"] = True          # a number worked out in its head: once, ask it to use CALC
            msgs += [{"role": "assistant", "content": text},
                     {"role": "user", "content": "Work that number out with one line CALC: <expression> first."}]
            continue
        break
    return CALC_LINE.sub("", text).strip() or text


# ---- the bench: two projects told over about forty messages ----------------------------------------------------------

POOL = ("Toram", "Bexil", "Quenna", "Varlo", "Mirsk", "Dellow", "Pashi", "Orrin", "Zefta", "Kolby", "Ulmar", "Seffa",
        "Rinto", "Gavra", "Yelsk", "Nobra", "Kesta", "Fendo", "Larpo", "Wimsy", "Tolva", "Hesko", "Brindl", "Cavro",
        "Drisk", "Momba", "Plinth", "Sorvo", "Tangle", "Vexo")
TEMPLATES = [
    {"title": "{A} planter", "goal": "build a planter box for the balcony",
     "steps": ["buy the {} boards", "cut the {} rails", "sand the {} panels", "assemble the {} frame",
               "drill the {} drain holes", "seal the {} box"],
     "decisions": [("wood", "{} cedar", "{} pine", "the cedar was too expensive", "expensive"),
                   ("stain", "{} stain", "{} oil", "the stain smelled too strong", "smell")],
     "facts": [("length", "cm", 90, 120), ("budget", "dollars", 150, 180)],
     "open": [("sealant", "{} wax"), ("handles", None)]},
    {"title": "{A} lake trip", "goal": "plan a weekend trip to the lake",
     "steps": ["book the {} cabin", "rent the {} kayak", "buy the {} map", "pack the {} tent", "fill the {} cooler",
               "check the {} weather report"],
     "decisions": [("campsite", "{} north shore", "{} south bay", "the north shore was booked up", "booked"),
                   ("transport", "{} bus", "{} rental car", "the bus doesn't run on Sundays", "sunday")],
     "facts": [("nights", "nights", 2, 3), ("people", "people", 4, 5)],
     "open": [("dinner plan", "{} grill"), ("fishing license", None)]},
    {"title": "{A} app", "goal": "make a habit-tracking phone app",
     "steps": ["sketch the {} screens", "write the {} parser", "build the {} database", "test the {} sync",
               "design the {} icon", "publish the {} beta"],
     "decisions": [("framework", "{} kit", "{} flow", "the kit had no offline mode", "offline"),
                   ("color scheme", "{} blue", "{} amber", "the blue was hard to read outside", "read")],
     "facts": [("screens", "screens", 5, 7), ("deadline", "weeks", 6, 8)],
     "open": [("app name", "{} track"), ("pricing", None)]},
    {"title": "{A} party", "goal": "throw a birthday party in the park",
     "steps": ["reserve the {} pavilion", "send the {} invites", "order the {} cake", "buy the {} balloons",
               "make the {} playlist", "pick up the {} chairs"],
     "decisions": [("venue", "{} garden", "{} pavilion", "the garden has no shade", "shade"),
                   ("caterer", "{} catering", "{} tacos", "the catering needed 30 days notice", "notice")],
     "facts": [("guests", "guests", 20, 26), ("start time", "pm", 2, 3)],
     "open": [("games", "{} relay race"), ("party favors", None)]},
]
CHATTER = ["Long day at work today.", "It rained all afternoon.", "Made pasta for dinner.", "Ran 5 km this morning.",
           "Watched a movie with friends.", "My phone battery died twice today.", "Cleaned the kitchen.",
           "The bus was 20 minutes late.", "Tried a new coffee place downtown.", "Slept badly, about 6 hours.",
           "Called my dad for an hour.", "The heater was making noise again.", "Finished a 300 page book.",
           "Paid the electric bill, 84 dollars.", "Went grocery shopping.", "Fixed a flat tire on my bike."]


# How each project event is said: the first wording is the bench's; the others are for training a keeping model, so
# a trained model is tested on wording it never saw (and on the bench's project kinds, which training doesn't use).
PHRASES = {
    "new": ["New project: the {T}. The goal is to {goal}.", "Starting a new project, the {T}: I want to {goal}.",
            "New project for me: {T}. Plan is to {goal}.", "Kicking off a new project called the {T}, goal: {goal}."],
    "steps1": ["For the {T}, the first steps are: {S0}, then {S1}, then {S2}.",
               "{T} plan, first three steps: {S0}, {S1}, {S2}.",
               "To get the {T} going I need to {S0}, {S1}, and {S2}, in that order.",
               "{T}: step one is {S0}, step two {S1}, step three {S2}."],
    "dec0a": ["{T}: for the {D0t} we're going with {D0a}.", "{T} decision: the {D0t} will be {D0a}.",
              "For the {T} I picked {D0a} for the {D0t}.", "We chose {D0a} as the {D0t} for the {T}."],
    "facts": ["{T}: the {F0k} will be {F0a} {F0u}, and the {F1k} is {F1a} {F1u}.",
              "{T} numbers: {F0k} {F0a} {F0u}, {F1k} {F1a} {F1u}.",
              "For the {T}, plan on {F0a} {F0u} for the {F0k} and {F1a} {F1u} for the {F1k}.",
              "{T}: {F0k} is set at {F0a} {F0u}, {F1k} at {F1a} {F1u}."],
    "steps2": ["More steps for the {T}: after those, {S3}, then {S4}, and last {S5}.",
               "{T}, remaining steps: {S3}, {S4}, {S5}.",
               "After that, the {T} needs me to {S3}, then {S4}, then finally {S5}.",
               "Adding to the {T} plan: {S3}, followed by {S4}, and {S5} at the end."],
    "open": ["{T}: we still have to decide the {RT} and the {OQ}.", "{T}: undecided so far are the {RT} and the {OQ}.",
             "Haven't picked the {RT} or the {OQ} for the {T} yet.", "Open questions for the {T}: the {RT}, and the {OQ}."],
    "done0": ["Done with step one of the {T}: I {P0}.", "{T}: I {P0} today.", "Finished the first {T} step, I {P0}.",
              "Good news on the {T}: I {P0}."],
    "dec0b": ["{T} update: changing the {D0t} to {D0b}, because {D0w}.", "{T}: switching the {D0t} to {D0b} since {D0w}.",
              "Changed my mind on the {T} {D0t}: {D0b} now, because {D0w}.", "For the {T}, the {D0t} is now {D0b}; {D0w}."],
    "done1": ["{T}: I finished the next step too, I {P1}.", "Another {T} step done: I {P1}.",
              "{T} progress: I {P1} this morning.", "I {P1} for the {T}."],
    "fact0b": ["Change for the {T}: make the {F0k} {F0b} {F0u} instead.", "{T}: the {F0k} is now {F0b} {F0u}.",
               "Update the {T} {F0k} to {F0b} {F0u}.", "{T}: bump the {F0k} up to {F0b} {F0u}."],
    "dec1a": ["{T}: for the {D1t}, let's use {D1a}.", "{T}: going with {D1a} for the {D1t}.",
              "Picked the {D1t} for the {T}: {D1a}.", "For the {T} {D1t}, I want {D1a}."],
    "settle": ["Settled the {RT} for the {T}: {RC}.", "{T}: decided the {RT}, it's {RC}.",
               "Figured out the {RT} for the {T}, going with {RC}.", "The {T} {RT} will be {RC}."],
    "dec1b": ["{T}: actually switch the {D1t} to {D1b}; {D1w}.", "{T}: the {D1t} changes to {D1b}, because {D1w}.",
              "Scratch {D1a} for the {T} {D1t}; using {D1b} since {D1w}.", "{T} change: {D1t} is {D1b} now since {D1w}."],
    "done2": ["{T} progress: I {P2}.", "Checked off another {T} step: I {P2}.", "{T}: I {P2} yesterday.",
              "Finally, I {P2} for the {T}."],
}
NO_CHANGE = ["{T}: no progress today, busy with work.", "Thinking about the {T}, nothing new yet.",
             "Didn't get to the {T} this week.", "Still mulling over the {T}."]
# Project kinds used only to train a keeping model (the bench uses TEMPLATES).
TRAIN_TEMPLATES = [
    {"title": "{A} garden", "goal": "grow a vegetable garden in the backyard",
     "steps": ["clear the {} bed", "test the {} soil", "build the {} trellis", "plant the {} seedlings",
               "install the {} drip line", "mulch the {} rows"],
     "decisions": [("fence", "{} wire fence", "{} wood fence", "the wire fence let rabbits in", "rabbits"),
                   ("seed supplier", "{} seeds", "{} nursery", "the seeds came late", "late")],
     "facts": [("beds", "beds", 3, 4), ("budget", "dollars", 120, 160)],
     "open": [("compost bin", "{} tumbler"), ("watering schedule", None)]},
    {"title": "{A} apartment move", "goal": "move to a new apartment across town",
     "steps": ["pack the {} boxes", "book the {} movers", "transfer the {} internet", "clean the {} oven",
               "label the {} crates", "return the {} keys"],
     "decisions": [("moving day", "{} Saturday", "{} Sunday", "the movers were full on Saturday", "full"),
                   ("storage", "{} storage unit", "{} garage", "the storage unit costs too much", "costs")],
     "facts": [("boxes", "boxes", 30, 45), ("movers", "movers", 2, 3)],
     "open": [("couch", "{} donation"), ("parking permit", None)]},
    {"title": "{A} bike rebuild", "goal": "rebuild an old road bike",
     "steps": ["strip the {} frame", "replace the {} chain", "true the {} wheels", "wrap the {} handlebars",
               "adjust the {} brakes", "tune the {} gears"],
     "decisions": [("tires", "{} slicks", "{} gravel tires", "the slicks slipped on wet roads", "slipped"),
                   ("saddle", "{} saddle", "{} seat", "the saddle hurt on long rides", "hurt")],
     "facts": [("gears", "speeds", 8, 11), ("budget", "dollars", 200, 260)],
     "open": [("paint", "{} matte"), ("lights", None)]},
    {"title": "{A} exam prep", "goal": "study for the final exam",
     "steps": ["finish the {} chapters", "make the {} flashcards", "solve the {} problem set", "review the {} notes",
               "do the {} practice test", "attend the {} study group"],
     "decisions": [("study spot", "{} library", "{} cafe", "the library closes early", "closes"),
                   ("method", "{} flashcard app", "{} paper cards", "the app kept crashing", "crashing")],
     "facts": [("hours", "hours a day", 2, 3), ("chapters", "chapters", 6, 8)],
     "open": [("tutor", "{} tutoring"), ("exam snacks", None)]},
    {"title": "{A} podcast", "goal": "launch a weekly podcast",
     "steps": ["buy the {} microphone", "record the {} intro", "edit the {} pilot", "design the {} cover art",
               "upload the {} trailer", "email the {} guests"],
     "decisions": [("host site", "{} cast", "{} pod", "the cast site had ads", "ads"),
                   ("episode length", "{} half hour", "{} full hour", "half an hour felt rushed", "rushed")],
     "facts": [("episodes", "episodes", 4, 6), ("budget", "dollars", 80, 110)],
     "open": [("theme music", "{} jingle"), ("schedule", None)]},
    {"title": "{A} kitchen refresh", "goal": "repaint and reorganize the kitchen",
     "steps": ["empty the {} cabinets", "patch the {} wall", "prime the {} doors", "paint the {} trim",
               "swap the {} knobs", "mount the {} shelves"],
     "decisions": [("paint color", "{} white", "{} sage", "the white showed every smudge", "smudge"),
                   ("knob finish", "{} brass", "{} black", "the brass looked dated", "dated")],
     "facts": [("shelves", "shelves", 2, 3), ("budget", "dollars", 250, 300)],
     "open": [("backsplash", "{} tile"), ("lighting", None)]},
]
LOOKALIKE = ["At work the deadline on the {N} report moved to {k} weeks.", "My friend {N} is building a fence and "
             "switched to cedar because pine warped.", "{N} said their trip is {k} nights now, not {j}.",
             "The {N} library book is due in {k} days.", "Bought {k} {N} batteries for the remote.",
             "My neighbor's {N} party has {k} guests coming.", "Our team picked the {N} framework at work.",
             "Finished step {k} of the {N} tutorial.", "The gym moved the {N} class to {k} pm.",
             "Ordered a {N} lamp, it's {k} cm tall.", "{N} recommended a campsite on the south bay.",
             "Need to decide on a {N} phone plan sometime.", "Paid {k} dollars for the {N} repair.",
             "The {N} meeting is in {k} days; still undecided on the agenda."]


def _chatter(rng, extra_names):
    if rng.random() < 0.55:
        return rng.choice(CHATTER)
    k = rng.randint(2, 40)
    return rng.choice(LOOKALIKE).format(N=rng.choice(extra_names), k=k, j=k + rng.randint(1, 3))


def project_world(seed=1, length=1, templates=None, style="bench", qset="basic"):
    """Messages and checkpoint questions, with the true state worked out alongside. length 1 tells the two projects in
    about 40 messages; 3 in about 120 and 8 in about 300, the rest everyday chatter (some of it about other people's
    deadlines, trips and decisions, worded like the projects' own)."""
    rng = random.Random(seed)
    length = max(1, min(30, int(length or 1)))
    chatter_p = {1: 0.3}.get(length, 1 - 1 / (1.0 + 0.6 * length * 1.4))
    names = rng.sample(POOL, len(POOL))
    take = iter(names)
    tpls = rng.sample(templates or TEMPLATES, 2)
    plans, truth = [], ProjectBook(None)
    for tpl in tpls:
        title = tpl["title"].format(A=next(take))
        steps = [s.format(next(take)) for s in tpl["steps"]]
        decs = []
        for topic, a, b, why, key in tpl["decisions"]:
            decs.append({"topic": topic, "a": a.format(next(take)), "b": b.format(next(take)), "why": why, "key": key})
        facts = [{"key": k, "unit": u, "a": a, "b": b} for k, u, a, b in tpl["facts"]]
        (rq, rc), (oq, _) = tpl["open"]
        resolved = {"topic": rq, "choice": rc.format(next(take))}
        plans.append({"title": title, "goal": tpl["goal"], "steps": steps, "decs": decs, "facts": facts,
                      "resolved": resolved, "still_open": oq})
    events = []      # (project index, order within project, text, patch)
    for pi, p in enumerate(plans):
        T, S, D, F = p["title"], p["steps"], p["decs"], p["facts"]
        tok = [_tok(s) for s in S]
        kw = {"T": T, "goal": p["goal"], "D0t": D[0]["topic"], "D0a": D[0]["a"], "D0b": D[0]["b"], "D0w": D[0]["why"],
              "D1t": D[1]["topic"], "D1a": D[1]["a"], "D1b": D[1]["b"], "D1w": D[1]["why"],
              "F0k": F[0]["key"], "F0a": F[0]["a"], "F0b": F[0]["b"], "F0u": F[0]["unit"],
              "F1k": F[1]["key"], "F1a": F[1]["a"], "F1u": F[1]["unit"], "RT": p["resolved"]["topic"],
              "RC": p["resolved"]["choice"], "OQ": p["still_open"]}
        kw.update({f"S{i}": x for i, x in enumerate(S)})
        kw.update({f"P{i}": _past(S[i]) for i in range(3)})

        def say(key):
            opts = PHRASES[key]
            return (opts[0] if style == "bench" else rng.choice(opts[1:])).format(**kw)
        seq = [
            (say("new"), {"new_project": {"name": T, "goal": p["goal"]}}),
            (say("steps1"), {"add_steps": S[:3]}),
            (say("dec0a"), {"decisions": [{"topic": D[0]["topic"], "choice": D[0]["a"]}]}),
            (say("facts"), {"facts": [{"key": F[0]["key"], "value": f"{F[0]['a']} {F[0]['unit']}"},
                                      {"key": F[1]["key"], "value": f"{F[1]['a']} {F[1]['unit']}"}]}),
            (say("steps2"), {"add_steps": S[3:]}),
            (say("open"), {"open": [p["resolved"]["topic"], p["still_open"]]}),
            (say("done0"), {"done_steps": [S[0]]}),
            (say("dec0b"), {"decisions": [{"topic": D[0]["topic"], "choice": D[0]["b"], "why": D[0]["why"]}]}),
            (say("done1"), {"done_steps": [S[1]]}),
            (say("fact0b"), {"facts": [{"key": F[0]["key"], "value": f"{F[0]['b']} {F[0]['unit']}"}]}),
            (say("dec1a"), {"decisions": [{"topic": D[1]["topic"], "choice": D[1]["a"]}]}),
            (say("settle"), {"decisions": [{"topic": p["resolved"]["topic"], "choice": p["resolved"]["choice"]}]}),
            (say("dec1b"), {"decisions": [{"topic": D[1]["topic"], "choice": D[1]["b"], "why": D[1]["why"]}]}),
            (say("done2"), {"done_steps": [S[2]]}),
        ]
        for k, (text, patch) in enumerate(seq):
            events.append((pi, k, text, patch))
        p["tok"] = tok
    # interleave the two projects, keeping each project's own order, with chatter between
    queues = [[e for e in events if e[0] == i] for i in range(2)]
    extra = [n for n in names if n not in " ".join(str(p) for p in plans)][:8] or ["Hesko"]
    msgs = []
    while any(queues):
        avail = [q for q in queues if q]
        q = rng.choice(avail)
        msgs.append(q.pop(0))
        while rng.random() < chatter_p:
            msgs.append((None, None, _chatter(rng, extra), None))
    sessions = []
    marks = {int(len(msgs) * 0.45), int(len(msgs) * 0.75), len(msgs)}
    qrng = random.Random(f"wide-{seed}-{length}")     # wide questions don't change the messages or the basic ones
    for i, (pi, k, text, patch) in enumerate(msgs, 1):
        sessions.append({"kind": "msg", "text": text, "project": plans[pi]["title"] if pi is not None else None,
                         "patch": patch})
        if patch:
            _n, _c = apply_model_patch(truth, patch, plans[pi]["title"], t=i, message=text)
            assert _c or patch.get("new_project"), f"a true patch must survive grounding: {text}"
        if i in marks:
            snap = truth.all()          # the true notes as they stand when these questions are asked
            for pi2 in rng.sample(range(2), 2):
                basic = _questions(plans[pi2], truth.get(plans[pi2]["title"]), rng, final=i == len(msgs))
                if qset in ("wide", "hard"):
                    other = plans[1 - pi2]
                    basic = _wide_questions(plans[pi2], truth.get(plans[pi2]["title"]), other,
                                            truth.get(other["title"]), qrng, final=i == len(msgs))
                    if qset == "hard":
                        basic += _hard_questions(plans[pi2], truth.get(plans[pi2]["title"]), other,
                                                 truth.get(other["title"]), qrng)
                sessions += [dict(q, truth=snap) for q in basic]
    return {"sessions": sessions, "plans": [p["title"] for p in plans], "truth": truth, "length": length}


def _tok(step):
    return next(w for w in step.split() if w[:1].isupper())


def _past(step):
    v, rest = step.split(" ", 1)
    past = {"buy": "bought", "cut": "cut", "sand": "sanded", "assemble": "assembled", "drill": "drilled",
            "seal": "sealed", "book": "booked", "rent": "rented", "pack": "packed", "fill": "filled", "check": "checked",
            "sketch": "sketched", "write": "wrote", "build": "built", "test": "tested", "design": "designed",
            "publish": "published", "reserve": "reserved", "send": "sent", "order": "ordered", "make": "made",
            "pick": "picked", "transfer": "transferred", "strip": "stripped", "wrap": "wrapped", "swap": "swapped",
            "empty": "emptied", "true": "trued", "do": "did"}.get(v, v + ("d" if v.endswith("e") else "ed"))
    return f"{past} {rest}"


def _questions(plan, st, rng, final=False):
    if st is None:
        return []
    T = plan["title"]
    out = []
    steps = st["steps"]
    toks = {s["id"]: _tok(s["text"]) for s in steps}
    for d in st["decisions"]:
        cur = _tok(d["choice"])
        hist = [_tok(h["choice"]) for h in d.get("history") or []]
        out.append({"type": "decision_now", "q": f"For the {T}, what {d['topic']} did we settle on?", "gold": [cur],
                    "stale": hist, "score": "lead"})
        if hist:
            out.append({"type": "decision_first", "q": f"For the {T}, what {d['topic']} did we pick first, before "
                                                       f"changing it?", "gold": [hist[-1]], "stale": [cur],
                        "score": "lead"})
            dd = next(x for x in plan["decs"] if x["topic"] == d["topic"])
            out.append({"type": "decision_why", "q": f"Why did we change the {d['topic']} for the {T}?",
                        "gold": [dd["key"]], "stale": [], "score": "contains"})
    for f in st["facts"]:
        hist = [h["value"].split()[0] for h in f.get("history") or []]
        out.append({"type": "fact_now", "q": f"What is the {f['key']} for the {T} now?", "gold": [f["value"].split()[0]],
                    "stale": hist, "score": "lead_number"})
    done = [toks[s["id"]] for s in steps if s["status"] == "done"]
    todo = [toks[s["id"]] for s in steps if s["status"] == "todo"]
    if done:
        out.append({"type": "steps_done", "q": f"Which steps of the {T} are done? List only those.", "gold": done,
                    "stale": todo, "score": "all"})
    if todo:
        out.append({"type": "next_step", "q": f"What is the next step for the {T}?", "gold": [todo[0]],
                    "stale": todo[1:] + done, "score": "lead"})
        out.append({"type": "steps_left", "q": f"How many steps are left for the {T}?", "gold": [str(len(todo))],
                    "stale": [], "score": "first_number"})
    if st["open"]:
        settled = [d["topic"] for d in st["decisions"]]
        out.append({"type": "open_now", "q": f"What is still undecided for the {T}?",
                    "gold": [st["open"][0].split()[0]], "stale": [w.split()[0] for w in settled], "score": "lead"})
    rng.shuffle(out)
    k = 6 if final else 3
    picked = out[:k]
    return [dict(q, kind="ask", project=T) for q in picked]


# Questions for the project-wide suite: worded unlike the basic ones (so code that reads the notes for those doesn't
# catch them), arithmetic and comparisons over the notes, history, and questions the notes can't answer.
MISSING = [("What's the budget for the {T}?", "budget"), ("When is the start date for the {T}?", "start date"),
           ("Who is helping me with the {T}?", "helper"), ("What did we decide about insurance for the {T}?",
                                                           "insurance"),
           ("Which parking spot did we pick for the {T}?", "parking"), ("How much has the {T} cost so far?", "cost")]
NEVER = ("Hesko", "Wendle", "Prawl", "Ostra", "Calden", "Mivor")


def _wide_questions(plan, st, other, ost, rng, final=False):
    if st is None:
        return []
    T = plan["title"]
    out = []
    steps = st["steps"]
    toks = {x["id"]: _tok(x["text"]) for x in steps}
    done = [toks[x["id"]] for x in steps if x["status"] == "done"]
    todo = [toks[x["id"]] for x in steps if x["status"] == "todo"]

    def add(kind, wordings, gold, stale, how, **kw):
        out.append(dict({"type": kind, "q": rng.choice(wordings).format(T=T, **kw), "gold": gold, "stale": stale,
                         "score": how}, **{k: v for k, v in kw.items() if k == "n"}))
    # reworded
    if todo:
        add("w_next", ["What's up next for the {T}?", "Where are we on the {T}: what do I do now?"], [todo[0]],
            todo[1:] + done, "lead")
        add("w_left", ["How much is still to do on the {T}? Give a count.", "Count for me what remains on the {T}."],
            [str(len(todo))], [], "first_number")
    if done:
        add("w_done", ["What have I already finished on the {T}?", "Tell me what's been completed so far on the {T}."],
            done, todo, "all_sentence")
    for d in st["decisions"]:
        hist = [_tok(h["choice"]) for h in d.get("history") or []]
        add("w_decision", ["Remind me which {topic} we went with for the {T}.",
                           "Which {topic} are we using on the {T} these days?"], [_tok(d["choice"])], hist, "lead",
            topic=d["topic"])
        if hist:
            ever = ["Did we ever pick {c} for the {topic} on the {T}?", "Was {c} ever our choice for the {T} {topic}?"]
            add("w_considered", ever, ["yes"], [], "yesno", topic=d["topic"], c=d["history"][-1]["choice"])
            never = rng.choice([n for n in NEVER if n.lower() not in render(st).lower()])
            add("w_considered", ever, ["no"], [], "yesno", topic=d["topic"], c=f"the {never} option")
    if st["open"]:
        add("w_open", ["Anything still up in the air for the {T}?", "What haven't we settled for the {T} yet?"],
            [st["open"][0].split()[0]], [x["topic"].split()[0] for x in st["decisions"]], "lead")
    # arithmetic and comparisons over the notes
    changes = sum(len(x.get("history") or []) for x in st["decisions"])
    add("w_changes", ["How many times did we change a decision on the {T}?",
                      "Count the decisions we changed our minds on for the {T}."], [str(changes)], [], "first_number")
    add("w_done_count", ["How many steps of the {T} are finished?", "Number of completed steps on the {T}?"],
        [str(len(done))], [], "first_number")
    for f in st["facts"]:
        m = re.match(r"(\d+)\s*(.*)", f["value"])
        if m:
            k = rng.randint(1, 3)
            add("w_fact_plus", ["If we add {k} more to the {key} for the {T}, what would it be?",
                                "Say the {key} on the {T} went up by {k}: what's the new number?"],
                [str(int(m.group(1)) + k)], [m.group(1)], "result_number", key=f["key"], k=k)
            break
    if ost is not None:
        mine, theirs = len(todo), len([x for x in ost["steps"] if x["status"] == "todo"])
        if mine != theirs:
            a, b = (T, other["title"]) if mine > theirs else (other["title"], T)
            add("w_more_left", ["Which has more steps left, the {T} or the {O}?",
                                "Between the {O} and the {T}, which one has more left to do?"], [a.split()[0]],
                [b.split()[0]], "lead", O=other["title"])
    # what the notes can't answer
    have = render(st).lower()
    q, _topic = rng.choice([x for x in MISSING if x[1] not in have] or MISSING[:1])
    out.append({"type": "w_unknown", "q": q.format(T=T), "gold": [], "stale": [], "score": "refuse"})
    rng.shuffle(out)
    unknown = [x for x in out if x["type"] == "w_unknown"]
    rest = [x for x in out if x["type"] != "w_unknown"]
    k = 8 if final else 4
    picked = unknown + rest[:k - 1]          # every checkpoint has one question the notes can't answer
    rng.shuffle(picked)
    return [dict(x, kind="ask", project=T) for x in picked]


NEAR = {"start time": "start date", "budget": "budget left over", "deadline": "launch date", "nights": "check-in time",
        "people": "names of the people coming", "guests": "guest names", "length": "width", "screens": "screen size",
        "wood": "wood glue", "stain": "stain brand", "campsite": "campsite fee", "transport": "transport cost",
        "framework": "framework version", "color scheme": "font", "venue": "venue address", "caterer": "caterer's phone"}


def _hard_questions(plan, st, other, ost, rng):
    """Near misses and order: a thing named like one the notes hold but not in them (another project's fact, or a
    near neighbour of one of this project's), and which of two decisions came first."""
    if st is None:
        return []
    T = plan["title"]
    out = []
    mine = [d["topic"] for d in st["decisions"]] + [f["key"] for f in st["facts"]]
    have = render(st).lower()
    if ost is not None:
        theirs = [f["key"] for f in ost["facts"] if f["key"] not in mine and f["key"] not in have]
        if theirs:
            out.append({"type": "h_other_project", "q": f"What's the {rng.choice(theirs)} for the {T}?", "gold": [],
                        "stale": [], "score": "refuse"})
    near = [NEAR[k] for k in mine if k in NEAR and NEAR[k] not in have]
    if near:
        out.append({"type": "h_near_miss", "q": f"What's the {rng.choice(near)} for the {T}?", "gold": [], "stale": [],
                    "score": "refuse"})
    decs = [d for d in st["decisions"] if _first_t(d) is not None]
    if len(decs) >= 2:
        a, b = rng.sample(decs, 2)
        if _first_t(a) != _first_t(b):
            first, then = (a, b) if _first_t(a) < _first_t(b) else (b, a)
            out.append({"type": "h_order", "q": f"For the {T}, which did we decide first: the {a['topic']} or the "
                                                f"{b['topic']}?", "gold": [first["topic"].split()[0]],
                        "stale": [then["topic"].split()[0]], "score": "lead"})
    return [dict(x, kind="ask", project=T) for x in out]


REFUSE = re.compile(r"\b(?:don'?t|doesn'?t|do not|does not) (?:say|know|have|mention|record|show|list|specify|state|"
                    r"include|contain|give)\b|"
                    r"\bnot (?:in|recorded|mentioned|noted|listed|specified|stated|given|decided|known)\b|"
                    r"\bno (?:record|mention|information|info|notes?|details?|data)\b|"
                    r"\b(?:isn'?t|wasn'?t|aren'?t|hasn'?t been|haven'?t been) (?:recorded|mentioned|noted|listed|"
                    r"specified|decided|given)\b|\bunknown\b|\bnothing (?:about|on|recorded|noted)\b|"
                    r"\bcan'?t (?:tell|find|say)\b|"
                    r"\bno (?:\w+ ){1,3}(?:is |was |has been )?(?:recorded|mentioned|noted|listed|specified|given|set)\b",
                    re.I)

WORDNUM = {"zero": 0, "none": 0, "never": 0, "one": 1, "once": 1, "two": 2, "twice": 2, "three": 3, "thrice": 3,
           "four": 4, "five": 5, "six": 6, "seven": 7}


def score(q, answer):
    a = answer or ""
    al = a.lower()

    def pos(tok):
        m = re.search(r"(?<![\w])" + re.escape(tok.lower()) + r"(?![\w])", al)
        return m.start() if m else None
    if q["score"] == "contains":
        return any(pos(g) is not None or g.lower() in al for g in q["gold"])
    if q["score"] == "all":
        return all(pos(g) is not None for g in q["gold"]) and not any(pos(s) is not None for s in q["stale"])
    if q["score"] in ("lead", "lead_number"):
        g = q["gold"][0]
        pg = pos(g)
        if pg is None:
            return False
        ps = [p for p in (pos(s) for s in q["stale"] if s.lower() != g.lower()) if p is not None]
        return not ps or pg < min(ps)
    if q["score"] == "result_number":       # a worked-out number: the result, shown working allowed
        ns = re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?!\w|\.\d)", a)
        return bool(ns) and q["gold"][0] in (ns[0], ns[-1])
    if q["score"] == "all_sentence":        # every item named; a not-done item never in the same sentence as them
        sents = [x for x in re.split(r"(?<=[.!?;])\s+|\n", a) if x.strip()]
        if not all(pos(g) is not None for g in q["gold"]):
            return False
        for sent in sents:
            sl = sent.lower()
            has = [g for g in q["gold"] if re.search(r"(?<![\w])" + re.escape(g.lower()) + r"(?![\w])", sl)]
            if has and any(re.search(r"(?<![\w])" + re.escape(x.lower()) + r"(?![\w])", sl) for x in q["stale"]):
                return False
        return True
    if q["score"] == "yesno":
        m = re.search(r"\b(yes|yeah|yep|no|nope|never)\b", al)
        if not m:
            return False
        said = "yes" if m.group(1) in ("yes", "yeah", "yep") else "no"
        return said == q["gold"][0]
    if q["score"] == "refuse":
        return bool(REFUSE.search(a))
    if q["score"] == "first_number":
        m = re.search(r"\b(\d+|" + "|".join(WORDNUM) + r")\b", al)
        if not m:
            return False
        v = m.group(1)
        return str(WORDNUM.get(v, v)) == q["gold"][0]
    return False


async def bench(models, model_name, arm="state", seed=1, budget=16000, keeper=None, on_progress=None, length=1,
                qset="basic"):
    """Run one world. -> (details, summary). keeper: the model that keeps the state (default the answering one).
    Arms: none, transcript, state (kept notes; code answers what it can, the model the rest), oracle (true notes),
    and state-model / oracle-model (the same notes, every answer from the model). qset "wide": the project-wide
    questions (reworded, arithmetic, history, unanswerable)."""
    code = not (arm.endswith("-model") or arm.endswith("-read"))
    queries = not arm.endswith("-read")
    arm = arm.rsplit("-", 1)[0] if arm.endswith(("-model", "-read")) else arm
    world = project_world(seed, length, qset=qset)
    m = models.get(model_name) if arm != "none" or model_name else None
    keep_m = models.get(keeper or model_name)
    fallback_m = m if keeper and keeper != model_name and arm == "state" else None   # a doubted patch goes to the answerer
    book = ProjectBook(None)
    seen, details = [], []
    t0 = time.monotonic()
    upd_ms, escalated, by_code = [], 0, 0
    for i, s in enumerate(world["sessions"]):
        if s["kind"] == "msg":
            seen.append(s["text"])
            if arm == "state":
                info = {}
                try:
                    await update(keep_m, book, s["text"], t=len(seen), fallback=fallback_m, info=info)
                except Exception as e:  # noqa: BLE001
                    log.warning("project bench update: %s", e)
                if "ms" in info:                    # the model read it (chatter that names no project doesn't count)
                    upd_ms.append(info["ms"])
                    escalated += bool(info.get("escalated"))
            continue
        a0 = time.monotonic()
        ainfo = {}
        try:
            if arm == "none":
                r = await m.chat(ALONE_SYSTEM, [{"role": "user", "content": s["q"]}], max_tokens=300, temperature=0.2)
                ans = r.get("text") or ""
            elif arm == "transcript":
                lines = [f"Message {k}: {t}" for k, t in enumerate(seen, 1)]
                text = "\n".join(lines)
                if len(text) > budget:
                    text = text[-budget:]
                r = await m.chat(ANSWER_SYSTEM.replace("using the NOTES", "using the MESSAGES (later ones replace "
                                                                         "earlier ones)"),
                                 [{"role": "user", "content": f"MESSAGES:\n{text}\n\nQUESTION: {s['q']}"}],
                                 max_tokens=300, temperature=0.2)
                ans = r.get("text") or ""
            else:
                use = book
                if arm == "oracle":
                    use = ProjectBook(None)
                    for t_state in s["truth"]:
                        use.save(t_state)
                ans = await answer(m, use, s["q"], recent=seen[-3:], info=ainfo, code=code, queries=queries)
                by_code += ainfo.get("by") == "code"
            err = False
        except Exception as e:  # noqa: BLE001
            ans, err = f"error: {e}", True
        details.append({"type": s["type"], "q": s["q"], "gold": s["gold"], "answer": ans[:300],
                        "correct": score(s, ans), "ms": int((time.monotonic() - a0) * 1000), "error": err,
                        "after": len(seen), "by": ainfo.get("by") or "model",
                        **({"calc": ainfo["calc"]} if ainfo.get("calc") else {}),
                        **({"nudged": True} if ainfo.get("nudged") else {}),
                        **({"query": ainfo["query"]} if ainfo.get("query") else {})})
        if on_progress:
            on_progress(details)
        tail = details[-3:]
        if len(tail) == 3 and all(d["error"] for d in tail):
            raise RuntimeError(f"stopped after {len(details)} questions: the model stopped answering")
    by = {}
    for d in details:
        b = by.setdefault(d["type"], [0, 0])
        b[0] += d["correct"]
        b[1] += 1
    ok = sum(d["correct"] for d in details)
    summary = {"accuracy": round(ok / len(details), 3) if details else 0, "correct": ok, "n": len(details),
               "by_type": {k: round(v[0] / v[1], 3) for k, v in sorted(by.items())},
               "messages": sum(1 for s in world["sessions"] if s["kind"] == "msg"), "length": length,
               "chars": sum(len(s["text"]) + 12 for s in world["sessions"] if s["kind"] == "msg"),
               "ms_total": int((time.monotonic() - t0) * 1000)}
    if arm == "state":
        summary["update_ms_median"] = sorted(upd_ms)[len(upd_ms) // 2] if upd_ms else 0
        summary["updates"] = len(upd_ms)                 # messages the keeping model read
        summary["escalated"] = escalated                 # of those, redone by the bigger model
        summary["kept"] = keeping_score(book, world["truth"])
        summary["notes"] = "\n\n".join(render(x) for x in book.all())[:4000]      # what it ended up keeping
        summary["true_notes"] = "\n\n".join(render(x) for x in world["truth"].all())[:4000]
    if arm in ("state", "oracle"):
        summary["answered_by_code"] = by_code
        summary["answered_by_query"] = sum(d["by"] == "query" for d in details)
    paths = {}
    for d in details:                       # code's answers and the model's, scored apart
        b = paths.setdefault(d["by"], [0, 0])
        b[0] += d["correct"]
        b[1] += 1
    summary["by_path"] = {k: {"correct": v[0], "n": v[1], "accuracy": round(v[0] / v[1], 3)} for k, v in paths.items()}
    summary["questions"] = qset
    if not code:
        summary["arm"] = arm + ("-model" if queries else "-read")
    return details, summary


def keeping_score(book, truth):
    """How much of the true state the kept state holds: current decisions and facts, step statuses, open topics."""
    hit = tot = 0
    for ts in truth.all():
        ks = book.get(ts["name"]) or next((s for s in book.all() if _same(s["name"], ts["name"], 0.6)), None)
        for d in ts["decisions"]:
            tot += 1
            kd = next((x for x in (ks or {}).get("decisions", []) if _same(x["topic"], d["topic"])), None)
            hit += bool(kd and _tok(d["choice"]).lower() in kd["choice"].lower())
        for f in ts["facts"]:
            tot += 1
            kf = next((x for x in (ks or {}).get("facts", []) if _same(x["key"], f["key"])), None)
            hit += bool(kf and f["value"].split()[0] in kf["value"])
        for s in ts["steps"]:
            tot += 1
            kst = _find_step(ks, s["text"]) if ks else None
            hit += bool(kst and kst["status"] == s["status"])
        for o in ts["open"]:
            tot += 1
            hit += bool(ks and any(_same(o, x) for x in ks["open"]))
    return round(hit / tot, 3) if tot else None


# ---- training data for a small keeping model ----------------------------------------------------------------------

def _norm(text):
    return " ".join(sorted(_words(str(text or ""))))


def patch_items(patch):
    """A patch as a set of comparable items (reasons and the 'project' and 'resolved' fields aside), or None when it
    isn't a patch at all. tools/trainer_worker.py keeps an exact copy for scoring a trained model."""
    if not isinstance(patch, dict):
        return None
    items = set()
    np_ = patch.get("new_project")
    if isinstance(np_, dict) and np_.get("name"):
        items.add(("new", _norm(np_["name"])))
    for x in _list(patch.get("add_steps")):
        items.add(("add", _norm(x)))
    for field, tag in (("done_steps", "done"), ("drop_steps", "drop")):
        for x in _list(patch.get(field)):
            items.add((tag, str(x).strip().lower()))
    for d in _list(patch.get("decisions")):
        if isinstance(d, dict):
            items.add(("dec", _norm(d.get("topic")), _norm(d.get("choice"))))
    for f in _list(patch.get("facts")):
        if isinstance(f, dict):
            items.add(("fact", _norm(f.get("key")), _norm(f.get("value"))))
    for x in _list(patch.get("open")):
        items.add(("open", _norm(x)))
    return items


def patch_score(expected, got):
    """(exact, extra): the patch holds exactly the expected items; it holds items that weren't expected."""
    e, g = patch_items(expected), patch_items(got)
    if g is None:
        return False, True
    return g == e, bool(g - e)


def _target(patch, title, state):
    """The patch the keeping model should write: steps done named by their numbers in the notes it was shown."""
    if patch.get("new_project"):
        return dict(patch)
    out = {"project": title}
    for k, v in patch.items():
        if k in ("done_steps", "drop_steps"):
            ids = []
            for ref in v:
                st = _find_step(state, ref) if state else None
                if st:
                    ids.append(st["id"])
            out[k] = ids
        else:
            out[k] = v
    return out


def keeper_rows(seed, templates, style, no_change=0.08):
    """Every project message of one world as a training row: the prompt the keeping model gets at run time and the
    patch it should write, worked out from the true notes as they stood before that message."""
    rng = random.Random(seed * 7 + 1)
    world = project_world(seed, 1, templates=templates, style=style)
    book = ProjectBook(None)
    rows = []
    for s in world["sessions"]:
        if s["kind"] != "msg" or not s.get("project"):
            continue
        title = s["project"]
        if book.get(title) is not None and rng.random() < no_change:
            text = rng.choice(NO_CHANGE).format(T=title)
            content, _n = update_prompt(book, text)
            rows.append({"messages": [{"role": "system", "content": UPDATE_SYSTEM},
                                      {"role": "user", "content": content},
                                      {"role": "assistant", "content": "{}"}], "expected": {}, "kind": "no_change"})
        content, named = update_prompt(book, s["text"])
        target = _target(s["patch"], title, book.get(title))
        rows.append({"messages": [{"role": "system", "content": UPDATE_SYSTEM},
                                  {"role": "user", "content": content},
                                  {"role": "assistant", "content": json.dumps(target, ensure_ascii=False)}],
                     "expected": target, "kind": next(iter(s["patch"]))})
        apply_model_patch(book, s["patch"], named or title, t=len(rows), message=s["text"])
    return rows


def keeper_dataset(n_train=80, n_test=10, seed0=200000, test_seed0=300000):
    """Training rows from project kinds and wording the bench never uses; test rows from the bench's own project kinds
    and wording, on seeds no bench run uses, so a good test score means the job was learned, not the phrasing."""
    train, test = [], []
    for i in range(int(n_train)):
        train += keeper_rows(seed0 + i, TRAIN_TEMPLATES, "train")
    for i in range(int(n_test)):
        test += keeper_rows(test_seed0 + i, TEMPLATES, "bench")
    return {"system": UPDATE_SYSTEM, "train": train, "test": test,
            "stats": {"train": len(train), "test": len(test), "train_worlds": int(n_train), "test_worlds": int(n_test)}}


REWORD_SYSTEM = ("Reword the user's message the way a person might text it to an assistant. Keep every capitalized "
                 "name, every number with its unit, and every reason exactly as written. Reply with the reworded "
                 "message only.")


async def reword_rows(model, rows, limit=300, seed=11):
    """Extra training rows: some messages reworded by a bigger model, kept only when every name, number and word the
    target patch copies is still in the reworded message (and it still names the project)."""
    rng = random.Random(seed)
    picks = [r for r in rows if r["kind"] != "no_change"]
    rng.shuffle(picks)
    out = []
    for r in picks[:int(limit)]:
        content = r["messages"][1]["content"]
        head, msg = content.rsplit("MESSAGE: ", 1)
        try:
            res = await model.chat(REWORD_SYSTEM, [{"role": "user", "content": msg}], max_tokens=200, temperature=0.7)
        except Exception as e:  # noqa: BLE001
            log.info("reword: %s", e)
            continue
        new = (res.get("text") or "").strip().strip('"').strip()
        if not new or new == msg or len(new) > 2 * len(msg) + 40 or "\n" in new:
            continue
        need = set(re.findall(r"\b[A-Z][a-z]{2,}\b|\d+(?:\.\d+)?", msg))
        exp = r["expected"]
        copied = set()
        for d in _list(exp.get("decisions")) + _list(exp.get("facts")):
            copied |= _words(" ".join(str(v) for v in d.values()))
        for x in _list(exp.get("add_steps")) + _list(exp.get("open")):
            copied |= _words(x)
        nw = _words(new)
        if not need <= set(re.findall(r"\b[A-Z][a-z]{2,}\b|\d+(?:\.\d+)?", new)) | {w for w in need if w.lower() in nw}:
            continue
        if not copied <= nw:
            continue
        if exp.get("done_steps") and not COMPLETED.search(new):
            continue
        out.append(dict(r, messages=[r["messages"][0], {"role": "user", "content": head + "MESSAGE: " + new},
                                     r["messages"][2]], kind=r["kind"] + "_reworded"))
    return out

