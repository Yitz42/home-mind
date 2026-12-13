"""The persona: who answers, and how. Jeeves by default: an English butler, composed, precise, dry.

Every answer gets an emotion marker chosen from what actually happened (a new best is `proud`, an unlocked door at
night is `alert`, "that's wrong" is `corrected`, a tired day makes most things `sympathetic`), then the persona's
voice for that emotion is applied. Today that's done with rules (a short opener or closing remark, a few word
swaps); a trained style model can take over later through the same `style()` step and the same check.

The check is the point: styling may add words but never change a fact. Every number, every "not"/"no"/"never" and
every "Say yes" in the plain answer must still be there, and the styled answer can't run long. If the check fails,
the plain answer is used. Facts come from code and notes; the persona only adds manner.

Markers go out with the answer (`emotion`, `plain`) and, for voices that read SSML, as `ssml` with the pace, pitch
and pauses for that emotion. (Google's named emotion styles only exist on two American voices, so a British butler
uses plain SSML prosody instead.)
"""
import hashlib
import re
import time
from datetime import datetime
from xml.sax.saxutils import escape

KV = "persona"
DEFAULT = {"enabled": True, "name": "Jeeves", "address": "name", "wit": "normal", "ssml": False}
ADDRESS = ("name", "sir", "madam", "none")
WIT = ("off", "low", "normal")

EMOTIONS = {
    "neutral": {"when": "an ordinary answer", "how": "composed and precise; the answer first, no remark"},
    "pleased": {"when": "a goal met, a good night, things in order", "how": "quiet approval"},
    "proud": {"when": "a new best, a streak, a milestone", "how": "congratulations, formally offered"},
    "amused": {"when": "the same question again, a small absurdity", "how": "mild irony, straight face"},
    "disapproving": {"when": "something neglected or overdue", "how": "'if I may say so'; the facts left to speak"},
    "concerned": {"when": "poor sleep, a stall, a run of missed targets", "how": "softer; offers help"},
    "sympathetic": {"when": "a tired day, bad news", "how": "gentle and brief; no wit"},
    "apologetic": {"when": "he doesn't know, or something failed", "how": "owns it plainly"},
    "corrected": {"when": "right after 'that's wrong'", "how": "gracious, brisk, fixed"},
    "alert": {"when": "locks, alarms, anything needing a yes", "how": "formal, short, action first; no wit"},
    "relieved": {"when": "a problem resolved, a door locked", "how": "understated thanks"},
    "warm": {"when": "evenings, weekends, good night", "how": "a little more personal, still composed"},
}

# what each emotion adds (rules; a trained style model replaces these later). {who} is the person's name or "sir".
CLOSERS = {
    "pleased": ["Most satisfactory.", "Very satisfactory.", "Most gratifying."],
    "proud": ["My congratulations{, who}.", "Well done{, who}. My congratulations."],
    "amused": ["Unchanged since you last asked, I might add.", "As before, I might add."],
    "disapproving": ["Somewhat overdue, if I may say so.", "One hesitates to call it neglected, but one does hesitate."],
    "concerned": ["Do look after yourself{, who}.", "Might I suggest taking it easy?"],
    "concerned_sleep": ["Might I suggest an early night?", "An early night might not go amiss."],
    "sympathetic": ["Do take it gently today.", "Do take it gently where you can."],
    "relieved": ["Thank you.", "Most reassuring."],
    "warm": ["Good night{, who}.", "Do enjoy the evening{, who}."],
}
OPENERS = {
    "corrected": ["Quite right, my mistake. ", "My mistake, quite right. "],
    "apologetic": ["I'm afraid ", "I'm afraid "],
}
SWAPS = [(re.compile(r"^Logged:\s*"), "Noted: "), (re.compile(r"^Fixed:\s*"), "Corrected: "),
         (re.compile(r"^Done:\s*"), "Very good. Done: "), (re.compile(r"^Removed that\b"), "Very good. I've removed that")]

UNKNOWN = re.compile(r"\b(?:i don'?t know|i do not know|no record|couldn'?t find|could not find|don'?t have (?:any\w*|an?)\b|"
                     r"nothing (?:about|on|saved)|no notes?\b|not sure|i'?m not certain|isn'?t in (?:my|the) )", re.I)
OVERDUE = re.compile(r"\b(?:changed|replaced|cleaned|serviced|checked|descaled|flushed|charged|watered)\b.{0,60}?"
                     r"\b(\d{2,4})\s+days?\s+ago\b", re.I)
STATE_ALERT = re.compile(r"^(?:the\s+)?[\w' -]{2,40}\s+(?:is|are)\s+(?:not locked|unlocked|open|left open|not armed|disarmed)\b",
                         re.I)
NEG = re.compile(r"\b(?:not|no|never|none|nothing|nobody|nowhere|neither|nor|without)\b|n't\b", re.I)
NUM = re.compile(r"\d+(?:[.:]\d+)?")

PROSODY = {   # pace and pitch for SSML voices; the butler's range is narrow on purpose
    "neutral": ("95%", "-1st"), "pleased": ("95%", "+0st"), "proud": ("95%", "+1st"), "amused": ("92%", "-1st"),
    "disapproving": ("90%", "-2st"), "concerned": ("88%", "-2st"), "sympathetic": ("85%", "-2st"),
    "apologetic": ("90%", "-2st"), "corrected": ("100%", "+0st"), "alert": ("105%", "+0st"),
    "relieved": ("92%", "+0st"), "warm": ("90%", "+0st"),
}


def _pick(options, key):
    h = int(hashlib.sha1(key.encode()).hexdigest(), 16)
    return options[h % len(options)]


