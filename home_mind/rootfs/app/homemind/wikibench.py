"""The wiki bench (0.58.0): how well offline Wikipedia finds the page that answers a general question, and whether the
answer comes out right, for each way of searching. Real questions about the real world (data/wiki_questions.json), so
it runs where the ZIM is, through /api/tests with suite "wiki":

  arm      model        the model alone: no Wikipedia, no notes (0.60.1), to compare models with and without search
           brain        search only: the question's own words and meaning (no model)
           guess        a model names the articles first (as answers do since 0.57.0), then the search
           model+brain  guess, search, and the model answers from the passages
  variant  old          the search before 0.58.0: its word search only ever got title matches (libzim 4's full-text
                        hits were skipped), so "now" vs "old" measures that fix alone
           now          the search as it ships
           rrf          mixed search: the lists merged by reciprocal rank before reading
           hyde         the model also writes a one-sentence made-up answer, searched by meaning
           both         rrf and hyde
           rerank       the cross-encoder orders the passages (0.59.0; its model must be downloaded)
           bm25f        BM25F orders the pages, words weighted by how rare they are in Wikipedia (0.64.0; its word
                        counts must be built: POST /api/knowledge/wiki_df). Every question keeps its trace, with each
                        page's raw features, so the weights can be fitted on tune (tools/fit_bm25f.py)
  split    tune or test (half the questions each; tune on tune, report test), or all
  switches   any of personal, spell, guess_all, cite (0.60.0; comma-separated), each the add-on option of the same
             fix: knowledge_wiki_personal, _spell, _guess_all, _cite_check
  model+brain answers are graded on their lead sentence, a right answer before any known wrong one (0.60.0);
             accuracy_loose is the old any-string-anywhere check
  questions  main (147 questions), tricky (78 trick questions, scored by kind of trick) or longtail (83 facts too
             obscure for a small model to know, 0.61.1: where search should matter most)
  guess_timeout  seconds a model may take to guess (default 6, as answers use): more measures a slow model's guesses
                 apart from its speed
  judge      a model that grades each answer against the answering Wikipedia page after the run (0.61.0): right,
             wrong or no answer, and any false claims in it. The keyword grader can't see made-up details ("the
             bamboo giraffe, a species of elephant" passes if "giraffe" comes first); judged counts an answer right
             only when it is right with no false claim. A finished run can be judged again (rejudge: its id).

Each question is scored on whether a page that answers it was among the passages shown (gold_shown) and, for
model+brain, whether the answer names it (correct). For brain and guess, correct is gold_shown.
"""
import asyncio
import json
import os
import re
import time
import unicodedata

VARIANTS = ("old", "now", "rrf", "hyde", "both", "rerank", "bm25f")
ARMS = {"brain": "brain", "search": "brain", "guess": "guess", "model+brain": "answer", "answer": "answer",
        "model": "alone", "alone": "alone"}
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "wiki_questions.json")
# 0.59.3: trick questions, by kind of trick (I/my wording, misspellings, shared names, two steps, negation, new
# superlatives, old names, described not named, bare keywords, false premises)
TRICKY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "wiki_tricky.json")
# 0.61.1: long-tail facts (minor inventors, small towns, shipwrecks, rare species, old clubs, obscure wars, cult novels)
LONGTAIL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "wiki_longtail.json")
SETS = ("main", "tricky", "longtail")
# 0.60.0: the four fixes, each its own option in the add-on, chosen per run here ("switches": "personal,spell")
SWITCHES = ("personal", "spell", "guess_all", "cite")

# what Home Mind says to a question about the user when no reference came for it: the notes only (Mind.answer)
NOTES_SYSTEM = ("Answer the question from the user's notes below. If the notes do not hold the answer, say you don't "
                "know.")
# the model by itself, no Wikipedia and no notes: what a bigger or smaller model knows on its own (0.60.1)
ALONE_SYSTEM = ("Answer the question in one or two sentences from what you know. If you're not sure, say so.")
ANSWER_SYSTEM = (
    "Answer the general question in one or two sentences. Use the REFERENCE passages if they cover it, otherwise your "
    "own general knowledge (say if you're not sure). REFERENCE passages come from an offline encyclopedia; end an "
    "answer taken from them with 'according to Wikipedia'. A passage marked NARROWER answers a smaller question than "
    "the one asked: never give its subject as the answer.")


