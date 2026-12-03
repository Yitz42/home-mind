"""Fit BM25F's weights (knowledge.BM25F) from wiki bench runs with variant bm25f (0.64.0).

A bm25f run keeps every question's trace, and each page in it carries its raw features ("f"): per question word its
count in the title, the intro and the passage with its IDF, the fields' lengths, and the guess, name, fit, phrase, year
and number flags. Those don't depend on the weights, so any set of weights can be scored offline: order each
question's pages by bm25f_score, apply the same superlative rule passages() does, and count the questions whose
answering page lands among the shown ones.

Fit on tune runs only, then check the weights on test with a fresh run: the questions used to fit can't also grade.

  python tools/fit_bm25f.py run1.json [run2.json ...]          # runs as GET /api/runs/{id} returns them
  python tools/fit_bm25f.py --check run.json --weights w.json  # score fixed weights on a run (no fitting)
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind.knowledge import BM25F, bm25f_score  # noqa: E402

GRID = {
    "k1": [0.5, 0.8, 1.2, 1.6, 2.0, 3.0],
    "w_title": [0.5, 1.0, 2.0, 3.0, 4.0, 6.0],
    "w_lead": [0.0, 0.5, 1.0, 1.5, 2.0],
    "w_text": [0.0, 0.5, 1.0, 1.5, 2.0],
    "b_title": [0.0, 0.3, 0.6, 0.9],
    "b_lead": [0.0, 0.25, 0.5, 0.75, 1.0],
    "b_text": [0.0, 0.25, 0.5, 0.75, 1.0],
    "guess": [0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 10.0],
    "name": [-1.0, 0.0, 0.5, 1.0, 2.0],
    "good": [0.0, 1.0, 2.0, 3.0, 5.0],
    "bad": [-5.0, -3.0, -1.0, 0.0],
    "loose": [-3.0, -1.0, 0.0],
    "phrase": [0.0, 0.05, 0.1, 0.3, 0.6, 1.0],
    "year": [0.0, 0.5, 1.0, 2.0],
    "num": [0.0, 0.5, 1.0, 2.0],
}


def load(paths):
    """Each question with an answering page: its candidate pages (in the order they were found) and how many are
    shown. Questions with no answering page among the candidates can't be fixed by weights and are counted apart."""
    qs, unreachable, seen = [], 0, set()
    for path in paths:
        run = json.load(open(path))
        for d in run.get("details", []):
            if not d.get("gold") or "trace" not in d or d["id"] in seen:
                continue
            seen.add(d["id"])
            cands = [t for t in d["trace"] if "f" in t]
            if not any(t.get("gold") for t in cands):
                unreachable += 1
                continue
            qs.append({"id": d["id"], "n": 3 if d.get("guesses") else 2,
                       "c": [(t["f"], bool(t.get("gold")), t["f"].get("fit"), bool(t["f"].get("guess")))
                             for t in cands]})
    return qs, unreachable


def evaluate(qs, w):
    """(questions with an answering page shown, mean reciprocal rank of the first answering page)."""
    hits, rr = 0, 0.0
    for q in qs:
        c = q["c"]
        if any(fit == "good" for _, _, fit, _ in c):
            c = [x for x in c if x[2] != "bad" and not (x[2] == "loose" and not x[3])]
        order = sorted(range(len(c)), key=lambda i: (-bm25f_score(c[i][0], w), i))
        ranks = [r for r, i in enumerate(order) if c[i][1]]
        if ranks:
            hits += ranks[0] < q["n"]
            rr += 1 / (ranks[0] + 1)
    return hits, rr / max(1, len(qs))


def fit(qs, passes=4):
    w = dict(BM25F)
    best = evaluate(qs, w)
    for _ in range(passes):
        moved = False
        for k, vals in GRID.items():
            for v in vals:
                if v == w[k]:
                    continue
                got = evaluate(qs, {**w, k: v})
                if got > best:                      # strictly better (hits, then MRR): ties keep the default
                    best, w[k], moved = got, v, True
        if not moved:
            break
    return w, best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="*")
    ap.add_argument("--check", nargs="*", default=[])
    ap.add_argument("--weights")
    a = ap.parse_args()
    if a.check:
        qs, un = load(a.check)
        w = {**BM25F, **(json.load(open(a.weights)) if a.weights else {})}
        h, mrr = evaluate(qs, w)
        print(f"{h}/{len(qs)} shown (+{un} with no answering page found), MRR {mrr:.3f}")
        return
    qs, un = load(a.runs)
    h0, m0 = evaluate(qs, BM25F)
    w, (h, mrr) = fit(qs)
    print(f"questions {len(qs)} (+{un} with no answering page found)")
    print(f"defaults: {h0} shown, MRR {m0:.3f}")
    print(f"fitted:   {h} shown, MRR {mrr:.3f}")
    print(json.dumps({k: v for k, v in w.items() if v != BM25F[k]}, indent=1))


if __name__ == "__main__":
    main()