def _lower_first(s):
    if not s or s.startswith("I ") or s.startswith("I'") or re.match(r"^[A-Z]{2,}", s):
        return s
    # keep a proper name ("Dana's", "Home Mind"): only lower a word that's normally lower case
    w = s.split(" ", 1)[0]
    if w.lower() in {"the", "there", "there's", "nothing", "no", "your", "that", "this", "it", "it's", "i", "a",
                     "an", "none", "my"}:
        return s[0].lower() + s[1:]
    return s


# stock pleasantries and guesses at feelings a small model reaches for: time-wasting, sometimes untrue (live tests)
FILLER = re.compile(r"\b(?:I trust|I hope (?:this|that|you)|hope (?:this|that) helps|(?:is|be|was) (?:useful|helpful)|"
                    r"let me know|happy to help|glad to (?:help|assist)|sorry to hear|feel free|don'?t hesitate|"
                    r"(?:an?|this|the) (?:scheduling )?oversight|rest assured|I am at your service|at your disposal|"
                    r"anything else I can (?:help|assist)|any other questions|would you like (?:to know more|me to (?:help|assist)))\b",
                    re.I)

# robotic/sycophantic openers and copied few-shot prefixes a small model leaks at the start of an answer
_OPEN_FILLER = re.compile(
    r"^(?:(?:A|Answer):\s+|"
    r"(?:Sure|Certainly|Of course|Absolutely|Great question|Good question)[,!.]\s+|"
    r"(?:Based on|According to|From) (?:the )?(?:provided |given )?(?:context|information|text|passages?)[,:]?\s+)",
    re.I,
)


# a small model saying its instructions out loud: "The next relevant fact you might need is that it was…" (watch, 0.75.9)
META_LEADIN = re.compile(
    r"(?:(?<=^)|(?<=[.!?]\s))(?:The |A |One )?(?:(?:next|other|more|another|additional|relevant|useful|related) )+"
    r"(?:fact|detail|piece of information)s?(?: (?:that )?you (?:might|may|could|would|will) (?:need|want|like|find useful)"
    r"(?: to know)?)?(?: (?:is|would be)(?: that)?[:,]?|:)\s+|"
    r"(?:(?<=^)|(?<=[.!?]\s))(?:You (?:might|may) (?:also )?(?:want|like|need) to know(?: that)?|It(?:'s| is) (?:also )?worth "
    r"(?:noting|mentioning)(?: that)?|Additionally|Furthermore|As a (?:helpful )?next step|Also of note)[:,]?\s+", re.I)


def strip_filler(text):
    """A closing sentence that's only a pleasantry ("I trust this is useful.") is dropped from an answer, robotic
    openers ("Sure! ", "Answer: ", "Based on the provided information, ") are removed, and a sentence that announces
    itself ("The next relevant fact you might need is that …") just says it."""
    text = (text or "").strip()
    while True:
        nxt = _OPEN_FILLER.sub("", text, count=1).strip()
        if not nxt or nxt == text:
            break
        text = nxt
    text = META_LEADIN.sub(lambda m: "", text)
    text = re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)
    parts = re.split(r"(?<=[.!?])\s+", text)
    while len(parts) > 1 and FILLER.search(parts[-1]) and len(parts[-1]) < 110 and not NUM.search(parts[-1]):
        parts.pop()
    return " ".join(parts)


# a small model's tells that the rewording step is worth its second call: no contractions, form-like phrasing
STIFF = re.compile(r"\b(?:I am|I do not|do not|does not|did not|is not|are not|cannot|I have no|there is no|it is|"
                   r"regarding|pertaining|in the notes|according to the notes|is scheduled for|please be advised)\b", re.I)


def reads_stiff(text):
    return bool(STIFF.search(text or ""))


def clean_sentence(s):
    """One streamed sentence, as strip_filler would leave it: an announced extra just said; a bare pleasantry gone."""
    s = (s or "").strip()
    while True:
        nxt = _OPEN_FILLER.sub("", s, count=1).strip()
        if not nxt or nxt == s:
            break
        s = nxt
    s = META_LEADIN.sub("", s)
    s = s[:1].upper() + s[1:]
    return "" if FILLER.search(s) and len(s) < 110 and not NUM.search(s) else s


def check(plain, styled, limit=2.0, strict=False):
    """Styling may add words, never change facts. Same numbers (at least as many of each), same negations, the same
    'Say yes', not much longer. Returns (ok, reason)."""
    from collections import Counter
    norm_num = lambda s: re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)
    a, b = Counter(NUM.findall(norm_num(plain))), Counter(NUM.findall(norm_num(styled)))
    lost = [n for n, c in a.items() if b[n] < c]
    if lost:
        return False, f"a number changed or went missing: {', '.join(lost)}"
    if len(NEG.findall(styled)) < len(NEG.findall(plain)):
        return False, "a 'not' went missing"
    if "Say yes" in plain and "Say yes" not in styled:
        return False, "the 'Say yes' check went missing"
    if len(styled) > limit * len(plain) + 60:
        return False, "too long"
    if strict:      # a model's rewrite: no number the plain answer didn't have (that would be a new fact)
        new = [n for n, c in b.items() if a[n] < c]
        if new:
            return False, f"a number was added: {', '.join(new)}"
        src = re.search(r"\baccording to [A-Z][\w ]{2,40}|\b(?:USDA|Wikipedia|Wikivoyage|OpenStreetMap)\b", plain)
        if src and src.group(0) not in styled:
            return False, "the source went missing"
        # the answer stays first: the first number of the plain answer's first sentence opens the rewrite too
        first_p = norm_num(re.split(r"(?<=[.!?])\s+", plain.strip())[0])
        first_s = norm_num(re.split(r"(?<=[.!?])\s+", styled.strip())[0])
        n1 = NUM.search(first_p)
        if n1 and n1.group(0) not in NUM.findall(first_s):
            return False, "the answer moved out of first place"
    return True, ""


YOUR_DAY = re.compile(r"\b(?:my|mine|me|myself|our|i|i'?m|i'?ve|we|today|tonight|tomorrow|this (?:morning|afternoon|"
                      r"evening|week)|schedule|calendar|sleep|slept|tired)\b", re.I)