def questions(split="test", n=None, qset="main"):
    if qset not in SETS:
        raise ValueError(f"questions for the wiki suite are {' or '.join(SETS)}")
    with open({"main": PATH, "tricky": TRICKY, "longtail": LONGTAIL}[qset], encoding="utf-8") as f:
        qs = json.load(f)["questions"]
    if split in ("tune", "test"):
        qs = [q for q in qs if q["split"] == split]
    return qs[:int(n)] if n else qs


def fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c))).lower().replace("_", " ").strip()


def names_it(answer, wanted):
    """The loose check (before 0.60.0): any answer string anywhere in the answer."""
    a = fold(answer)
    return any(re.search(r"(?<![a-z0-9])" + re.escape(fold(w)), a) for w in wanted)


# U.S., Mt., Dr., and a middle initial ("John A. Roebling") don't end a sentence (0.60.2)
_ABBR = re.compile(r"\b(?:[A-Za-z]\.){2,}|\b(?:Mr|Mrs|Ms|Dr|St|Mt|No|vs|Jr|Sr|approx|ca|c)\.|(?-i:(?<=[a-z] )[A-Z]\.(?= [A-Z][a-z]))",
                   re.I)


def lead(answer, at_least=40):
    """The answer's first sentence, or its first two when the first is short ("Yes."), where the answer itself is.
    Abbreviations (U.S., Mt., Dr.) don't end a sentence."""
    a = re.sub(r"^[\s*#>_-]+", "", answer or "")
    shielded = _ABBR.sub(lambda m: m.group(0).replace(".", "\x00"), a)
    parts = re.split(r"(?<=[.!?])\s+(?=[\"“'(*A-Z0-9])", shielded)
    first = parts[0]
    if len(first) < at_least and len(parts) > 1:
        first += " " + parts[1]
    return first.replace("\x00", ".")


def grade(answer, right, wrong=()):
    """The stricter check (0.60.0): in the answer's lead, a right answer must come up before any known wrong one.
    "The order is Mercury, Venus, Earth and Mars, making Venus the third planet" fails (Mercury, a wrong answer, comes
    first); "Earth is the third planet, after Mercury and Venus" passes."""
    a = fold(lead(answer))

    def first(ws):
        pos = [m.start() for w in ws for m in [re.search(r"(?<![a-z0-9])" + re.escape(fold(w)), a)] if m]
        return min(pos) if pos else None
    r, w = first(right), first(wrong or ())
    return r is not None and (w is None or r < w)


def canonical(kn, titles):
    """The gold titles as the ZIM has them (a redirect such as "Eisenhower matrix" counts as its target too)."""
    out = set()
    for t in titles:
        out.add(fold(t))
        try:
            a = kn.article(t)
        except Exception:  # noqa: BLE001
            a = None
        if a:
            out.add(fold(a["title"]))
    return out


