"""Learning from conversations overnight.

1. Conversation log. Every minute the Assist pipelines' recent runs (what was said to Jeeves, by voice or text, and
   what Jeeves answered) are copied into a raw `conversations` table. Search never reads it. Questions asked through
   Home Mind's own ask() are logged there too. Raw turns are deleted 30 days after they're processed (60 if never).
2. Nightly extraction (option overnight_time, default 03:00). A large local model (option overnight_model; default
   the biggest local qwen that is configured) reads the day's conversations and lists only what you stated as true:
   no questions, jokes, hypotheticals, things you took back, or things only the assistant said. Each fact is compared
   with memory (the same fact already there is skipped) and filed with source "overnight" and the time it was said.
   The morning summary lists what was learned so a wrong one can be forgotten in one tap from the Memory page.
3. If the model's computer is off, the night is skipped and the backlog is processed the next night.
"""
import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta

from .speakers import FIRST_PERSON

log = logging.getLogger("homemind.overnight")

EXTRACT_SYSTEM = (
    "You read a conversation between a person (U) and an assistant (A) and list the facts the PERSON stated as true "
    "about their own life, home, belongings, plans, schedule, people or preferences.\n"
    "Rules:\n"
    "- Only what U says. Never take facts from A's lines.\n"
    "- Skip questions, requests and commands (\"what's the code?\", \"turn on the light\").\n"
    "- Skip jokes and sarcasm (\"lol\", \"jk\", \"just kidding\"), hypotheticals (\"if I...\", \"would it...\", "
    "\"maybe I should...\"), wishes and guesses.\n"
    "- If U corrects themselves (\"no wait\", \"actually\", \"I mean\"), keep only the corrected version.\n"
    "- Skip general knowledge and small talk (weather, feelings of the moment).\n"
    "- Skip anything A confirms it already saved (A's reply starts with \"Saved\" or \"Journaled\").\n"
    "- Skip facts that say nothing on their own (\"I want you to know this\", \"that is for my family\").\n"
    "- Write each fact in the first person, as U would say it (\"I keep the Kosk toolbox in the garage\"), never "
    "\"the user\" or \"the person\". One standalone sentence naming the thing it is about, with names spelled "
    "exactly as U said them and any date or time U gave. If U uses a relative date (\"yesterday\", \"tomorrow\", "
    "\"next Tuesday\"), resolve it to the exact calendar date using the [YYYY-MM-DD] date on that line. Keep "
    "numbers, codes and names exact.\n"
    "Reply with JSON only: {\"facts\": [{\"text\": \"...\", \"turn\": <number of the U line>}]}. If there are none, "
    "reply {\"facts\": []}.")

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "turn": {"type": ["integer", "null"]}},
                "required": ["text"],
            },
        }
    },
    "required": ["facts"],
}


class Unreadable(ValueError):
    """The model's reply has no facts list in it: the turns are tried again another night."""


def parse_facts(text, strict=False):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        if strict:
            raise Unreadable("no JSON in the reply")
        return []
    try:
        d = json.loads(m.group(0))
    except ValueError:
        if strict:
            raise Unreadable("the reply's JSON doesn't parse") from None
        return []
    facts = d.get("facts") if isinstance(d, dict) else None
    if not isinstance(facts, list):
        # {"facts": "nope"} would otherwise file one note per letter (bug-hunt set)
        if strict and not (isinstance(d, dict) and facts is None and not d):
            raise Unreadable("no facts list in the reply")
        return []
    out = []
    for f in facts:
        if isinstance(f, dict) and str(f.get("text") or "").strip():
            out.append({"text": str(f["text"]).strip(), "turn": f.get("turn")})
        elif isinstance(f, str) and f.strip():
            out.append({"text": f.strip(), "turn": None})
    return out


def safe_for(model, text):
    """Notes read by a model in the cloud (option overnight_model) go with their secret values hidden: tagging,
    linking, reading structure and adding search keys never need the value itself."""
    from .privacy import is_cloud, mask_all
    return mask_all(text) if is_cloud(model) else text