def pick_emotion(result, question="", tired=False, repeat=False, kind="ask", now=None):
    """The emotion for an answer, from what happened: the answer's own result, the day, a repeated question."""
    ans = (result or {}).get("answer") or ""
    if "Say yes" in ans or (result or {}).get("pending"):
        return "alert"
    if (result or {}).get("fixed") or (result or {}).get("unlogged"):
        return "corrected"
    if kind == "do" and re.search(r"\block(?:ed)?\b", ans, re.I) and re.match(r"^Done\b", ans) and \
            re.search(r"\b(?:lock|arm)\b", question or "", re.I):
        return "relieved"
    if STATE_ALERT.match(ans):
        return "alert"
    if "workout" in (result or {}) and "new best" in ans:
        return "proud"
    if tired and (kind != "ask" or YOUR_DAY.search(question or "") or
                  re.search(r"\b(?:your?|today|tonight|tomorrow)\b", ans, re.I)):
        return "sympathetic"        # a remark about a rough day belongs on their day, not on "the capital of Australia"
    s = (result or {}).get("sleep")
    if isinstance(s, dict) and isinstance(s.get("hours"), (int, float)):
        return "pleased" if s["hours"] >= 7 else "concerned" if s["hours"] < 5.5 else "neutral"
    if repeat:
        return "amused"
    m = OVERDUE.search(ans)
    if m and int(m.group(1)) >= 30:
        return "disapproving"
    if UNKNOWN.search(ans) or (kind == "ask" and not (result or {}).get("hits") and (result or {}).get("model") and
                               re.search(r"\b(?:don'?t|not|no)\b", ans, re.I) and len(ans) < 160):
        return "apologetic"
    return "neutral"


TEXT_CUES = [     # the words that give an emotion away (the same list the voice bridge uses)
    ("alert", r"\bSay yes\b|\bI regret to say\b|\b(?:is|are) (?:not locked|unlocked|left open)\b|\balarm\b.*\b(?:trigger|going off)"),
    ("corrected", r"\b(?:quite right, my mistake|my mistake, quite right|my mistake)\b"),
    ("proud", r"\bmy congratulations\b|\bwell done\b|\ba new best\b"),
    ("apologetic", r"\bI'?m afraid\b|\bmy apologies\b|\bI'?m sorry\b"),
    ("sympathetic", r"\btake it gently\b|\btake it easy\b"),
    ("concerned", r"\bearly night\b|\blook after yourself\b"),
    ("disapproving", r"\bif I may say so\b|\bone hesitates\b|\bsomewhat overdue\b"),
    ("amused", r"\bI might add\b"),
    ("pleased", r"\bmost satisfactory\b|\bvery satisfactory\b|\bmost gratifying\b"),
    ("relieved", r"\bmost reassuring\b"),
    ("warm", r"\bgood night\b|\benjoy the evening\b"),
]
_TEXT_CUES = [(e, re.compile(rx, re.I)) for e, rx in TEXT_CUES]


def emotion_of_text(text):
    for emo, rx in _TEXT_CUES:
        if rx.search(text or ""):
            return emo
    return "neutral"