async def bench(mind, kn, model=None, arm="brain", variant="now", split="test", n=None, on_progress=None,
                guess_timeout=None, qset="main", switches=(), judge=None):
    step = ARMS.get(arm)
    if step is None:
        raise ValueError(f"arm for the wiki suite is one of {', '.join(ARMS)}")
    if variant not in VARIANTS:
        raise ValueError(f"variant for the wiki suite is one of {', '.join(VARIANTS)}")
    if kn is None or not getattr(kn, "archive", None):
        raise ValueError("the wiki suite needs offline Wikipedia downloaded")
    if step != "brain" and not model:
        raise ValueError(f"arm {arm} needs a model")
    if step == "alone" and (variant != "now" or switches):
        raise ValueError("arm model answers without Wikipedia: no variant or switches")
    if variant in ("hyde", "both") and step == "brain":
        raise ValueError("the hyde variants need a model to write the made-up answer (arm guess or model+brain)")
    fusion, hyde = variant in ("rrf", "both"), variant in ("hyde", "both")
    fulltext = variant != "old"
    rerank = variant == "rerank"
    bm25 = variant == "bm25f"
    if rerank and getattr(kn, "ranker", None) is None:
        raise ValueError("the rerank variant needs the reranker's model: POST /api/knowledge/wiki_rerank downloads it")
    sw = set(switches or ())
    if sw - set(SWITCHES):
        raise ValueError(f"switches for the wiki suite are {', '.join(SWITCHES)}")
    if "cite" in sw and step != "answer":
        raise ValueError("the cite switch checks answers: arm model+brain")
    if ("guess_all" in sw) and step == "brain":
        raise ValueError("the guess_all switch needs a model to guess (arm guess or model+brain)")
    if judge and step not in ("alone", "answer"):
        raise ValueError("the judge grades answers: arm model or model+brain")
    from .knowledge import Knowledge, about_user
    from .mind import CREDITS_WIKI, DONT_KNOW, cite_note
    details = []
    for q in questions(split, n, qset):
        t0 = time.time()
        d = {"id": q["id"], "q": q["q"], "type": q["kind"], "gold": q["gold"]}
        titles, fake = [], None
        if step == "alone":
            t1 = time.time()
            try:
                r = await asyncio.wait_for(mind.models.get(model).chat(
                    ALONE_SYSTEM, [{"role": "user", "content": q["q"]}], max_tokens=200, temperature=0), 180)
                ans = (r.get("text") or "").strip()
            except Exception as e:  # noqa: BLE001
                ans = f"(error: {type(e).__name__}: {e})"[:200]
            d.update(shown=[], gold_shown=not q["gold"], gold_first=not q["gold"], answer=ans[:400],
                     correct=grade(ans, q["answer"], q.get("wrong", ())), correct_loose=names_it(ans, q["answer"]),
                     ms=int((time.time() - t0) * 1000), ms_guess=0, ms_search=0, ms_answer=int((time.time() - t1) * 1000))
            details.append(d)
            if on_progress:
                on_progress(details)
            continue
        # the bench has no notes, so with the personal switch an I/my/we question always has "nothing close"
        personal = "personal" in sw and about_user(q["q"])
        if step != "brain":
            titles, fake = await mind._guess(model, q["q"], False, hyde=hyde, timeout=guess_timeout,
                                             every="guess_all" in sw, personal=personal)
            d["guesses"] = titles
            if fake:
                d["fake"] = fake[:200]
        t1 = time.time()
        trace = []
        ps = await asyncio.to_thread(kn.passages, q["q"], guesses=titles, hyde=fake, fusion=fusion, fulltext=fulltext,
                                     trace=trace, rerank=rerank, personal_ok="framed" if personal else False,
                                     spell="spell" in sw, bm25=bm25)
        t2 = time.time()
        gold = await asyncio.to_thread(canonical, kn, q["gold"])
        shown = [p["title"] for p in ps]
        d["shown"] = shown
        if q["gold"]:
            d["gold_shown"] = any(fold(t) in gold for t in shown)
            d["gold_first"] = bool(shown) and fold(shown[0]) in gold
        else:                    # about the user's own things: right when no Wikipedia page is shown
            d["gold_shown"] = d["gold_first"] = not shown
        d["correct"] = d["gold_shown"]
        if not d["gold_shown"] or bm25:
            # why it was missed (0.58.1): every page looked at, with its cover, fit and why it dropped; text only for
            # the answering pages and the ones shown in their place
            d["trace"] = [dict(t, gold=True) if fold(t["title"]) in gold else
                          {k: v for k, v in t.items() if k != "text" or t.get("shown")} for t in trace]
        if step == "answer":
            # as Home Mind does: a question about the user with no reference gets the notes-only rule (there are no
            # notes here); otherwise the general rule with the passages
            if about_user(q["q"]) and not ps:
                system, msgs = NOTES_SYSTEM, [{"role": "user", "content": f"NOTES: (none found)\n\nQuestion: {q['q']}"}]
            else:
                ctx = kn.wiki_block(ps) if ps else "(no reference found)"
                system, msgs = ANSWER_SYSTEM, [{"role": "user", "content": f"{ctx}\n\nQuestion: {q['q']}"}]
            m_obj = mind.models.get(model)
            try:
                r = await asyncio.wait_for(m_obj.chat(system, msgs, max_tokens=200, temperature=0), 120)
                ans = (r.get("text") or "").strip()
            except Exception as e:  # noqa: BLE001
                ans = f"(error: {type(e).__name__}: {e})"[:200]
            if "cite" in sw and ps and ans and not DONT_KNOW.search(ans) and CREDITS_WIKI.search(ans) and \
                    not Knowledge.supported(kn.wiki_block(ps), ans, q["q"]):
                d["first_answer"] = ans[:300]
                try:
                    r = await asyncio.wait_for(m_obj.chat(system, msgs + [
                        {"role": "assistant", "content": ans},
                        {"role": "user", "content": cite_note(kn.wiki_block(ps), ans, q["q"])}],
                        max_tokens=200, temperature=0), 120)
                    ans = (r.get("text") or "").strip() or ans
                except Exception:  # noqa: BLE001 - the first answer stands
                    pass
            d["answer"] = ans[:400]
            d["correct"] = grade(ans, q["answer"], q.get("wrong", ()))
            d["correct_loose"] = names_it(ans, q["answer"])
        d["ms"] = int((time.time() - t0) * 1000)
        d["ms_guess"], d["ms_search"] = int((t1 - t0) * 1000), int((t2 - t1) * 1000)
        details.append(d)
        if on_progress:
            on_progress(details)
    if judge:
        await judge_details(mind, kn, details, judge, qset, on_progress)
    return details, summary(details)

