"""The wiki bench (0.58.0): how well offline Wikipedia finds the page that answers a general question, and whether the
answer comes out right, for each way of searching. Real questions about the real world (data/wiki_questions.json), so
it runs where the ZIM is, through /api/tests with suite "wiki":

  arm      brain        search only: the question's own words and meaning (no model)
           guess        a model names the articles first (as answers do since 0.57.0), then the search
           model+brain  guess, search, and the model answers from the passages
  variant  old          the search before 0.58.0: its word search only ever got title matches (libzim 4's full-text
                        hits were skipped), so "now" vs "old" measures that fix alone
           now          the search as it ships
           rrf          mixed search: the lists merged by reciprocal rank before reading
           hyde         the model also writes a one-sentence made-up answer, searched by meaning
           both         rrf and hyde
           rerank       the cross-encoder orders the passages (0.59.0; its model must be downloaded)
  split    tune or test (half the questions each; tune on tune, report test), or all
  questions  main (147 questions) or tricky (72 trick questions, scored by kind of trick)
  guess_timeout  seconds a model may take to guess (default 6, as answers use): more measures a slow model's guesses
                 apart from its speed

Each question is scored on whether a page that answers it was among the passages shown (gold_shown) and, for
model+brain, whether the answer names it (correct). For brain and guess, correct is gold_shown.
"""
import asyncio
import json
import os
import re
import time
import unicodedata

VARIANTS = ("old", "now", "rrf", "hyde", "both", "rerank")
ARMS = {"brain": "brain", "search": "brain", "guess": "guess", "model+brain": "answer", "answer": "answer"}
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "wiki_questions.json")
# 0.59.3: trick questions, by kind of trick (I/my wording, misspellings, shared names, two steps, negation, new
# superlatives, old names, described not named, bare keywords, false premises)
TRICKY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "wiki_tricky.json")
SETS = ("main", "tricky")

ANSWER_SYSTEM = (
    "Answer the general question in one or two sentences. Use the REFERENCE passages if they cover it, otherwise your "
    "own general knowledge (say if you're not sure). REFERENCE passages come from an offline encyclopedia; end an "
    "answer taken from them with 'according to Wikipedia'. A passage marked NARROWER answers a smaller question than "
    "the one asked: never give its subject as the answer.")


def questions(split="test", n=None, qset="main"):
    if qset not in SETS:
        raise ValueError(f"questions for the wiki suite are {' or '.join(SETS)}")
    with open(TRICKY if qset == "tricky" else PATH, encoding="utf-8") as f:
        qs = json.load(f)["questions"]
    if split in ("tune", "test"):
        qs = [q for q in qs if q["split"] == split]
    return qs[:int(n)] if n else qs


def fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c))).lower().replace("_", " ").strip()


def names_it(answer, wanted):
    a = fold(answer)
    return any(re.search(r"(?<![a-z0-9])" + re.escape(fold(w)), a) for w in wanted)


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
                guess_timeout=None, qset="main"):
    step = ARMS.get(arm)
    if step is None:
        raise ValueError(f"arm for the wiki suite is one of {', '.join(ARMS)}")
    if variant not in VARIANTS:
        raise ValueError(f"variant for the wiki suite is one of {', '.join(VARIANTS)}")
    if kn is None or not getattr(kn, "archive", None):
        raise ValueError("the wiki suite needs offline Wikipedia downloaded")
    if step != "brain" and not model:
        raise ValueError(f"arm {arm} needs a model")
    if variant in ("hyde", "both") and step == "brain":
        raise ValueError("the hyde variants need a model to write the made-up answer (arm guess or model+brain)")
    fusion, hyde = variant in ("rrf", "both"), variant in ("hyde", "both")
    fulltext = variant != "old"
    rerank = variant == "rerank"
    if rerank and getattr(kn, "ranker", None) is None:
        raise ValueError("the rerank variant needs the reranker's model: POST /api/knowledge/wiki_rerank downloads it")
    details = []
    for q in questions(split, n, qset):
        t0 = time.time()
        d = {"id": q["id"], "q": q["q"], "type": q["kind"], "gold": q["gold"]}
        titles, fake = [], None
        if step != "brain":
            titles, fake = await mind._guess(model, q["q"], False, hyde=hyde, timeout=guess_timeout)
            d["guesses"] = titles
            if fake:
                d["fake"] = fake[:200]
        t1 = time.time()
        trace = []
        ps = await asyncio.to_thread(kn.passages, q["q"], guesses=titles, hyde=fake, fusion=fusion, fulltext=fulltext,
                                     trace=trace, rerank=rerank)
        t2 = time.time()
        gold = await asyncio.to_thread(canonical, kn, q["gold"])
        shown = [p["title"] for p in ps]
        d["shown"] = shown
        d["gold_shown"] = any(fold(t) in gold for t in shown)
        d["gold_first"] = bool(shown) and fold(shown[0]) in gold
        d["correct"] = d["gold_shown"]
        if not d["gold_shown"]:
            # why it was missed (0.58.1): every page looked at, with its cover, fit and why it dropped; text only for
            # the answering pages and the ones shown in their place
            d["trace"] = [dict(t, gold=True) if fold(t["title"]) in gold else
                          {k: v for k, v in t.items() if k != "text" or t.get("shown")} for t in trace]
        if step == "answer":
            ctx = kn.wiki_block(ps) if ps else "(no reference found)"
            try:
                r = await asyncio.wait_for(mind.models.get(model).chat(
                    ANSWER_SYSTEM, [{"role": "user", "content": f"{ctx}\n\nQuestion: {q['q']}"}],
                    max_tokens=200, temperature=0), 120)
                ans = (r.get("text") or "").strip()
            except Exception as e:  # noqa: BLE001
                ans = f"(error: {type(e).__name__}: {e})"[:200]
            d["answer"] = ans[:400]
            d["correct"] = names_it(ans, q["answer"])
        d["ms"] = int((time.time() - t0) * 1000)
        d["ms_guess"], d["ms_search"] = int((t1 - t0) * 1000), int((t2 - t1) * 1000)
        details.append(d)
        if on_progress:
            on_progress(details)
    return details, summary(details)


def summary(details):
    n = len(details) or 1

    def rate(key, ds=details):
        return round(sum(1 for d in ds if d.get(key)) / (len(ds) or 1), 3)
    s = {"n": len(details), "accuracy": rate("correct"), "gold_shown": rate("gold_shown"),
         "gold_first": rate("gold_first"),
         "ms_avg": int(sum(d["ms"] for d in details) / n), "ms_search_avg": int(sum(d["ms_search"] for d in details) / n),
         "ms_guess_avg": int(sum(d["ms_guess"] for d in details) / n)}
    kinds = sorted({d["type"] for d in details})
    s["by_type"] = {k: rate("correct", [d for d in details if d["type"] == k]) for k in kinds}
    s["gold_shown_by_type"] = {k: rate("gold_shown", [d for d in details if d["type"] == k]) for k in kinds}
    return s