async def extract(model, turns, max_tokens=900):
    """turns: [{"who": "user"|"assistant", "text": ..., "ts": ...}] -> facts with the time they were said."""
    keep = []
    for i, t in enumerate(turns):     # what Jeeves already saved ("Saved: ...") is in memory: leave it out
        nxt = turns[i + 1] if i + 1 < len(turns) else None
        if t["who"] == "user" and nxt and nxt["who"] == "assistant" and \
                re.match(r"\s*(saved|journaled)\b", nxt["text"] or "", re.I):
            continue
        if t["who"] == "assistant" and re.match(r"\s*(saved|journaled)\b", t["text"] or "", re.I):
            continue
        keep.append(t)
    turns = keep
    if not any(t["who"] == "user" for t in turns):
        return []
    lines, idx, days = [], {}, []
    for i, t in enumerate(turns, 1):
        if t.get("ts"):
            try:
                d_str = datetime.fromtimestamp(float(t["ts"])).strftime("%Y-%m-%d")
                if d_str not in days:
                    days.append(d_str)
            except (ValueError, OSError, TypeError):
                pass
        lines.append(f"{i}. {'U' if t['who'] == 'user' else 'A'}: {t['text']}")
        idx[i] = t
    from .privacy import is_cloud, mask_reversible, unmask
    from .models import chat_json
    raw_prompt = "\n".join(lines)
    prompt, secret_map = mask_reversible(raw_prompt) if is_cloud(model) else (raw_prompt, {})
    sys_msg = EXTRACT_SYSTEM
    if days:
        span = days[0] if len(days) == 1 else f"{days[0]} to {days[-1]}"
        sys_msg = f"{EXTRACT_SYSTEM}\nConversation date: {span} (use this to resolve relative dates like yesterday/tomorrow)."
    r = await chat_json(model, sys_msg, [{"role": "user", "content": prompt}],
                        schema=EXTRACT_SCHEMA, max_tokens=max_tokens, temperature=0)
    facts = parse_facts(r["text"], strict=True)
    for f in facts:
        if secret_map:
            f["text"] = unmask(f["text"], secret_map)
        t = idx.get(f["turn"]) if isinstance(f["turn"], int) else None
        if t is None or t["who"] != "user":
            # no usable turn number: pin it to the last thing the person said
            t = next((x for x in reversed(turns) if x["who"] == "user"), turns[-1] if turns else None)
        f["ts"] = t["ts"] if t else time.time()
    return facts


FILLER = {"i", "my", "me", "the", "a", "an", "is", "are", "was", "it", "its", "to", "from", "of", "in", "on", "at",
          "and", "user", "person", "they", "their", "them", "he", "she", "his", "her", "now", "this", "that", "am",
          "pm", "s"}


def _content(text):
    from .store import words
    return {w for w in words(text) if w not in FILLER}


def _keys(text):
    """Names and numbers: two facts about different things or values are never duplicates."""
    names = {w.lower() for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]+\b", text or "")} - FILLER
    nums = set(re.findall(r"\b\d+\b", text or ""))
    return names, nums