# ---- the judge (0.61.0) ------------------------------------------------------------------------------------------------
JUDGE_SYSTEM = (
    "You grade an answer to a quiz question. The EXPECTED answer and the REFERENCE text from Wikipedia are the truth.\n"
    "EXPECTED is either the answer in words or, marked KEY WORDS, a few words a right answer would use (any one is "
    "enough). With key words, judge the meaning: an answer that gets the same idea across in other words is right.\n"
    "verdict: \"right\" if the answer's main answer agrees with the expected answer (other wording, extra correct "
    "detail or a hedge like \"I think\" are fine); \"wrong\" if it gives a different main answer, or several that "
    "disagree; \"no_answer\" if it says it doesn't know or never answers.\n"
    "false_claims: each specific statement in the answer that the reference contradicts or that you know is false "
    "(wrong names, dates, numbers, places, made-up relations or species), quoted briefly. Only statements from the "
    "answer: no notes on what it leaves out and no reasoning. Leave out what is true and what you can't check. An empty "
    "list if there are none.")
JUDGE_SCHEMA = {"type": "object", "properties": {
    "verdict": {"type": "string", "enum": ["right", "wrong", "no_answer"]},
    "false_claims": {"type": "array", "items": {"type": "string"}, "maxItems": 6}},
    "required": ["verdict", "false_claims"]}


def judge_reference(kn, gold, answers, chars=3600):
    """What the judge reads: each answering page's intro and infobox, and its paragraphs that hold an expected answer."""
    keys = [fold(a) for a in answers if len(fold(a)) >= 2]
    gold = list(gold)[:3]
    each = chars // max(1, len(gold))
    parts = []
    for t in gold:
        try:
            a = kn.article(t)
        except Exception:  # noqa: BLE001
            a = None
        if not a or not a.get("text"):
            continue
        paras = a["text"]
        keep = paras[:3] + [p for p in paras[3:] if any(k in fold(p) for k in keys)][:4]
        body, out = "", []
        for p in keep:
            if len(body) + len(p) > each:
                p = p[:max(0, each - len(body))]
            if not p:
                break
            out.append(p)
            body += p
        parts.append(f"[{a['title']}]\n" + "\n".join(out))
    return "\n\n".join(parts)


def expected(q):
    """What the judge is told is right: the expect phrase where the set has one (longtail), otherwise the keyword
    grader's answer strings, marked as key words so a definition in other words isn't marked wrong (0.61.2)."""
    return q.get("expect") or "KEY WORDS: " + " / ".join(q["answer"])


