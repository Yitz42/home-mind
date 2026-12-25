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
