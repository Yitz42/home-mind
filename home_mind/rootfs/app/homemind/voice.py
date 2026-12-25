"""Home Mind as a voice assistant (design spec step 19): one turn of a conversation, streamed.

The bridge's conversation agent (bridge/home_mind_bridge/conversation.py) sends what was said to /api/converse and
streams what comes back into Home Assistant's chat log, so text-to-speech can start on the first sentence. Home
Assistant's own commands ("turn on the kitchen light", timers, shopping list) are tried first by the voice pipeline
when its "Prefer handling commands locally" setting is on; only what they don't match reaches Home Mind.

One turn, as events (one JSON object per line):
  {"type": "delta", "text": ...}   something to say: an acknowledgement, then the answer one sentence at a time
  {"type": "done", "answer": ..., "continue": bool, ...}   the whole answer; continue = keep listening (a question
                                                          was asked: "Say yes to go ahead", the check-in)

Timing: if nothing is ready after ACK_SECONDS (1.5 s), a short acknowledgement is said first ("One moment."), so the
person knows they were heard. Past 6 s the answer goes to the person's phone (App.answer's handoff), and without a
phone the voice deadline and its best-note fallback stand.

What it does with the words: a house command ("turn off the den lamp", "dim the hall to 30") goes to the planner and
its checks (App.do); anything else (a question, something to remember, "undo", "why...") to App.answer. A command
nothing on the control list fits falls through to the brain, which may still know the answer.
"""
import asyncio
import json
import re
import time

ACK_SECONDS = 1.5
ACKS = ("One moment.", "Let me check.", "Just a second.")
COMMAND = re.compile(r"^\s*(?:(?:hey|ok|okay)\s+\w+[,.]?\s+)?(?:please\s+|can you\s+|could you\s+|would you\s+)?"
                     r"(?:turn|switch|set|dim|brighten|open|close|shut|lock|unlock|start|stop|run|play|pause|resume|"
                     r"raise|lower|increase|decrease|activate|deactivate|toggle)\b", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])|\n+")
_ABBREV_END = re.compile(
    r"(?:(?i:\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|Ave|Blvd|Rd|Ln|Apt|No|vs|etc|eg|ie|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|"
    r"Mon|Tue|Tues|Wed|Thu|Thur|Thurs|Fri|Sat|Sun|Fig|Vol|Dept|Inc|Ltd|Corp|Co))|"
    r"\b[A-Z]\.[A-Z]|\b[A-Z])\.$",
)
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_BOLD = re.compile(r"\*\*([^*\n]+)\*\*|__([^_\n]+)__")
_MD_ITAL = re.compile(r"(?<!\w)\*([^*\n]+)\*(?!\w)|(?<!\w)_([^_\n]+)_(?!\w)")
_MD_CODE = re.compile(r"`([^`\n]+)`")
_MD_PREFIX = re.compile(r"^\s*(?:#{1,6}\s+|[-*•]\s+)", re.M)