def _overlap(a, b):
    """How much of the shorter fact's content the other one covers ("I slept from 1 to 7 am" vs "The person slept
    from 1 to 7 am": 1.0). Different names or numbers: 0 ("the Logor toolbox is in the laundry room" is not the
    Fidor one)."""
    (na, ua), (nb, ub) = _keys(a), _keys(b)
    if (na or nb) and na != nb and not (na <= nb or nb <= na):
        return 0.0
    if na != nb and na and nb:
        return 0.0
    if ua and ub and not (ua <= ub or ub <= ua):
        return 0.0
    wa, wb = _content(a), _content(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


def file_facts(store, facts, source="overnight", meta=None):
    """File extracted facts; skip ones memory already has in nearly the same words, and auto-file to a learned
    shelf via Filer.place when available. Returns (filed ids, skipped)."""
    filer = getattr(store, "filer", None)
    filed, skipped, batch = [], 0, []
    for f in facts:
        hits = store.recall(f["text"], limit=5, touch=False)
        if any(_overlap(f["text"], h["body"]) >= 0.8 for h in hits) or \
                any(_overlap(f["text"], b) >= 0.8 for b in batch) or len(_content(f["text"])) < 2:
            skipped += 1
            continue
        batch.append(f["text"])
        shelf = "inbox"
        m_extra = dict(meta or {}, learned_overnight=True)
        if filer is not None:
            try:
                placed_shelf, placed_meta = filer.place(f["text"])
                if placed_shelf:
                    shelf = placed_shelf
                if placed_meta:
                    m_extra.update(placed_meta)
            except Exception:  # noqa: BLE001
                pass
        r = store.remember(text=f["text"], kind="fact", shelf=shelf, source=source, at=f.get("ts"), meta=m_extra)
        filed.append(r["id"])
    return filed, skipped


class ConvLog:
    KEEP_DONE_DAYS, KEEP_RAW_DAYS = 30, 60

    def __init__(self, store):
        self.store = store
        with store.lock:
            store.db.execute("""CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY, ts REAL, conversation_id TEXT, run_id TEXT UNIQUE, pipeline TEXT,
                user_text TEXT, reply TEXT, processed INTEGER DEFAULT 0)""")
            for col in ("speaker TEXT", "speaker_how TEXT", "device_id TEXT"):
                try:
                    store.db.execute(f"ALTER TABLE conversations ADD COLUMN {col}")
                except Exception:  # noqa: BLE001 - already there
                    pass
            store.db.commit()
        self.who = None          # device_id -> (name or None, how); set by the app from option people (#3)

    def add(self, ts, user_text, reply, conversation_id=None, run_id=None, pipeline=None, speaker=None, how=None,
            device_id=None):
        if not (user_text or "").strip():
            return False
        if speaker is None and device_id and self.who:
            speaker, how = self.who(device_id)
        if getattr(self.store, "vault_key", None):          # secrets are kept sealed: none in the clear here
            from .privacy import mask_all
            user_text, reply = mask_all(user_text), mask_all(reply) if isinstance(reply, str) else reply
        if run_id and self._same_turn(ts, user_text, run_id, device_id, speaker, how):
            return False
        try:
            with self.store.lock:
                self.store.db.execute("INSERT INTO conversations(ts,conversation_id,run_id,pipeline,user_text,reply,speaker,"
                                      "speaker_how,device_id) VALUES(?,?,?,?,?,?,?,?,?)",
                                      (ts, conversation_id, run_id, pipeline, user_text, reply, speaker, how, device_id))
                self.store.db.commit()
            return True
        except Exception:  # noqa: BLE001 - duplicate run id
            return False

    def _same_turn(self, ts, user_text, run_id, device_id, speaker, how):
        """An Assist run whose turn Home Mind already logged itself (its own conversation agent answered it): the
        two are one turn, so the run's id and device go on that row instead of a second copy being learned from."""
        said = " ".join((user_text or "").lower().split())
        with self.store.lock:
            rows = self.store.db.execute(
                "SELECT id, user_text, speaker FROM conversations WHERE run_id IS NULL AND pipeline='home_mind' "
                "AND ts BETWEEN ? AND ?", ((ts or time.time()) - 300, (ts or time.time()) + 300)).fetchall()
            for r in rows:
                if " ".join((r["user_text"] or "").lower().split()) == said:
                    self.store.db.execute(
                        "UPDATE conversations SET run_id=?, device_id=COALESCE(device_id, ?), speaker=COALESCE(speaker, ?), "
                        "speaker_how=COALESCE(speaker_how, ?) WHERE id=?", (run_id, device_id, speaker, how, r["id"]))
                    self.store.db.commit()
                    return True
        return False

    def known(self, run_id):
        return self.store.db.execute("SELECT 1 FROM conversations WHERE run_id=?", (run_id,)).fetchone() is not None

    async def poll(self, ws_call):
        """Copy new Assist pipeline runs (the last few per pipeline are kept by Home Assistant)."""
        pipes = await ws_call({"type": "assist_pipeline/pipeline/list"}) or {}
        added = 0
        for p in pipes.get("pipelines", []):
            runs = await ws_call({"type": "assist_pipeline/pipeline_debug/list", "pipeline_id": p["id"]}) or {}
            for run in runs.get("pipeline_runs", []):
                rid = run.get("pipeline_run_id")
                if not rid or self.known(rid):
                    continue
                d = await ws_call({"type": "assist_pipeline/pipeline_debug/get", "pipeline_id": p["id"],
                                   "pipeline_run_id": rid}) or {}
                said, reply, conv, ts, dev = None, None, None, None, None
                for ev in d.get("events", []):
                    data = ev.get("data") or {}
                    if ev.get("type") == "intent-start":
                        said = data.get("intent_input")
                        conv = data.get("conversation_id") or conv
                        dev = data.get("device_id") or dev
                    elif ev.get("type") == "stt-end":
                        said = said or (data.get("stt_output") or {}).get("text")
                    elif ev.get("type") == "intent-end":
                        out = data.get("intent_output") or {}
                        conv = out.get("conversation_id") or conv
                        reply = ((out.get("response") or {}).get("speech") or {}).get("plain", {}).get("speech")
                    if ev.get("timestamp") and ts is None:
                        try:
                            ts = datetime.fromisoformat(ev["timestamp"].replace("Z", "+00:00")).timestamp()
                        except ValueError:
                            pass
                if self.add(ts or time.time(), said, reply, conv, rid, p.get("name"), device_id=dev):
                    added += 1
        return added

    def pending(self):
        rows = self.store.db.execute("SELECT * FROM conversations WHERE processed=0 ORDER BY ts").fetchall()
        return [dict(r) for r in rows]

    def mark(self, ids):
        with self.store.lock:
            self.store.db.executemany("UPDATE conversations SET processed=1 WHERE id=?", [(i,) for i in ids])
            self.store.db.commit()

    def prune(self):
        now = time.time()
        with self.store.lock:
            self.store.db.execute("DELETE FROM conversations WHERE (processed=1 AND ts < ?) OR ts < ?",
                                  (now - self.KEEP_DONE_DAYS * 86400, now - self.KEEP_RAW_DAYS * 86400))
            self.store.db.commit()


class Overnight:
    def __init__(self, store, models, convlog, at="03:00", model=None):
        self.store, self.models, self.log = store, models, convlog
        self.keys_on = True          # the model adds extra search keys to recent notes (#71)
        self.known_only = False      # True once option people lists anyone: unknown voices (guests) aren't learned from
        self.at = tuple(int(x) for x in (at or "03:00").split(":"))
        self.model = model
        self.done_for = None
        try:            # the last run survives a restart (the panel and the sensors read it)
            self.last = store.kv_get("overnight_last")
        except Exception:  # noqa: BLE001
            self.last = None
        self.enabled = True          # the Overnight learning switch; off skips the nightly run (not a button press)
        self.structure_on = False    # option overnight_structure: the model reads structure the patterns missed

    PREFER = ("qwen9b", "qwen35b")       # 9b first: it reads a night's turns in minutes and leaves the GPU sooner
    RETRY_MIN = 15                       # a sleeping model computer is tried again this often inside the window
    CATCH_UP_HOURS = 12                  # a night skipped for a sleeping computer runs when it's next awake, until then

    def pick_model(self):
        names = list(self.models.models)
        if self.model and self.model in names:
            return self.model
        local = [n for n, m in self.models.models.items() if getattr(m, "type", "") == "ollama"]
        order = [p for p in self.PREFER if p in names] + [n for n in local if n not in self.PREFER]
        up = getattr(self.models, "up", None)
        awake = [n for n in order if up is None or up(n) is not False]
        return (awake or order or [None])[0]

    async def run(self, limit_turns=24):
        name = self.pick_model()
        if not name:
            self.last = {"at": time.time(), "skipped": "no local model configured"}
            return self.last
        model = self.models.get(name)
        try:
            await asyncio.wait_for(model.chat("Reply with OK.", [{"role": "user", "content": "OK?"}], max_tokens=5), 90)
        except Exception as e:  # noqa: BLE001
            self.last = {"at": time.time(), "model": name, "skipped": f"model not reachable ({type(e).__name__}); "
                                                                       "will try again when it's awake"}
            return self.last
        rows = self.log.pending()
        convs = {}
        guests = []
        for r in rows:
            if self.known_only and not r.get("speaker"):
                guests.append(r["id"])      # #79: an unknown voice (a guest, the TV) doesn't become memory
                continue
            convs.setdefault((r["conversation_id"] or f"run-{r['id']}", r.get("speaker")), []).append(r)
        filed, skipped, done = [], 0, list(guests)
        graph_turns = []
        for (cid, who), rs in convs.items():
            for i in range(0, len(rs), limit_turns):
                chunk = rs[i:i + limit_turns]
                turns = []
                for r in chunk:
                    if re.match(r"\s*(saved|journaled)\b", r.get("reply") or "", re.I):
                        continue        # Jeeves already saved this one to memory
                    turns.append({"who": "user", "text": r["user_text"], "ts": r["ts"]})
                    graph_turns.append((r["user_text"], who, r["ts"]))
                    if r.get("reply"):
                        turns.append({"who": "assistant", "text": r["reply"], "ts": r["ts"]})
                if not any(t["who"] == "user" for t in turns):
                    done += [r["id"] for r in chunk]
                    continue
                try:
                    facts = await extract(model, turns)
                except Exception as e:  # noqa: BLE001
                    # an unreadable reply or a failure: these turns wait for another night, three tries at most
                    log.warning("extract %s: %s", cid, e)
                    tries = self.store.kv_get("extract_tries") or {}
                    k = str(chunk[0]["id"])
                    tries[k] = tries.get(k, 0) + 1
                    if tries[k] >= self.EXTRACT_TRIES:
                        done += [r["id"] for r in chunk]
                        tries.pop(k)
                    self.store.kv_set("extract_tries", dict(list(tries.items())[-500:]))
                    continue
                mine = [r["user_text"] for r in chunk if who and FIRST_PERSON.search(r["user_text"] or "")]
                facts = [x for x in facts if "hidden]" not in str(x.get("text") or "")]     # a value that was masked
                personal = [x for x in facts if mine and max(_overlap(x["text"], u) for u in mine) >= 0.4]
                rest = [x for x in facts if x not in personal]
                base = {"conversation_id": cid, **({"said_by": who} if who else {})}
                for group, extra in ((rest, {}), (personal, {"scope": "personal", "owner": who})):
                    if group:
                        f, s = file_facts(self.store, group, meta=dict(base, **extra))
                        filed += f
                        skipped += s
                done += [r["id"] for r in chunk]
        self.log.mark(done)
        self.log.prune()
        read = await self.read_structure(model) if self.structure_on else None
        reshelved = {"moved": [], "suggested": []}
        if getattr(self.store, "filer", None):
            try:
                from .filing import reshelve
                reshelved = reshelve(self.store.filer)        # #32: filing has learned more since these were filed
            except Exception as e:  # noqa: BLE001
                log.warning("reshelve: %s", e)
        tagged = 0
        try:
            tagged = await self.tag_languages(model)
        except Exception as e:  # noqa: BLE001
            log.warning("language tags: %s", e)
        relinked = 0
        try:
            relinked = await self.check_links(model)
        except Exception as e:  # noqa: BLE001
            log.warning("pronoun links: %s", e)
        keyed = 0
        if self.keys_on:
            from .keys import model_keys
            try:
                keyed = await model_keys(self.store, model)     # #71: other words for recent notes
            except Exception as e:  # noqa: BLE001
                log.warning("search keys: %s", e)
        grown = None
        pb = getattr(self, "phrasebook", None)
        if pb is not None and getattr(self, "grow_phrasebook", True):
            try:
                g = await pb.grow(model, 8)            # new odd wordings for sleep and workouts, checked twice
                grown = {k: g[k] for k in ("kept", "review", "dropped", "known", "parser_misread")}
            except Exception as e:  # noqa: BLE001
                log.warning("phrasebook: %s", e)
        mg_rep = None
        mg = getattr(self, "memgraph", None)
        concept_links_added = 0
        if mg is not None:
            try:
                from .memgraph import Archivist, Janitor
                pat = getattr(self, "patterns", None)
                synced = mg.sync_patterns(pat, days=14, owner=getattr(self, "memgraph_owner", None)) if pat is not None else None
                ingested_turns = ingested_patches = 0
                if not getattr(self, "live_archivist", False) and graph_turns:
                    arch = Archivist(mg, personal_rule=getattr(self, "personal_rule", "first_person"))
                    for utext, uwho, uts in graph_turns:
                        if ingested_turns >= 20:
                            break
                        if uwho == "" or arch.should_skip(utext):
                            continue
                        ares = await arch.process_turn(utext, owner=uwho, ts=uts, model=model)
                        ingested_turns += 1
                        ingested_patches += int(ares.get("applied") or 0)
                mg_rep = await Janitor(mg).run_nightly(
                    model, synthesize=getattr(self, "synthesize_connections", True)
                )
                if synced is not None:
                    mg_rep["sensor_sync"] = synced
                if not getattr(self, "live_archivist", False):
                    mg_rep["overnight_ingest"] = {"turns": ingested_turns, "patches": ingested_patches}
                concept_links_added = int((mg_rep.get("connections") or {}).get("note_links") or 0)
            except Exception as e:  # noqa: BLE001
                log.warning("memgraph janitor: %s", e)
        elif hasattr(self.store, "backfill_concept_links"):
            try:
                concept_links_added = int((self.store.backfill_concept_links(days=14, limit=80) or {}).get("links_added") or 0)
            except Exception as e:  # noqa: BLE001
                log.warning("concept links: %s", e)
        emb = getattr(self, "embeddings", None)
        if emb is not None and hasattr(emb, "link_similar"):
            try:
                concept_links_added += int((emb.link_similar(limit=80) or {}).get("links_added") or 0)
            except Exception as e:  # noqa: BLE001
                log.warning("semantic links: %s", e)
        cases_rep = None
        try:
            from .cases import Cases, check as check_case
            all_cases = Cases(self.store).all()
            if all_cases:
                passed = 0
                for c in all_cases[:50]:
                    hs = self.store.recall(c["question"], limit=3, touch=False, quiet=True)
                    top_txt = f"{hs[0].get('title') or ''} {hs[0].get('body') or ''}" if hs else ""
                    if check_case(c, top_txt):
                        passed += 1
                checked_n = min(len(all_cases), 50)
                cases_rep = {"checked": checked_n, "passed": passed, "failed": checked_n - passed}
        except Exception as e:  # noqa: BLE001
            log.warning("cases check: %s", e)
        digest = synthesize_overnight_digest(
            self.store,
            filed_ids=filed,
            mg_rep=mg_rep,
            cases_rep=cases_rep,
            concept_links=concept_links_added,
            projects=getattr(self, "projects", None),
            pantry=getattr(self, "pantry", None),
            calendars=getattr(self, "calendars", None),
            now=time.time(),
        )
        self.last = {"at": time.time(), "model": name, "turns": len(done), "filed": len(filed), "already_known": skipped,
                     "unknown_voices": len(guests), "keys_added": keyed, "links_moved": relinked, "tagged_languages": tagged,
                     "reshelved": len(reshelved["moved"]), "reshelve_suggested": len(reshelved["suggested"]),
                     "concept_links_added": concept_links_added,
                     "ids": filed, **({"structure_read": read} if read is not None else {}),
                     **({"phrasebook": grown} if grown is not None else {}),
                     **({"memgraph": mg_rep} if mg_rep is not None else {}),
                     **({"cases": cases_rep} if cases_rep is not None else {}),
                     **({"digest": digest} if digest else {})}
        self.store.kv_set("overnight_last", self.last)
        return self.last

    EXTRACT_TRIES = 3

    TAG_SYSTEM = ("The note may be in any language. Reply with JSON only: {\"hedge\": true if the writer isn't sure "
                  "(a guess), \"correction\": true if it corrects an earlier note, \"speaker\": the name of the person "
                  "it says said it, or null, \"valid_from\": the date it became true as YYYY-MM-DD if it says one, or null}.")
    TAG_SCHEMA = {
        "type": "object",
        "properties": {
            "hedge": {"type": "boolean"},
            "correction": {"type": "boolean"},
            "speaker": {"type": ["string", "null"]},
            "valid_from": {"type": ["string", "null"]},
        },
    }

    async def tag_languages(self, model, days=2, limit=30):
        """#21: notes not in English get the tags the English patterns would give (a guess, a correction, who said it,
        when it became true) from the model, so versions, guesses and disagreements work for them too."""
        import json
        from . import langs
        from .models import chat_json
        rows = self.store.db.execute(
            "SELECT id, body, meta FROM items WHERE status='active' AND created > ? AND kind != 'procedure' AND source NOT IN "
            "('home','automations','calendar','ticktick','habits','tidy','evening') ORDER BY id DESC LIMIT 300",
            (time.time() - days * 86400,)).fetchall()
        n = 0
        for r in rows:
            m = json.loads(r["meta"] or "{}")
            if m.get("tagged_by") or langs.english(r["body"]):
                continue
            if n >= limit:
                break
            try:
                out = await chat_json(model, self.TAG_SYSTEM, [{"role": "user", "content": safe_for(model, r["body"][:600])}],
                                      schema=self.TAG_SCHEMA, max_tokens=80, temperature=0)
                tags = json.loads(re.search(r"\{.*\}", out.get("text") or "", re.S).group(0))
            except Exception:  # noqa: BLE001
                continue
            m["tagged_by"] = "model"
            m["language"] = langs.guess(r["body"])
            if tags.get("hedge") is True:
                m["hedge"] = True
            if tags.get("correction") is True:
                m["correction"] = True
            if isinstance(tags.get("speaker"), str) and tags["speaker"].strip():
                m.setdefault("speaker", tags["speaker"].strip()[:40])
            vf = tags.get("valid_from")
            if isinstance(vf, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", vf) and "valid_from" not in m:
                from datetime import datetime
                m["valid_from"] = datetime.strptime(vf, "%Y-%m-%d").timestamp()
            with self.store.lock:
                self.store.db.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(m), r["id"]))
                self.store.db.commit()
            n += 1
        return n

    LINK_SYSTEM = ("A short note says 'it', 'its' or 'their' without naming the thing. Which of the numbered earlier notes "
                   "is it about? Reply with the number only, or 0 if none.")

    async def check_links(self, model, days=2, limit=30):
        """#13: re-check pronoun links from the last days with the big model: the note it points to, against the
        notes filed just before it. A different answer moves the link (and the [re: ...] in the title)."""
        import json
        from .speakers import visible
        rows = self.store.db.execute(
            "SELECT id, title, body, created, meta FROM items WHERE status='active' AND created > ? AND meta LIKE "
            "'%refers_to%' ORDER BY id DESC LIMIT ?", (time.time() - days * 86400, limit)).fetchall()
        moved = 0
        for r in rows:
            m = json.loads(r["meta"] or "{}")
            if m.get("refers_by") == "model" or not m.get("refers_to"):
                continue
            note_viewer = m.get("owner") if m.get("scope") == "personal" and m.get("owner") else ""
            raw_cands = self.store.db.execute(
                "SELECT id, title, body, meta FROM items WHERE id < ? AND created >= ? AND kind != 'procedure' AND source NOT IN "
                "('home','automations','calendar','ticktick') ORDER BY id DESC LIMIT 12", (r["id"], r["created"] - 3600)).fetchall()
            cands = [c for c in raw_cands if visible(json.loads(c["meta"] or "{}"), note_viewer)][:5]
            if len(cands) < 2:
                continue
            body = re.sub(r"\s*\[re: .*?\]$", "", r["body"] or "")
            msg = safe_for(model, "Earlier notes:\n" + "\n".join(f"{k + 1}. {c['body'][:200]}" for k, c in enumerate(cands)) +
                           f"\n\nNew note: {body[:300]}")
            try:
                out = await model.chat(self.LINK_SYSTEM, [{"role": "user", "content": msg}], max_tokens=5, temperature=0)
                k = int(re.search(r"\d+", out.get("text") or "0").group(0))
            except Exception:  # noqa: BLE001
                continue
            m["refers_by"] = "model"
            if 1 <= k <= len(cands) and cands[k - 1]["id"] != m["refers_to"]:
                new = cands[k - 1]
                m["refers_to"], m["refers_was"] = new["id"], m["refers_to"]
                title = re.sub(r"\s*\[re: .*?\]$", "", r["title"]) + f" [re: {new['title'][:100]}]"
                moved += 1
            else:
                title = r["title"]
            with self.store.lock:
                self.store.db.execute("UPDATE items SET meta=?, title=? WHERE id=?", (json.dumps(m), title, r["id"]))
                self.store.db.commit()
        return moved

    async def read_structure(self, model, days=2, limit=30):
        """Notes from the last `days` where the patterns found nothing but a word hints at structure: the model reads
        them, and only what it copies straight from the note is kept (structure.from_model)."""
        import json
        from . import structure
        rows = self.store.db.execute(
            "SELECT id, title, body, created, meta FROM items WHERE status='active' AND created > ? AND kind NOT IN "
            "('procedure','task') AND source NOT IN ('home','calendar','ticktick','automations','scale','morning','patterns','habits','tidy','evening') "
            "AND source NOT LIKE 'pack:%' ORDER BY created DESC LIMIT 200", (time.time() - days * 86400,)).fetchall()
        n = 0
        for r in rows:
            meta = json.loads(r["meta"] or "{}")
            if meta.get("structure_by") or not structure.missed(meta, r["body"]):
                continue
            if n >= limit:
                break
            try:
                add = await structure.ask_model(model, safe_for(model, r["body"] or r["title"]), r["created"])
            except Exception as e:  # noqa: BLE001
                log.warning("structure %s: %s", r["id"], e)
                continue
            n += 1
            meta.update(add or {"structure_by": "model-none"})        # marked either way, so it is read once
            shelf_sql = ", shelf='profile'" if add.get("alias") else ""
            with self.store.lock:
                self.store.db.execute(f"UPDATE items SET meta=?{shelf_sql} WHERE id=?", (json.dumps(meta), r["id"]))
                self.store.db.commit()
        return n

    async def tick(self):
        now = datetime.now()
        # the window is 3 hours from the set time and may run past midnight (23:00 -> 02:00); a run belongs to the
        # day its window opened, so 23:10 and 00:30 are the same night
        since = (now.hour * 60 + now.minute - self.at[0] * 60 - self.at[1]) % 1440
        night = (now - timedelta(minutes=since)).date()
        # inside the window it runs once; if the model computer was asleep it is tried again every RETRY_MIN minutes,
        # and after the window the first time that computer is seen awake (until CATCH_UP_HOURS after it opened)
        if since >= self.CATCH_UP_HOURS * 60 or self.done_for == night:
            return
        if self.store.kv_get("overnight_done_for") == str(night):
            self.done_for = night       # a restart after tonight's run: don't run it again
            return
        if not self.enabled:
            if since < 180:
                self.done_for = night
                self.last = {"at": time.time(), "skipped": "overnight learning switched off"}
            return
        if since >= 180:
            name = self.pick_model()
            up = getattr(self.models, "up", None)
            if not name or up is None or up(name) is not True:
                return          # catch-up only once the computer is known to be awake
        tried = getattr(self, "_tried", None)
        if tried and tried[0] == night and time.time() - tried[1] < self.RETRY_MIN * 60:
            return
        self._tried = (night, time.time())
        try:
            res = await self.run()
            log.info("overnight: %s", res)
        except Exception:  # noqa: BLE001
            log.exception("overnight")
            res = None
        if res is not None and isinstance(res, dict) and "not reachable" in str(res.get("skipped") or ""):
            return              # tried again in RETRY_MIN minutes, or when the computer wakes
        self.done_for = night
        self.store.kv_set("overnight_done_for", str(night))


