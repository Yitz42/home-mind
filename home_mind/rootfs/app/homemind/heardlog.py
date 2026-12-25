"""How well speech is getting through, as numbers only: the watch app fires a Home Assistant event (home_mind_heard) after each
time you talk to it, with how long and how loud the recording was, what speech-to-text made of it (words, nothing, cut off, an
error) and whether the second engine was needed. No sound and no words are kept here.

Without this a try that came back blank left no trace: it never reached Home Mind."""
import time

EVENT = "home_mind_heard"
KV = "heard_log"
KEEP = 400
RESULTS = ("ok", "blank", "cut", "error", "silent")        # silent: the phone got no sound at all


def _num(v, lo, hi):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(min(hi, max(lo, v)), 2) if v == v else None


def add(store, d, now=None):
    """One try, checked field by field (an event can be fired by anything in the house). False if it isn't one."""
    if not isinstance(d, dict) or d.get("result") not in RESULTS:
        return False
    e = {"ts": round(now or time.time()), "result": d["result"], "second": bool(d.get("second")), "secs": _num(d.get("secs"), 0, 600),
         "loud": _num(d.get("loud"), -100, 0), "quiet": _num(d.get("quiet"), -100, 0), "gain": _num(d.get("gain"), 0, 100),
         "ms": _num(d.get("ms"), 0, 120000)}
    first = d.get("first")
    e["first"] = first if first in RESULTS else d["result"]       # what the first engine alone gave
    store.kv_set(KV, ((store.kv_get(KV) or []) + [{k: v for k, v in e.items() if v is not None}])[-KEEP:])
    return True


def _middle(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def summary(store, days=14, now=None):
    now = now or time.time()
    log = [e for e in store.kv_get(KV) or [] if e["ts"] >= now - days * 86400]
    n = {r: sum(1 for e in log if e["result"] == r) for r in RESULTS}
    return {"days": days, "tries": len(log), "results": {k: v for k, v in n.items() if v},
            "first_engine_failed": sum(1 for e in log if e["first"] != "ok"),
            "saved_by_second": sum(1 for e in log if e["first"] != "ok" and e["result"] == "ok"),
            "loudness_when_ok": _middle(e.get("loud") for e in log if e["first"] == "ok"),
            "loudness_when_not": _middle(e.get("loud") for e in log if e["first"] != "ok"),
            "recent": log[-20:][::-1]}


# ---- the voice test ------------------------------------------------------------------------------------------------
# The watch app's test: known sentences read out, each recording given to both engines. What the engines wrote is kept, since the
# sentences are the test's own; the recordings are in Home Assistant's media folder, not here.
TEST_EVENT = "home_mind_voice_test"
TEST_KV = "voice_tests"
TESTS, ROWS, ENGINES = 5, 40, 4


def add_test(store, d, now=None):
    """One sentence of a test. False if it isn't one."""
    row = d.get("row") if isinstance(d, dict) else None
    tid = str(d.get("test") or "")[:24] if row else ""
    if not tid or not isinstance(row, dict) or not isinstance(row.get("got"), dict) or not isinstance(row.get("say"), str):
        return False
    def text(v):
        return v[:120] if isinstance(v, str) else None
    ms = row["ms"] if isinstance(row.get("ms"), dict) else {}
    r = {"n": _num(row.get("n"), 1, 1000), "say": row["say"][:80],
         "got": {str(e)[:60]: {k: text(g.get(k)) for k in ("asis", "louder")} for e, g in list(row["got"].items())[:ENGINES] if isinstance(g, dict)},
         "ms": {str(e)[:60]: _num(v, 0, 120000) for e, v in list(ms.items())[:ENGINES]},
         **{k: _num(row.get(k), lo, hi) for k, lo, hi in (("secs", 0, 600), ("wall", 0, 600), ("loud", -100, 0), ("quiet", -100, 0),
                                                          ("clip", 0, 1e7), ("gain", 0, 100))}}
    tests = store.kv_get(TEST_KV) or []
    t = next((t for t in tests if t["id"] == tid), None)
    if t is None:
        t = {"id": tid, "at": round(now or time.time()), "rows": []}
        tests.append(t)
    t["rows"] = ([x for x in t["rows"] if x["n"] != r["n"]] + [r])[-ROWS:]
    store.kv_set(TEST_KV, tests[-TESTS:])
    return True