def speakable(text):
    """Strip markdown syntax (bold, italic, inline code, links, bullet/heading prefixes) so TTS reads clean prose."""
    s = (text or "").strip()
    if not s:
        return ""
    s = _MD_LINK.sub(r"\1", s)
    s = _MD_BOLD.sub(lambda m: m.group(1) or m.group(2) or "", s)
    s = _MD_ITAL.sub(lambda m: m.group(1) or m.group(2) or "", s)
    s = _MD_CODE.sub(r"\1", s)
    s = _MD_PREFIX.sub("", s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _split_sentences(text):
    """Split text on sentence boundaries without breaking after honorifics, abbreviations, or initials
    (e.g. 'Dr. Weiss', 'St. Jude', 'No. 4', 'U.S. policy'). Preserves trailing whitespace for streaming buffers."""
    raw = _SENT.split(text or "")
    if len(raw) <= 1:
        return [p for p in raw if p]
    out = [raw[0]]
    for part in raw[1:]:
        if _ABBREV_END.search(out[-1].rstrip()):
            out[-1] = f"{out[-1]} {part}"
        else:
            out.append(part)
    return out


def sentences(text):
    """An answer cut at sentence ends, so speech can start on the first one."""
    return [speakable(p) for p in _split_sentences(text) if speakable(p)]


class SentenceStream:
    """Turns a stream of token deltas into complete, speakable sentences as soon as each finishes."""

    def __init__(self, emit, clean=None, hold_first_if=None):
        self.emit = emit
        self.clean = clean or speakable
        self.hold_first_if = hold_first_if
        self.buf = ""
        self.held = []
        self.emitted = []

    def _send(self, raw):
        s = speakable(self.clean(raw))
        if not s:
            return
        if not self.emitted and not self.held and self.hold_first_if and self.hold_first_if(s):
            self.held.append(s)
            return
        if self.held:
            for h in self.held:
                self.emitted.append(h)
                self.emit(h)
            self.held.clear()
        self.emitted.append(s)
        self.emit(s)

    def feed(self, chunk):
        if not chunk:
            return
        self.buf += chunk
        parts = _split_sentences(self.buf)
        if len(parts) <= 1:
            return
        for p in parts[:-1]:
            if p.strip():
                self._send(p)
        self.buf = parts[-1]

    def flush(self):
        for h in self.held:
            self.emitted.append(h)
            self.emit(h)
        self.held.clear()
        rem, self.buf = self.buf.strip(), ""
        if rem:
            s = self.clean(rem)
            if s:
                self.emitted.append(s)
                self.emit(s)


def said_for(r):
    """What to say back for a do() result."""
    if r.get("answer"):
        return r["answer"]
    from .housestate import _be
    if r.get("done"):
        d = r["done"]
        what = {"turn_on": "on", "turn_off": "off", "open_cover": "opening", "close_cover": "closing",
                "lock": "locked", "unlock": "unlocked", "set_percentage": f"at {d.get('data', {}).get('percentage')}%",
                "toggle": "switched"}.get((d.get("service") or ".").split(".", 1)[1], "done")
        if (d.get("service") or "") == "light.turn_on" and d.get("data", {}).get("brightness_pct"):
            what = f"at {d['data']['brightness_pct']}%"
        name = d.get("name") or d.get("entity_id") or ""
        if (d.get("service") or "").split(".")[0] in ("script", "scene"):
            return f"OK, starting {name}."
        return f"OK, the {name} {_be(name)} {what}."
    if r.get("error"):
        return "Sorry, I couldn't do that."
    return "OK."


def names_a_command(app, text):
    """A house command with no command verb at the front: "bedroom lights off", "make Cozmo say hello". Asked of the
    rule planner, which knows this house's names, rather than of a list of verbs."""
    home = getattr(app, "home", None)
    if (getattr(app, "opts", None) or {}).get("rule_planner", True) is False or not getattr(home, "catalog", None) \
            or not hasattr(home, "allowed"):
        return False
    from . import planner
    if planner.BARE.match(planner._clean(text)):
        return True
    from . import hearing
    if hearing.garbled(planner._clean(text), home.catalog, home.allowed):
        return True                 # "then on desk"
    if planner.VERB.match(planner._clean(text)) and hasattr(app, "_before_model") and app._before_model(text):
        return True                 # "make the lounge 70 degrees", "kill the pouch light": code can settle it
    if getattr(home, "voice_heater", False):
        from . import heat
        if heat.read(text, home):
            return True             # "heat to 70"
    return planner.explicit(text, planner.plan(text, home.catalog, home.allowed))


async def turn(app, body, scope="admin", on_sentence=None):
    """One turn: the result dict (what /api/converse finally says)."""
    text = (body.get("text") or "").strip()
    if not text:
        return {"answer": "Sorry, I didn't catch that.", "empty": True}
    st = getattr(getattr(app, "mind", None), "store", None)
    if st is not None:
        from .channels import guest_on
        if guest_on(st):
            # guest mode: microphones off and nothing kept; only the safety phrases are still answered
            from . import redflags
            flag = redflags.check(text)
            if flag:
                hook = getattr(app, "on_red_flag", None)
                if hook:
                    try:
                        await hook(flag, text, None, body.get("conversation_id"), "voice")
                    except Exception:  # noqa: BLE001
                        pass
                return {"answer": flag.reply, "red_flag": flag.kind}
            return {"answer": "Guest mode is on, so I'm not listening right now.", "guest": True}
    cid = body.get("conversation_id")
    fe = body.get("front_end") or "assist"
    b = {"question": text, "conversation_id": cid, "voice": True, "front_end": fe, "t_start": time.monotonic(),
         "user": body.get("user_id") or body.get("user"), "device_id": body.get("device_id"),
         "area": body.get("area")}
    modes = getattr(app, "modes", None)
    if modes is not None:
        # who writes the answer, by model mode (private: the local model or the notes alone, never the cloud)
        b["model"] = modes.answer_model(None)
        b["mode_model"] = True          # chosen by the mode, not by hand: connected answers still apply
        if modes.mode(None) == "private":
            b["fallback"] = False
    from .tokens import allows
    from .frontends import other_assistant
    oa = other_assistant(body, getattr(app, "opts", None) or {})
    if oa:
        from . import redflags
        if redflags.check(text):
            return await app.answer(b, scope)        # safety goes to the phone, never this speaker (App.answer)
        fe = f"other:{oa['name']}"
        b["front_end"] = body.get("front_end") or fe
    elif on_sentence is not None:
        b["on_sentence"] = on_sentence
    from .ask_actions import claims_command
    from .autodraft import automation_request
    if not automation_request(text) and not claims_command(text) and allows(scope, "admin") and \
            (COMMAND.match(text) or names_a_command(app, text)):
        if oa:
            from .frontends import assistants_off
            if assistants_off(app.mind.store):
                return {"answer": f"{oa['name']} is turned off for Home Mind.", "other": oa["name"]}
        from .speakers import VIEWER as _VW
        who = None
        if hasattr(app, "speaker_for"):
            try:
                who, _how = app.speaker_for(body)
            except Exception:  # noqa: BLE001
                who = None
        tv = _VW.set(who)         # who asked goes with the command: the phone prompt names them (red-team)
        try:
            r = await app.do(text, source=fe, conversation_id=cid, deadline=app.mind.VOICE_SECONDS)
        finally:
            _VW.reset(tv)
        nothing_fits = (r.get("error") == "nothing on the control list fits")
        if not nothing_fits:
            return dict(r, answer=said_for(r), via="do",
                        **({"continue": True} if r.get("confirm_needed") or r.get("open_question") else {}))
    r = await app.answer(b, scope)
    cont = bool(r.get("confirm_needed") or r.get("open_question") or r.get("checkin_asked"))
    return dict(r, via=r.get("via") or "ask", **({"continue": True} if cont else {}))


async def converse(app, body, scope="admin", ack_seconds=ACK_SECONDS):
    """The turn as events (an async generator), streaming sentences live as the model writes them, with a short
    acknowledgement on a voice satellite if nothing is ready within ack_seconds."""
    t0 = time.monotonic()
    q = asyncio.Queue()
    emitted = []

    def push(s):
        if s:
            emitted.append(s)
            q.put_nowait(s)

    work = asyncio.ensure_future(turn(app, body, scope, on_sentence=push))
    # only a voice device (a satellite) needs "One moment." to fill the silence; in the app's chat window the
    # acknowledgement just runs into the answer ("Let me check. I don't have...")
    # the phone app's Assist sends a device_id as well, so a satellite_id (newer Home Assistant) decides when sent
    spoken = bool(body.get("satellite_id")) if "satellite_id" in body else bool(body.get("device_id"))
    acked = None
    ack_at = t0 + ack_seconds
    while not work.done() or not q.empty():
        while not q.empty():
            yield {"type": "delta", "text": q.get_nowait()}
        if work.done():
            break
        get_task = asyncio.ensure_future(q.get())
        wait_for = None
        if spoken and acked is None and not emitted:
            wait_for = max(0.0, ack_at - time.monotonic())
        done, _ = await asyncio.wait({work, get_task}, timeout=wait_for, return_when=asyncio.FIRST_COMPLETED)
        if get_task in done:
            yield {"type": "delta", "text": get_task.result()}
        else:
            get_task.cancel()
            try:
                await get_task
            except asyncio.CancelledError:
                pass
            if not done and spoken and acked is None and not emitted:
                acked = ACKS[int(t0 * 10) % len(ACKS)]
                yield {"type": "delta", "text": acked, "ack": True}
    while not q.empty():
        yield {"type": "delta", "text": q.get_nowait()}
    try:
        r = await work
    except Exception as e:  # noqa: BLE001 - the person always hears something
        r = {"answer": "Sorry, something went wrong there.", "error": f"{type(e).__name__}: {e}"}
    ans = (r.get("answer") or "").strip()
    if emitted:
        # emit any trailing sentence appended after streaming (such as the daily check-in question)
        spoken_so_far = re.sub(r"\s+", " ", " ".join(emitted)).strip()
        ans_norm = re.sub(r"\s+", " ", speakable(ans)).strip()
        if ans_norm.startswith(spoken_so_far):
            tail = ans_norm[len(spoken_so_far):].strip()
            for s in sentences(tail):
                yield {"type": "delta", "text": s}
    else:
        for s in sentences(ans):
            yield {"type": "delta", "text": s}
    keep = {k: r[k] for k in ("via", "red_flag", "checkin", "checkin_asked", "approval_sent", "confirm_needed",
                              "handoff", "private", "undo", "why", "error") if k in r}
    yield {"type": "done", "answer": ans, "continue": bool(r.get("continue")),
           "acked": acked, "ms": round((time.monotonic() - t0) * 1000), **keep}


def ndjson(event):
    return (json.dumps(event, default=str) + "\n").encode()