def synthesize_overnight_digest(store, *, filed_ids=(), mg_rep=None, cases_rep=None, concept_links=0,
                                projects=None, pantry=None, calendars=None, now=None):
    """Build a compact, strictly PII-masked cross-life digest at the end of an overnight run and save it to KV
    ('overnight_digest'). highlights are for the person (the morning summary shows one it hasn't said already);
    upkeep is what the memory did for itself (links made, patterns promoted, saved cases that drifted): kept for the
    panel and the log, never put on the phone."""
    from . import privacy
    now = float(now or (store.clock() if store is not None else time.time()))
    highlights, upkeep = [], []

    if isinstance(mg_rep, dict):
        promoted = int(mg_rep.get("promoted") or 0)
        links_added = int(mg_rep.get("links_added") or mg_rep.get("consolidated") or 0)
        if promoted > 0:
            upkeep.append(f"{promoted} learned household pattern{'s' if promoted != 1 else ''} promoted overnight")
        elif links_added > 0:
            upkeep.append(f"{links_added} new memory graph connection{'s' if links_added != 1 else ''} consolidated overnight")

    if int(concept_links or 0) >= 2:
        upkeep.append(f"{int(concept_links)} cross-note links connected related memories overnight")

    if isinstance(cases_rep, dict) and int(cases_rep.get("failed") or 0) > 0:
        f_n = int(cases_rep["failed"])
        c_n = int(cases_rep.get("checked") or f_n)
        upkeep.append(f"memory check: {f_n} of {c_n} saved correction case{'s' if c_n != 1 else ''} drifted")

    # 48h look-ahead overlap: busy day + expiring pantry item
    if calendars is not None and pantry is not None:
        try:
            d0 = datetime.fromtimestamp(now).date()
            busy = []
            for off in (0, 1):
                d = d0 + timedelta(days=off)
                evs = [e for e in (calendars.events_on(d) or []) if not (e.get("meta") or {}).get("all_day")]
                if len(evs) >= 3:
                    busy.append((d, len(evs)))
            exp = [i for i in (pantry.soon(2) or []) if 0 <= i.get("days_left", 99) <= 2]
            if busy and exp:
                item_s = ", ".join(privacy.mask_all(str(i["name"])) for i in exp[:2])
                day_lbl = "today" if busy[0][0] == d0 else "tomorrow"
                highlights.append(f"heavy schedule {day_lbl} ({busy[0][1]} events) with {item_s} expiring soon")
        except Exception:  # noqa: BLE001
            pass

    if projects is not None and hasattr(projects, "all") and len(highlights) < 3:
        try:
            stalled = []
            for p in projects.all():
                if str(p.get("status") or "active").lower() in ("done", "completed", "archived", "closed"):
                    continue
                if p.get("waiting") or p.get("open"):        # something in it is still undecided
                    pname = privacy.mask_all(str(p.get("name") or "")).strip()
                    if pname and not privacy.is_sensitive(pname):
                        stalled.append(pname[:40])
            if stalled:
                highlights.append("project waiting on a decision: " + ", ".join(stalled[:2]))
        except Exception:  # noqa: BLE001
            pass

    clean_hl = [privacy.mask_all(h)[:120] for h in highlights[:3] if h]
    digest = {
        "at": now,
        "highlights": clean_hl,
        "upkeep": [privacy.mask_all(h)[:120] for h in upkeep],
        "filed": len(filed_ids or ()),
        "concept_links": int(concept_links or 0),
    }
    if store is not None and hasattr(store, "kv_set"):
        try:
            store.kv_set("overnight_digest", digest)
        except Exception:  # noqa: BLE001
            pass
    return digest