async def judge_one(model_obj, q, answer, reference):
    msg = (f"QUESTION: {q['q']}\nEXPECTED: {expected(q)}\n\nREFERENCE:\n{reference or '(none)'}\n\n"
           f"ANSWER TO GRADE: {answer}")
    r = await asyncio.wait_for(model_obj.chat(JUDGE_SYSTEM, [{"role": "user", "content": msg}], max_tokens=300,
                                              temperature=0, schema=JUDGE_SCHEMA), 300)
    try:
        j = json.loads(r.get("text") or "")
    except ValueError:
        m = re.search(r"\{.*\}", r.get("text") or "", re.S)
        j = json.loads(m.group(0)) if m else {}
    v = j.get("verdict") if j.get("verdict") in ("right", "wrong", "no_answer") else None
    fc = [str(x)[:200] for x in (j.get("false_claims") or []) if str(x).strip()][:6]
    return v, fc


async def judge_details(mind, kn, details, judge, qset="main", on_progress=None):
    """Grade every answered question in details with the judge model, in place. Questions with no answering page
    (about the user's own things) keep the keyword grade. Runs after all the answers, so the answering model and the
    judge don't take turns loading."""
    byid = {q["id"]: q for q in questions("all", None, qset)}
    m = mind.models.get(judge)
    for i, d in enumerate(details):
        q = byid.get(d["id"])
        if q is None or "answer" not in d:
            continue
        if not q["gold"]:        # about the user's own things: no page to judge by, so the keyword grade stands
            d.update(judge="right" if d.get("correct") else "wrong", false_claims=[], judged=bool(d.get("correct")),
                     judge_by="keywords")
            continue
        if d["answer"].startswith("(error:"):
            d.update(judge="error", false_claims=[], judged=False)
            continue
        ref = await asyncio.to_thread(judge_reference, kn, q["gold"], q["answer"])
        try:
            v, fc = await judge_one(m, q, d["answer"], ref)
        except Exception as e:  # noqa: BLE001
            d.update(judge="error", judge_error=f"{type(e).__name__}: {e}"[:200], false_claims=[], judged=False)
            continue
        d.update(judge=v or "error", false_claims=fc, judged=v == "right" and not fc)
        if on_progress and i % 10 == 9:
            on_progress(details)
    return details


def judge_summary(details):
    ds = [d for d in details if "judge" in d]
    if not ds:
        return {}
    n = len(ds)

    def share(f):
        return round(sum(1 for d in ds if f(d)) / n, 3)
    return {"judged_n": n, "judged": share(lambda d: d["judged"]), "judge_right": share(lambda d: d["judge"] == "right"),
            "judge_wrong": share(lambda d: d["judge"] == "wrong"),
            "judge_no_answer": share(lambda d: d["judge"] == "no_answer"),
            "with_false_claims": share(lambda d: d.get("false_claims")),
            "judge_errors": sum(1 for d in ds if d["judge"] == "error"),
            "judged_by_type": {k: round(sum(1 for d in ds if d["type"] == k and d["judged"]) /
                                        (sum(1 for d in ds if d["type"] == k) or 1), 3)
                               for k in sorted({d["type"] for d in ds})}}


def summary(details):
    n = len(details) or 1

    def rate(key, ds=details):
        return round(sum(1 for d in ds if d.get(key)) / (len(ds) or 1), 3)
    s = {"n": len(details), "accuracy": rate("correct"), "gold_shown": rate("gold_shown"),
         **({"accuracy_loose": rate("correct_loose"), "cite_retried": sum(1 for d in details if "first_answer" in d)}
            if any("correct_loose" in d for d in details) else {}),
         "gold_first": rate("gold_first"),
         "ms_avg": int(sum(d["ms"] for d in details) / n), "ms_search_avg": int(sum(d["ms_search"] for d in details) / n),
         "ms_guess_avg": int(sum(d["ms_guess"] for d in details) / n)}
    kinds = sorted({d["type"] for d in details})
    s["by_type"] = {k: rate("correct", [d for d in details if d["type"] == k]) for k in kinds}
    s["gold_shown_by_type"] = {k: rate("gold_shown", [d for d in details if d["type"] == k]) for k in kinds}
    s.update(judge_summary(details))
    return s
