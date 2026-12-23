"""Small-LLM output quality checks: clean banter/general prompts, history isolation, note-body caps,
Ollama num_ctx floor, task-tuned temperature, empty-reply fallback, Wikipedia IPA cleanup, robotic
opener/closer stripping, prompt-header leak removal, and comma-normalized number checking."""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import mind as M  # noqa: E402
from homemind.knowledge import Knowledge  # noqa: E402
from homemind.models import Model  # noqa: E402
from homemind.persona import check as fact_check, clean_sentence, strip_filler  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:300]}"))
    if not ok:
        FAILS.append(name)


class FakeOllama:
    type = "ollama"

    def __init__(self, reply="In the garage.", cfg=None):
        self.reply = reply
        self.cfg = cfg or {"url": "http://localhost:11434", "model": "gemma4:e4b"}
        self.calls = []

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, **k):
        self.calls.append({"system": system, "messages": messages, "max_tokens": max_tokens, "temperature": temperature})
        return {"text": self.reply, "ms": 1, "tokens": 0}


class Models:
    def __init__(self, **ms):
        self.models = ms

    def get(self, n):
        return self.models[n]


async def main():
    # 1. Banter gets a clean prompt (no "say you don't know", no MISSING_SYSTEM, no MEMORY:(nothing found), lively temp)
    f = FakeOllama("I'm afraid no woodchuck has ever filed a timber quota.")
    m = M.Mind(tempfile.mkdtemp(), Models(local=f))
    m.store.remember(text="Check-in: fog 3/5, energy OK", kind="fact")
    m.store.remember(text="The drill is in the garage.", kind="fact")
    await m.ask("what's on my schedule?", "local", fallback=False, conversation_id="conv1")
    await m.ask("tell me a joke", "local", fallback=False, conversation_id="conv1")
    call = f.calls[-1]
    check("banter: no 'say you don't know' or MISSING_SYSTEM",
          "If the notes do not hold the answer" not in call["system"]
          and "Tell me the address" not in call["system"]
          and "PLAYFUL" in call["system"], call["system"][-400:])
    check("banter: clean user prompt without MEMORY:(nothing found)",
          call["messages"][-1]["content"] == "tell me a joke", call["messages"])
    check("banter: standalone joke drops unrelated prior turns", len(call["messages"]) == 1, call["messages"])
    check("banter: higher temperature (0.7) for wit variety", call["temperature"] == 0.7, call["temperature"])

    # Follow-up banter ("tell me another joke") keeps prior history
    await m.ask("tell me another joke", "local", fallback=False, conversation_id="conv1")
    check("banter follow-up keeps prior turns", len(f.calls[-1]["messages"]) > 1, f.calls[-1]["messages"])

    # 2. Standalone general question strips unrelated personal notes AND unrelated prior turns
    f.calls.clear()
    await m.ask("where's the drill?", "local", fallback=False, conversation_id="conv2")
    await m.ask("Is the world perfectly round?", "local", fallback=False, conversation_id="conv2")
    gcall = f.calls[-1]
    guser = gcall["messages"][-1]["content"]
    check("general question: unrelated personal notes stripped from MEMORY",
          "Check-in: fog" not in guser and "drill" not in guser and "GENERAL QUESTION" in gcall["system"], guser)
    check("general question: standalone query drops unrelated personal history",
          len(gcall["messages"]) == 1, gcall["messages"])
    check("factual lookup uses sharper temperature (0.1)", gcall["temperature"] == 0.1, gcall["temperature"])

    # Open-ended advice uses moderate temperature (0.35)
    await m.ask("suggest dinner ideas for tonight", "local", fallback=False)
    check("open-ended question uses moderate temperature (0.35)",
          f.calls[-1]["temperature"] == 0.35, f.calls[-1]["temperature"])

    # 3. Empty reply from primary model falls back cleanly instead of returning blank answer
    blank = FakeOllama("   ")
    backup = FakeOllama("The drill is in the garage.")
    m2 = M.Mind(tempfile.mkdtemp(), Models(a=blank, b=backup))
    m2.FALLBACK = ["b"]
    m2.store.remember(text="The drill is in the garage.", kind="fact")
    r_fb = await m2.ask("where's the drill?", "a", fallback=True)
    check("empty reply from primary model falls back to next model",
          r_fb["model"] == "b" and "garage" in r_fb["answer"]
          and any("empty reply" in e for e in (r_fb.get("errors") or [])), r_fb)

    # 4. Oversized note body is truncated cleanly in note_line()
    huge = {"id": 7, "created": 1700000000.0, "shelf": "docs", "title": "Big Note", "body": "word " * 1000}
    nl = M.note_line(huge)
    check("oversized note body capped near 1500 chars with ellipsis",
          len(nl) < 1650 and nl.endswith("…"), len(nl))

    # 5. Ollama defaults num_ctx to 8192 when unset, while preserving explicit user num_ctx
    sent_bodies = []

    async def fake_post(url, body, headers=None):
        sent_bodies.append(body)
        return {"message": {"content": "ok"}}

    m_def = Model({"name": "g", "type": "ollama", "model": "gemma4:e4b", "url": "http://x:11434"}, None)
    m_def._post = fake_post
    await m_def.chat("sys", [{"role": "user", "content": "hi"}])
    check("Ollama defaults num_ctx to 8192 when unset",
          sent_bodies[-1]["options"].get("num_ctx") == 8192, sent_bodies[-1]["options"])

    m_exp = Model({"name": "g2", "type": "ollama", "model": "gemma4:e4b", "url": "http://x:11434", "num_ctx": 4096}, None)
    m_exp._post = fake_post
    await m_exp.chat("sys", [{"role": "user", "content": "hi"}])
    check("Ollama keeps explicit num_ctx when configured",
          sent_bodies[-1]["options"].get("num_ctx") == 4096, sent_bodies[-1]["options"])

    # 6. Wikipedia HTML parser strips IPA pronunciation clutter while keeping real numbers/dates
    raw_wiki = (
        b"<html><body><p>The Empire State Building (/&#712;&#603;mpa&#618;&#601;r ste&#618;t &#712;b&#618;ld&#618;&#331;/ "
        b"listen) is a 102-story skyscraper in Manhattan (443.2 m) opened on May 1, 1931 (1931/05/01).</p></body></html>"
    )
    parsed = Knowledge._text(raw_wiki)
    check("Wikipedia _text strips IPA/listen clutter while keeping measurements and dates",
          parsed and "ˈɛmpaɪər" not in parsed[0] and "listen" not in parsed[0].lower()
          and "(443.2 m)" in parsed[0] and "(1931/05/01)" in parsed[0], parsed)

    # 7. Opening robotic filler, trailing help offers, prompt-header leaks, and comma-normalized number check
    check("strip_filler drops 'Sure! ' and 'Answer: '",
          strip_filler("Sure! Answer: It's in the garage.") == "It's in the garage.",
          strip_filler("Sure! Answer: It's in the garage."))
    check("strip_filler drops 'Based on the provided information, '",
          strip_filler("Based on the provided information, the code is 4417.") == "The code is 4417.",
          strip_filler("Based on the provided information, the code is 4417."))
    check("strip_filler drops trailing help offer",
          strip_filler("The drill is in the garage. Is there anything else I can help you with?")
          == "The drill is in the garage.",
          strip_filler("The drill is in the garage. Is there anything else I can help you with?"))
    check("clean_sentence strips robotic opener during voice streaming",
          clean_sentence("Certainly, it's on the top shelf.") == "It's on the top shelf.",
          clean_sentence("Certainly, it's on the top shelf."))
    check("own_notes_talk strips leaked MEMORY GRAPH / HOME NOW header",
          M.own_notes_talk("According to the HOME NOW section, the porch light is on.") == "The porch light is on.",
          M.own_notes_talk("According to the HOME NOW section, the porch light is on."))
    check("persona.check normalizes thousands commas (1,454 == 1454)",
          fact_check("It is 1,454 feet tall, according to Wikipedia.",
                     "1454 feet tall, according to Wikipedia.", strict=True)[0])

    # 8. drop_personal removes expanded personal sections (MEMORY GRAPH, PANTRY, HOME NOW, REPLACED)
    ctx_mix = (
        "MEMORY GRAPH (structured):\n- likes tea\n\n"
        "PANTRY (in stock):\n- milk\n\n"
        "HOME NOW:\n- Porch light is off\n\n"
        "REPLACED (older):\n- old fact\n\n"
        "REFERENCE (offline Wikipedia):\n- Earth is round."
    )
    dp = M.drop_personal(ctx_mix)
    check("drop_personal strips MEMORY GRAPH, PANTRY, HOME NOW, REPLACED and keeps REFERENCE",
          "likes tea" not in dp and "milk" not in dp and "Porch light" not in dp
          and "old fact" not in dp and "Earth is round" in dp, dp)

    # 9. Structural prompt de-bloat: conditional rules stay out of ordinary prompts and appear when markers exist
    f.calls.clear()
    await m.ask("where's the drill?", "local", fallback=False)
    sys_plain = f.calls[-1]["system"]
    user_plain = f.calls[-1]["messages"][-1]["content"]
    check("ordinary system prompt omits unused GUESS/UNCONFIRMED/HOME NOW rules",
          "marked GUESS" not in sys_plain and "marked UNCONFIRMED" not in sys_plain
          and "HOME NOW lines" not in sys_plain, sys_plain)
    check("conditional_context_rules injects rules when markers are present",
          any("GUESS" in r for r in M.conditional_context_rules("x (GUESS, not stated)"))
          and any("UNCONFIRMED" in r for r in M.conditional_context_rules("x (UNCONFIRMED: learned)"))
          and any("HOME NOW" in r for r in M.conditional_context_rules("HOME NOW:\n- door closed")))
    check("ordinary note lines hide raw database #ids when NOTES_FIRST is off",
          "| #" not in user_plain and "MEMORY:" in user_plain, user_plain)

    # A general question with nothing to look up has no MEMORY: page and no empty REFERENCE: one (0.88.0)
    await m.ask("Is the world perfectly round?", "local", fallback=False)
    gen_user = f.calls[-1]["messages"][-1]["content"]
    check("general question with nothing to look up: no page at all",
          "\nREFERENCE:\n" not in gen_user and "\nMEMORY:\n" not in gen_user, gen_user)

    # 10. Tail-note pruning drops weak tail matches while preserving top 3, special hits, and list queries
    fake_hits = [
        {"id": 1, "score": 10.0, "title": "Drill", "body": "Top shelf"},
        {"id": 2, "score": 8.0, "title": "Bits", "body": "Drawer"},
        {"id": 3, "score": 5.0, "title": "Toolbox", "body": "Garage"},
        {"id": 4, "score": 1.0, "title": "Noise 1", "body": "Weak"},
        {"id": 5, "score": 0.5, "title": "Noise 2", "body": "Weak"},
        {"id": 6, "score": 0.5, "title": "Linked", "body": "Hop", "via": 1},
    ]
    pruned = M.prune_tail_hits(fake_hits, "where's the drill?")
    check("prune_tail_hits drops weak tail notes but keeps top 3 and linked hops",
          [h["id"] for h in pruned] == [1, 2, 3, 6], [h["id"] for h in pruned])
    kept_list = M.prune_tail_hits(fake_hits, "list all tools in the garage")
    check("prune_tail_hits keeps all notes on list/count queries", len(kept_list) == 6, len(kept_list))

    # 11. REPLACED capped to 1 on current-state queries, full history on past queries
    now_t = 1700000000.0
    hist_hits = [
        {"id": 4, "created": now_t, "shelf": "house", "title": "Code", "body": "Code is 4444."},
        {"id": 3, "created": now_t - 86400, "shelf": "house", "title": "Code", "body": "Code is 3333.", "newer": 4},
        {"id": 2, "created": now_t - 2 * 86400, "shelf": "house", "title": "Code", "body": "Code is 2222.", "newer": 4},
        {"id": 1, "created": now_t - 3 * 86400, "shelf": "house", "title": "Code", "body": "Code is 1111.", "newer": 4},
    ]
    cl_now = M.context_lines(hist_hits, "what is the code?", now_t)
    cl_past = M.context_lines(hist_hits, "what was the code before?", now_t)
    check("context_lines caps REPLACED to 1 latest superseded note on current-state queries",
          "3333" in cl_now and "2222" not in cl_now and "1111" not in cl_now, cl_now)
    check("context_lines keeps full REPLACED history on past/change queries",
          "3333" in cl_past and "2222" in cl_past and "1111" in cl_past, cl_past)


asyncio.run(main())
if FAILS:
    print(f"\n{len(FAILS)} failed")
    sys.exit(1)
print("\nall small-LLM quality checks passed")