class Persona:
    def __init__(self, store):
        self.store = store
        self._recent = {}

    def _key(self, text):
        return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()[:300]

    def emotion_for(self, text):
        """The emotion of something about to be spoken: the marker Home Mind gave that answer (the voice agent
        may repeat it word for word, or quote part of it), else read from the words. For a voice bridge."""
        k = self._key(text)
        said = self.__dict__.setdefault("_said", {})
        if k in said:
            return said[k], "answer"
        for ans, emo in reversed(list(said.items())):
            if k and len(k) >= 20 and (k in ans or ans in k):
                return emo, "answer"
        return emotion_of_text(text), "words"

    PER_PERSON = ("enabled", "address", "wit")      # the butler's name and SSML are the house's; these are each person's

    def settings(self, who=None):
        s = dict(DEFAULT)
        s.update({k: v for k, v in (self.store.kv_get(KV) or {}).items() if k in DEFAULT})
        if who:
            own = (self.store.kv_get(KV + "_people") or {}).get(str(who).lower()) or {}
            s.update({k: v for k, v in own.items() if k in self.PER_PERSON})
        return s

    def people(self):
        return self.store.kv_get(KV + "_people") or {}

    def set(self, new, person=None):
        if not isinstance(new, dict):
            raise ValueError("settings must be an object")
        if person:
            p = str(person).strip().lower()
            if not p or len(p) > 60:
                raise ValueError("person is a name")
            extra = set(new) - set(self.PER_PERSON)
            if extra:
                raise ValueError(f"per person only {', '.join(self.PER_PERSON)} can be set (not {', '.join(sorted(extra))})")
            self._check(new)
            allp = self.people()
            own = {k: v for k, v in dict(allp.get(p) or {}, **new).items() if v is not None}
            if own:
                allp[p] = own
            else:
                allp.pop(p, None)
            self.store.kv_set(KV + "_people", allp)
            return self.settings(p)
        cur = self.settings()
        self._check(new)
        cur.update(new)
        self.store.kv_set(KV, {k: v for k, v in cur.items() if k in DEFAULT})
        return cur

    def _check(self, new):
        for k, v in new.items():
            if v is None and k in self.PER_PERSON:
                continue                     # per person: back to the house's setting
            if k not in DEFAULT:
                raise ValueError(f"unknown setting {k} (known: {', '.join(DEFAULT)})")
            if k in ("enabled", "ssml"):
                if not isinstance(v, bool):
                    raise ValueError(f"{k} is true or false")
            elif k == "name":
                v = str(v or "").strip()
                if not 1 <= len(v) <= 40:
                    raise ValueError("name is 1-40 characters")
                new[k] = v
            elif k == "address" and v not in ADDRESS:
                raise ValueError(f"address is one of {', '.join(ADDRESS)}")
            elif k == "wit" and v not in WIT:
                raise ValueError(f"wit is one of {', '.join(WIT)}")

    def repeat(self, who, question):
        """The same question from the same person within 10 minutes."""
        import time
        q = re.sub(r"\W+", " ", (question or "").lower()).strip()
        if not q:
            return False
        k = who or "_"
        last = self._recent.get(k)
        now = time.time()
        self._recent[k] = (q, now)
        if len(self._recent) > 200:
            self._recent.pop(next(iter(self._recent)))
        return bool(last and last[0] == q and now - last[1] < 600)

    def style(self, plain, emotion="neutral", who=None, voice=False, key=None, voiced=False):
        """The answer in the persona's voice for this emotion. Returns (styled, applied); the plain answer when the
        persona is off, the answer is long or structured, or the check fails."""
        s = self.settings(who)
        if not s["enabled"] or not plain or not plain.strip():
            return plain, False
        p = plain.strip()
        if "\n" in p or len(p) > 600 or p.startswith(("{", "[", "|", "#", "-", "*")):
            return plain, False          # lists, tables and long answers stay as they are
        key = key or p
        out = p
        for rx, rep in SWAPS:
            if emotion not in ("alert",):
                out = rx.sub(rep, out, count=1)
        if emotion == "corrected" and out.startswith(("Corrected:", "Very good. I've removed")):
            out = _pick(OPENERS["corrected"], key) + out
        elif emotion == "apologetic" and not re.match(r"^(?:I'?m afraid|Sorry|Apologies)", out, re.I):
            out = OPENERS["apologetic"][0] + _lower_first(out)
        elif emotion == "alert" and STATE_ALERT.match(out):
            out = "I regret to say " + _lower_first(out)
        wit = s["wit"]
        closer = None
        if wit != "off" and emotion in CLOSERS or emotion in ("sympathetic", "concerned", "proud") and wit == "off":
            opts = CLOSERS["concerned_sleep"] if emotion == "concerned" and re.search(r"\bsleep|slept|hours? of\b",
                                                                                        p, re.I) else CLOSERS.get(emotion)
            if opts and not (wit == "low" and emotion in ("amused", "disapproving")):
                closer = _pick(opts, key)
        if closer and voiced and emotion not in ("proud", "concerned", "sympathetic"):
            closer = None       # the model already spoke as the butler: no second remark on top of its own
        if closer and (out.rstrip().endswith("?") or emotion in self.MOOD and self._closed_lately(who, emotion)):
            closer = None       # not on a question back; a remark about how the person is doing (not about the news
            #                     in this answer) at most once in CLOSER_GAP per person
        if closer:
            name = who if s["address"] == "name" and who else {"sir": "sir", "madam": "madam"}.get(s["address"])
            closer = re.sub(r"\{, who\}", f", {name}" if name else "", closer)
            if voice:                       # spoken: the remark stays short
                closer = closer.split(". ")[0].rstrip(".") + "."
            out = out.rstrip()
            out = (out if out.endswith((".", "!", "?")) else out + ".") + " " + closer
        ok, why = check(p, out)
        if not ok:
            return plain, False
        if closer:
            self.__dict__.setdefault("_closed", {})[(str(who or "").lower(), emotion)] = time.time()
        return out, out != p

    MOOD = ("sympathetic", "concerned")     # remarks about the person's day, not this answer's news
    CLOSER_GAP = 3 * 3600      # "Do take it gently today" once in a while is kind; on every answer it's a tic

    def _closed_lately(self, who, emotion):
        t = self.__dict__.get("_closed", {}).get((str(who or "").lower(), emotion))
        return t is not None and time.time() - t < self.CLOSER_GAP

    def frame(self, text, kind, who=None, tired=False, now=None):
        """A brief in the persona's voice: his opening and closing lines around the facts, which stay as they are
        (lists are never reworded). kind: morning or evening."""
        s = self.settings(who)
        if not s["enabled"] or not (text or "").strip():
            return text
        now = now or datetime.now()
        name = who if s["address"] == "name" and who else {"sir": "sir", "madam": "madam"}.get(s["address"])
        to = f", {name}" if name else ""
        if kind == "morning":
            opening = f"Good morning{to}."
            if tired:
                closing = "Do take it gently today."
            elif now.weekday() >= 5:
                closing = "Do enjoy the weekend."
            else:
                closing = _pick(["I trust the day goes smoothly.", "I shall keep an eye on things."], text)
        else:
            opening = f"Good evening{to}."
            closing = f"Good night{to}." if s["wit"] != "off" else "Good night."
        return f"{opening}\n{text.strip()}\n{closing}"

    def ssml(self, text, emotion="neutral"):
        """SSML for voices that read it: the emotion's pace and pitch, and a short pause before the closing remark."""
        rate, pitch = PROSODY.get(emotion, PROSODY["neutral"])
        parts = re.split(r"(?<=[.?!])\s+", text.strip())
        body = escape(parts[0]) + "".join(f'<break time="{350 if i == len(parts) - 1 else 200}ms"/>{escape(x)}'
                                          for i, x in enumerate(parts[1:], 1))
        return f'<speak><prosody rate="{rate}" pitch="{pitch}">{body}</prosody></speak>'

    def styleable(self, plain):
        p = (plain or "").strip()
        return bool(p) and "\n" not in p and len(p) <= 600 and not p.startswith(("{", "[", "|", "#", "-", "*")) \
            and "Say yes" not in p           # a safety question is said word for word

    STYLE_TEMP = 0.65       # the facts were fixed at low temperature; the wording can loosen (check() guards them)
    MODEL_SYSTEM = ("Reword the plain answer in your own voice. Keep every number, date, name and 'not' exactly; add "
                    "no facts, advice or questions that aren't in it. Use contractions (I'm, it's, you've). Most "
                    "answers need no remark at all: just reword, and shorter is better. Only for the emotions "
                    "[proud], [disapproving], [concerned] and [apologetic] may you add a few words of remark. Never "
                    "say 'I trust', 'I hope', 'useful', 'let me know', 'happy to', 'sorry to hear', and never guess "
                    "how the person feels or why something happened. Reply with the reworded answer only.")

    async def style_model(self, model, plain, emotion, who=None, voice=False, timeout=4.0):
        """The answer reworded by a model (a small one on a GPU computer will do), or None when it's slow, off, or
        changed a fact; then the rules style it instead."""
        import asyncio
        if not self.settings(who)["enabled"] or not self.styleable(plain):
            return None
        if emotion in self.MOOD or emotion in ("warm", "amused", "relieved"):
            emotion = "neutral"     # the person's day, not this answer's news: the rules say that, at most now and then
        shots = "\n".join(f"[{e}] {plain}\n=> {styled}" for e, plain, styled in self.STYLE_SHOTS)
        name = who if self.settings(who)["address"] == "name" and who else ""
        system = self.prompt() + "\n\n" + self.MODEL_SYSTEM + ("\nThe person is " + name + "." if name else "") + \
            ("\nThis is spoken: one or two short sentences." if voice else "") + "\n\nExamples:\n" + shots
        try:
            r = await asyncio.wait_for(model.chat(system, [{"role": "user", "content": f"[{emotion}] {plain.strip()}"}],
                                                  max_tokens=160, temperature=self.STYLE_TEMP), timeout)
        except Exception:  # noqa: BLE001
            return None
        out = (r.get("text") or "").strip().strip('"').strip()
        out = re.sub(r"^(?:=>|\[\w+\])\s*", "", out).splitlines()[0].strip() if out else ""
        ok, _ = check(plain.strip(), out, strict=True) if out else (False, "")
        if ok and (FILLER.search(out) and not FILLER.search(plain) or len(out) > len(plain.strip()) + 60):
            ok = False      # a stock pleasantry, or padding: the plain answer (styled by the rules) instead
        return out if ok and out != plain.strip() else None

    def apply(self, result, question="", who=None, voice=False, tired=False, kind="ask"):
        """Mark an answer with its emotion and style it (rules). Adds emotion, plain (and ssml when on)."""
        if not isinstance(result, dict) or not isinstance(result.get("answer"), str) or result.get("error"):
            return result
        emotion = self.emotion(result, question, who, tired, kind)
        return self.finish(result, emotion, voice, who, None)

    def emotion(self, result, question="", who=None, tired=False, kind="ask"):
        return pick_emotion(result, question, tired=tired, repeat=self.repeat(who, question) if kind == "ask"
                            else False, kind=kind)

    def finish(self, result, emotion, voice=False, who=None, styled_by_model=None):
        """The styled answer (a model's when it passed the check, else the rules') and its markers."""
        s = self.settings(who)
        if isinstance(result.get("answer"), str) and "\n" not in result["answer"]:
            result["answer"] = strip_filler(result["answer"])
        if styled_by_model:
            styled, applied = styled_by_model, True
            result["styled_by"] = "model"
        else:
            styled, applied = self.style(result["answer"], emotion, who=who, voice=voice,
                                         voiced=bool(result.get("voiced")))
        result["emotion"] = emotion
        said = self.__dict__.setdefault("_said", {})
        said[self._key(styled if applied else result["answer"])] = emotion
        if len(said) > 300:
            said.pop(next(iter(said)))
        if applied:
            result["plain"] = result["answer"]
            result["answer"] = styled
        if s["ssml"]:
            result["ssml"] = self.ssml(result["answer"], emotion)
        result["persona"] = s["name"] if s["enabled"] else None
        return result

    def prompt(self):
        """Instructions for a voice agent's own model (Home Assistant's conversation agent), so its words match."""
        s = self.settings()
        addr = {"name": "the person's name when you know it", "sir": "'sir'", "madam": "'madam'",
                "none": "no form of address"}[s["address"]]
        wit = {"off": "no remarks", "low": "a rare understated remark",
               "normal": "one dry, understated remark when the news is good or neutral"}[s["wit"]]
        return (f"You are {s['name']}, an English butler: composed, precise, courteous and quietly dry. Lead with the "
                f"answer in short complete sentences; then, at most, {wit}. Use {addr}. Understate ('somewhat overdue', "
                "'a touch short'); show feeling with restraint: congratulations for a new best, 'I'm afraid' when you "
                "don't know, 'quite right, my mistake' when corrected, gentle and brief on a tired day, formal and "
                "short for locks and alarms. Never joke about health or safety, never use emoji, exclamation marks "
                "or slang. Keep every number, date, name and 'not' exactly as given; add no facts. If Home Mind's "
                "answer has an 'emotion' field, speak in that emotion.")

    CORPUS = {   # plain answers like Home Mind's, per emotion, for a style model's practice set ({n}, {m}: numbers)
        "neutral": [
            "Done: {room} lights off.", "The {thing} is in the {place}.", "{room} is at {t} degrees.",
            "Your next appointment is on {day} at {time}.", "The wifi password is on the note in the {place}.",
            "The gate code is {code}.", "Trash and recycling go out on {day} night.",
            "The {room} thermostat is set to {t} degrees.", "You have {n} items on the grocery list.",
            "The {thing} manual is filed under house/appliances.",
        ],
        "pleased": [
            "Logged: {h} hours of sleep {day} night.", "Protein today: {p} of {pt} g. Target met.",
            "Weight: {w} lb, down {d} lb this week; on track for {g} lb.",
            "Readiness {r} today, up from last week.", "Logged: {mi} miles walked today, goal reached.",
            "All {n} tasks due today are done.",
        ],
        "proud": [
            "Logged: squat 3×5 at {lift} lb — a new best.", "Logged: run {mi} miles in {min} min — a new best.",
            "{n} workouts this week, your goal met.", "Logged: bench press 3×5 at {lift} lb — a new best.",
            "Logged: {mi} miles in {min} min, fastest this month.", "Seven days straight meeting your sleep target.",
        ],
        "amused": [
            "The {thing} is in the {place}.", "The wifi password is on the note in the {place}.",
            "Trash goes out on {day}.", "You saved {n} separate notes about the {thing}.",
            "The {thing} is still in the {place}, right where you left it.",
            "Coffee beans are on the grocery list again.",
        ],
        "disapproving": [
            "The {thing} was last changed on {date}, {n} days ago.",
            "The {thing} was last cleaned on {date}, {n} days ago.", "In bed at {late} last night.",
            "The {thing} filter is {n} days past its usual schedule.",
            "You have {n} overdue tasks from {day}.", "Screen time ran past {late} again.",
        ],
        "concerned": [
            "Logged: {low} hours of sleep {day} night.", "Readiness {r} today, the lowest this week.",
            "Protein: {p} of {pt} g, about {short} g short.",
            "Only {low} hours of sleep on {day}, and {n} meetings today.",
            "Resting heart rate was {r} bpm, higher than usual.", "You have not logged water today.",
        ],
        "sympathetic": [
            "You have {n} meetings today, the first at {time}.", "Readiness {r} today.",
            "Rain from {time}, {pct}% chance.", "Your afternoon is booked from {time} onward.",
            "Only {low} hours of sleep before a {n}-meeting day.", "Traffic is heavy toward the office until {time}.",
        ],
        "apologetic": [
            "I don't have anything saved about the {thing}.", "I couldn't find a note about {topic}.",
            "No model answered, and nothing in memory matched.",
            "I don't know the code for the {place}; nothing in your notes mentions it.",
            "There is no record of {topic} in your notes.", "I don't have a note with that phone number.",
        ],
        "corrected": [
            "Fixed: {h} hours of sleep {day} night.", "Fixed: squat 3×5 at {lift} lb.",
            "Removed that workout log.", "Updated the {place} code to {code}.",
            "Marked that note as wrong and saved the correction.", "Corrected the {day} appointment to {time}.",
        ],
        "alert": [
            "The {door} is not locked.", "The {door} is open.", "The {door} is unlocked and it is {time}.",
            "The {door} has been open for {min} minutes.", "Warning: {room} temperature is {t} degrees.",
            "Say yes to confirm unlocking the {door}.",
        ],
        "relieved": [
            "Done: {door} locked.", "Done: {door} closed.",
            "The {door} is now locked and secure.", "All {n} doors are locked for the night.",
            "Done: {room} stove switch turned off.", "The {door} closed at {time}.",
        ],
        "warm": [
            "All doors are locked and tomorrow's calendar is clear.", "Lights are low and the {door} is locked.",
            "Everything is locked up; your first event tomorrow is at {time}.",
            "The house is quiet, {room} is at {t} degrees, and the {door} is locked.",
            "Good night; tomorrow looks clear until {time}.", "The {door} is locked and the lights are dimmed.",
        ],
    }
    FILL = {"room": ["kitchen", "living room", "bedroom", "office", "den", "porch", "basement"],
            "thing": ["drill", "spare key", "passport", "tape measure", "furnace filter", "water filter",
                      "smoke detector battery", "soldering iron", "tire gauge"],
            "place": ["garage", "kitchen drawer", "hall closet", "basement", "top shelf of the office", "mudroom"],
            "door": ["front door", "back door", "garage door", "side gate", "patio door"],
            "day": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "topic": ["the warranty", "the plumber's quote", "the car's last service", "the roof inspection"]}

    def corpus(self, n=600, seed=7):
        """Plain answers with an emotion each, for a teacher model to write the persona's versions of (the Colab
        notebook tools/train_jeeves_style.ipynb). Made up, so no personal data leaves the house."""
        import random
        rnd = random.Random(seed)
        keys = list(self.CORPUS)
        out, seen = [], set()
        for i in range(n * 3):
            if len(out) >= n:
                break
            emo = keys[i % len(keys)]
            tpl = rnd.choice(self.CORPUS[emo])
            vals = {k: rnd.choice(v) for k, v in self.FILL.items()}
            vals.update(t=rnd.randint(64, 76), time=f"{rnd.randint(7, 11)}:{rnd.choice(['00', '15', '30', '45'])} "
                        f"{rnd.choice(['AM', 'PM'])}", h=rnd.choice([7, 7.5, 8, 8.25]), low=rnd.choice([3.5, 4, 4.5, 5]),
                        p=rnd.randint(60, 140), pt=rnd.choice([120, 130, 140, 150]), short=rnd.randint(20, 60),
                        w=round(rnd.uniform(150, 220), 1), d=rnd.choice([0.6, 0.8, 1.0, 1.2]),
                        g=rnd.choice([160, 170, 175, 180]), lift=rnd.choice([135, 155, 185, 195, 205, 225]),
                        mi=rnd.choice([2, 3, 3.1, 4, 5]), min=rnd.randint(18, 50), n=rnd.randint(3, 120),
                        code=rnd.randint(1200, 9899),
                        date=f"{rnd.choice(['March', 'June', 'August', 'October'])} {rnd.randint(1, 28)}",
                        late=f"{rnd.choice(['12', '1'])}:{rnd.choice(['15', '30', '45'])} AM", r=rnd.randint(30, 85),
                        pct=rnd.choice([60, 70, 80, 90]))
            vals["g"] = int(vals["w"] - rnd.randint(5, 20))          # a goal below the current weight
            plain = tpl.format(**vals)
            plain = plain[0].upper() + plain[1:]
            if (plain, emo) in seen:
                continue
            seen.add((plain, emo))
            out.append({"plain": plain, "emotion": emo})
        return out

    # Pre-verified Jeeves (emotion, plain_template, styled_template) starter blueprints so persona training works
    # immediately with ZERO external API keys (and every generated pair is verified by Persona.check).
    STARTER_BLUEPRINTS = (
        ("neutral", "Done: {room} lights off.", "The {room} lights are off."),
        ("neutral", "The {thing} is in the {place}.", "In the {place}, where you keep the {thing}."),
        ("neutral", "{room} is at {t} degrees.", "The {room} sits at {t} degrees."),
        ("neutral", "Your next appointment is on {day} at {time}.", "Your next appointment is {day} at {time}."),
        ("neutral", "The gate code is {code}.", "The gate code is {code}."),
        ("neutral", "Trash and recycling go out on {day} night.", "Trash and recycling go out {day} evening."),
        ("pleased", "Logged: {h} hours of sleep {day} night.", "{h} hours on {day} night. A proper rest."),
        ("pleased", "Protein today: {p} of {pt} g. Target met.", "Protein stands at {p} of {pt} g. Target met."),
        ("pleased", "Weight: {w} lb, down {d} lb this week; on track for {g} lb.", "{w} lb, down {d} lb this week, and steady toward {g} lb."),
        ("pleased", "All {n} tasks due today are done.", "All {n} tasks for today are seen to. Nicely done."),
        ("proud", "Logged: squat 3x5 at {lift} lb — a new best.", "Squat, 3x5 at {lift} lb. A new best, and well earned."),
        ("proud", "Logged: run {mi} miles in {min} min — a new best.", "{mi} miles in {min} min. A new best, indeed."),
        ("proud", "{n} workouts this week, your goal met.", "{n} workouts this week, and your mark met. Well done."),
        ("proud", "Logged: bench press 3x5 at {lift} lb — a new best.", "Bench press, 3x5 at {lift} lb. A new best."),
        ("amused", "The {thing} is in the {place}.", "In the {place}, rather predictably, is the {thing}."),
        ("amused", "The wifi password is on the note in the {place}.", "On the note in the {place}, should the wifi password have slipped away again."),
        ("amused", "You saved {n} separate notes about the {thing}.", "There are {n} separate notes on the {thing}, should one prove insufficient."),
        ("disapproving", "The {thing} was last changed on {date}, {n} days ago.", "{date}, {n} days ago. Rather due, if I may say so."),
        ("disapproving", "The {thing} was last cleaned on {date}, {n} days ago.", "Last cleaned on {date}, {n} days ago. Somewhat overdue."),
        ("disapproving", "In bed at {late} last night.", "Not turned in until {late} last night, I notice."),
        ("disapproving", "You have {n} overdue tasks from {day}.", "{n} tasks from {day} remain overdue, I'm afraid."),
        ("concerned", "Logged: {low} hours of sleep {day} night.", "Only {low} hours on {day} night, I'm afraid. An early evening might be wise."),
        ("concerned", "Readiness {r} today, the lowest this week.", "Readiness is {r} today, the lowest this week. Perhaps take things gently."),
        ("concerned", "Protein: {p} of {pt} g, about {short} g short.", "Protein is {p} of {pt} g, a touch short by {short} g."),
        ("concerned", "You have not logged water today.", "You have not logged water today, if I might mention it."),
        ("sympathetic", "You have {n} meetings today, the first at {time}.", "{n} meetings today, starting at {time}. A full slate."),
        ("sympathetic", "Rain from {time}, {pct}% chance.", "Rain from {time} at {pct}%, I'm afraid. Worth taking a coat."),
        ("sympathetic", "Readiness {r} today.", "Readiness is {r} today. A quieter pace would not be amiss."),
        ("apologetic", "I don't have anything saved about the {thing}.", "I'm afraid I don't have anything saved about the {thing}."),
        ("apologetic", "I couldn't find a note about {topic}.", "I'm afraid I couldn't find a note about {topic}."),
        ("apologetic", "I don't know the code for the {place}; nothing in your notes mentions it.", "I'm afraid I don't know the code for the {place}; nothing in your notes mentions it."),
        ("apologetic", "There is no record of {topic} in your notes.", "I'm afraid there is no record of {topic} in your notes."),
        ("corrected", "Fixed: {h} hours of sleep {day} night.", "Quite right, my mistake. Corrected to {h} hours of sleep on {day} night."),
        ("corrected", "Fixed: squat 3x5 at {lift} lb.", "Quite right. Updated to squat 3x5 at {lift} lb."),
        ("corrected", "Updated the {place} code to {code}.", "Quite right. The {place} code is now updated to {code}."),
        ("corrected", "Removed that workout log.", "Quite right, my mistake. That workout log is removed."),
        ("alert", "The {door} is not locked.", "The {door} is not locked."),
        ("alert", "The {door} is open.", "The {door} is currently open."),
        ("alert", "The {door} is unlocked and it is {time}.", "The {door} is unlocked at {time}."),
        ("alert", "Say yes to confirm unlocking the {door}.", "Say yes to confirm unlocking the {door}."),
        ("relieved", "Done: {door} locked.", "The {door} is locked. Thank you."),
        ("relieved", "Done: {door} closed.", "The {door} is closed."),
        ("relieved", "All {n} doors are locked for the night.", "All {n} doors are locked and secure for the night."),
        ("warm", "All doors are locked and tomorrow's calendar is clear.", "All doors are locked and tomorrow is clear. Have a restful evening."),
        ("warm", "Lights are low and the {door} is locked.", "The lights are low and the {door} is locked. Good evening."),
        ("warm", "The house is quiet, {room} is at {t} degrees, and the {door} is locked.", "The house is settled, {room} is at {t} degrees, and the {door} is locked."),
    )

    def starter_pairs(self, n=180, seed=7):
        """Verified zero-PII (emotion, plain, styled) training pairs for Jeeves so persona LoRA training works
        out of the box with no external teacher API key. Every pair is verified by check()."""
        import random
        rnd = random.Random(seed)
        out, seen = [], set()
        for emo, plain, styled in self.STYLE_SHOTS:
            if check(plain, styled):
                seen.add((plain, emo))
                out.append({"emotion": emo, "plain": plain, "styled": styled})
        bps = list(self.STARTER_BLUEPRINTS)
        for i in range(max(n * 4, 400)):
            if len(out) >= n:
                break
            emo, ptpl, stpl = bps[i % len(bps)]
            vals = {k: rnd.choice(v) for k, v in self.FILL.items()}
            vals.update(
                t=rnd.randint(64, 76),
                time=f"{rnd.randint(7, 11)}:{rnd.choice(['00', '15', '30', '45'])} {rnd.choice(['AM', 'PM'])}",
                h=rnd.choice([7, 7.5, 8, 8.25]), low=rnd.choice([3.5, 4, 4.5, 5]),
                p=rnd.randint(60, 140), pt=rnd.choice([120, 130, 140, 150]), short=rnd.randint(20, 60),
                w=round(rnd.uniform(150, 220), 1), d=rnd.choice([0.6, 0.8, 1.0, 1.2]),
                lift=rnd.choice([135, 155, 185, 195, 205, 225]),
                mi=rnd.choice([2, 3, 3.1, 4, 5]), min=rnd.randint(18, 50), n=rnd.randint(2, 90),
                code=rnd.randint(1200, 9899),
                date=f"{rnd.choice(['March', 'June', 'August', 'October'])} {rnd.randint(1, 28)}",
                late=f"{rnd.choice(['12', '1'])}:{rnd.choice(['15', '30', '45'])} AM",
                r=rnd.randint(30, 85), pct=rnd.choice([60, 70, 80, 90]),
            )
            vals["g"] = int(vals["w"] - rnd.randint(5, 20))
            plain = ptpl.format(**vals)
            styled = stpl.format(**vals)
            plain = plain[0].upper() + plain[1:]
            styled = styled[0].upper() + styled[1:]
            if (plain, emo) in seen or not check(plain, styled):
                continue
            seen.add((plain, emo))
            out.append({"emotion": emo, "plain": plain, "styled": styled})
        return out

    # hand-written, not made by the rules: a small model copies the rhythm of its examples, so these are the voice
    # it learns. ANSWER_SHOTS show the answering model the one useful extra (taken from notes it was given);
    # STYLE_SHOTS are rewrites that add nothing, for the style model. Numbers stay as digits (check() needs them).
    ANSWER_SHOTS = [
        ("how tall is the Eiffel Tower?", "The Eiffel Tower is 330 metres to the tip, according to Wikipedia. It was the "
                                           "tallest structure in the world until 1930."),
        ("where's the drill?", "It's in the garage, top shelf. The bits are in the drawer beneath it."),
        ("when's trash day?", "Trash goes out Thursday night. Recycling goes out with it this week."),
        ("is the back door locked?", "It is, since 9:40."),
        ("when did I change the furnace filter?", "You changed it on March 3, 47 days ago. Rather due, if I may say so."),
        ("what's the wifi password?", "It's on the card in the kitchen drawer."),
        ("where's my passport?", "I'm afraid I've no note of where it went. Tell me when it turns up and I'll keep it."),
    ]
    STYLE_SHOTS = [
        ("neutral", "The drill is in the garage on the top shelf.", "In the garage, on the top shelf."),
        ("disapproving", "The furnace filter was changed on March 3, 47 days ago.",
         "March 3, 47 days ago. Rather due, if I may say so."),
        ("pleased", "Logged: 7 hours of sleep Monday night (12 AM-7 AM).", "7 hours on Monday, 12 AM to 7 AM. A proper night."),
        ("proud", "Logged: squat 3x5 at 195 lb, a new best.", "Squat, 3x5 at 195 lb. A new best, and well earned."),
        ("concerned", "Logged: 4.5 hours of sleep Monday night.", "Only 4.5 hours on Monday, I'm afraid. An early night might be wise."),
        ("apologetic", "I don't have anything saved about where your passport is.",
         "I'm afraid I've nothing on where your passport is."),
        ("alert", "The front door is not locked.", "The front door is not locked."),
        ("relieved", "Done: front door locked.", "The front door is locked. Thank you."),
    ]

    def shots_text(self):
        """The answering model's examples."""
        return "\n".join(f"Q: {q}\nA: {a}" for q, a in self.ANSWER_SHOTS)

    def examples(self):
        """Plain -> persona pairs with their emotion, for training a style model (and for the docs)."""
        cases = [
            ("The furnace filter was changed on March 3, 47 days ago.", "disapproving"),
            ("Logged: 7 hours of sleep Monday night (12 AM–7 AM).", "pleased"),
            ("Logged: 4.5 hours of sleep Monday night (2 AM–6:30 AM).", "concerned"),
            ("Logged: squat 3×5 at 195 lb (last time squat 3×5 at 185 lb, stronger) — a new best.", "proud"),
            ("The front door is not locked.", "alert"),
            ("Done: kitchen lights off, fan off.", "neutral"),
            ("You have 3 meetings today, the first at 9:30.", "sympathetic"),
            ("I don't have anything saved about where the drill is.", "apologetic"),
            ("Fixed: 6 hours of sleep Monday night.", "corrected"),
            ("The wifi password is on the note in the kitchen drawer.", "amused"),
            ("Done: front door locked.", "relieved"),
            ("All doors are locked and tomorrow's calendar is clear.", "warm"),
        ]
        out = []
        for plain, emo in cases:
            styled, _ = self.style(plain, emo, who="Yitz")
            out.append({"emotion": emo, "plain": plain, "styled": styled})
        return out
