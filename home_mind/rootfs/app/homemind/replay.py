"""Replay: logged decisions become test cases (design spec: "Replay before shipping", "replay harness first").

A case is a request asked in words whose outcome was checked (DecisionLog.cases). Replay asks a planner, the same
code path that plans a real request but never acts, what it would do now, and compares:
  - "match" cases (it worked and nobody undid it): the logged action is the right answer; the planner should agree.
  - "override" cases (a person undid it): the logged action was wrong; the planner should NOT repeat it.
  - "device" cases (the device didn't respond as expected): say nothing about the plan; counted, not scored.

Truth is the checked outcome, never another model's opinion. Rates come with a 90% interval, and a change is only
called better or worse when the intervals say so (compare()).
"""
import asyncio
import time

from .decisions import wilson

ACTION_SAME = {"open": "on", "close": "off", "turn_on": "on", "turn_off": "off"}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def same_action(plan, case):
    """Does the plan do what the logged decision did? Same entity, same action, and a close enough value."""
    if not plan or plan.get("entity_id") != case.get("entity_id"):
        return False
    a = (plan.get("action") or "").lower()
    b = (case.get("action") or "").lower()
    if ACTION_SAME.get(a, a) != ACTION_SAME.get(b, b):
        return False
    va, vb = plan.get("value"), case.get("value")
    if va in (None, "") and vb in (None, ""):
        return True
    na, nb = _num(va), _num(vb)
    if na is not None and nb is not None:
        return abs(na - nb) <= 5
    if va in (None, "") or vb in (None, ""):
        return a == "on"            # "turn on" against "turn on (to your usual brightness)": the same request
    return str(va).strip().lower() == str(vb).strip().lower()


def steps_of(plan):
    """A plan's steps: one action, or several ({"actions": [...]}, "lights off and lock up")."""
    if not plan:
        return []
    if isinstance(plan.get("actions"), list):
        return [s for s in plan["actions"] if isinstance(s, dict) and s.get("entity_id")]
    return [plan] if plan.get("entity_id") else []


def _leaves(eid, groups):
    """The devices behind an entity: a light group's members, else itself."""
    return set((groups or {}).get(eid) or [eid])


def by_effect(steps, case, groups):
    """The same devices end up the same way: "all lights off" was logged once per light before there was a group for
    them, and is one group switch now. The plan's devices must include this case's and none that the request didn't
    move (those logged with it, or members of a group that was)."""
    want = [case] + list(case.get("also") or [])
    moved = set().union(*(_leaves(c.get("entity_id"), groups) for c in want))
    if any(not any(same_action(dict(s, entity_id=c["entity_id"]), c) for c in want) for s in steps):
        return False
    does = set().union(*(_leaves(s.get("entity_id"), groups) for s in steps))
    return _leaves(case.get("entity_id"), groups) <= does <= moved


def house_now(home):
    """What a replay needs to know of the house as it is: its light groups, and the devices that are offline."""
    cat = getattr(home, "catalog", None) or {}
    return {"groups": {e: list(m) for e, c in cat.items() if isinstance(m := (c.get("attrs") or {}).get("entity_id"), list)
                       and e.split(".")[0] in ("light", "switch", "fan", "cover")},
            "offline": {e for e, c in cat.items() if c.get("state") == "unavailable"}}


def same_request(plan, case, groups=None):
    """Does the plan do what was logged? A request that did several things was logged as several decisions, each its own
    case: one step has to be this case's action, and every other step one that was logged for the same request
    (case["also"], where the log knows them). groups: {group: [members]}, to compare what would move."""
    steps = steps_of(plan)
    if steps and groups and by_effect(steps, case, groups):
        return True
    if len(steps) <= 1:
        return same_action(steps[0], case) if steps else False
    if not any(same_action(s, case) for s in steps):
        return False
    also = case.get("also") or []
    return all(same_action(s, case) or any(same_action(s, a) for a in also) for s in steps)


def repeats(plan, case):
    """For a case whose action was wrong: does any step do it again?"""
    return any(same_action(s, case) for s in steps_of(plan))


async def replay(log, planner, limit=200, ids=None, since=None, timeout=30, concurrency=4, cases=None,
                 house=None):
    """planner: async request -> plan ({"entity_id", "action", "value"} or {} for "not a device action").
    Returns a report: counts, agreement on match cases with its interval, repeats of overridden actions,
    disagreements to look at."""
    if cases is None:
        cases = log.cases(limit=limit, since=since, ids=ids)
    groups, offline = (house or {}).get("groups"), (house or {}).get("offline") or set()
    # a device that is offline can't be planned for ("turn off the lights" leaves it out), so its cases say nothing now
    skipped = [c for c in cases if c["kind"] == "match" and c.get("entity_id") in offline]
    cases = [c for c in cases if c not in skipped]
    sem = asyncio.Semaphore(concurrency)

    async def one(c):
        async with sem:
            t0 = time.monotonic()
            try:
                plan = await asyncio.wait_for(planner(c["request"]), timeout)
                err = None
            except Exception as e:  # noqa: BLE001 - a failing case is reported, never stops the run
                plan, err = None, f"{type(e).__name__}: {e}"
            return c, plan, err, round((time.monotonic() - t0) * 1000)

    results = await asyncio.gather(*(one(c) for c in cases))
    rep = {"cases": len(cases), "match": 0, "agree": 0, "override": 0, "repeats": 0, "device": 0, "errors": 0,
           "asked": 0, "offline": len(skipped), "by_route": {}, "by_channel": {}, "disagree": [], "repeated": [], "ms": []}
    for c, plan, err, ms in results:
        rep["ms"].append(ms)
        if err:
            # a planner that fails or times out on a case is wrong on it: counted, never left out (leaving it out
            # would score a planner that fails on the hard cases higher)
            rep["errors"] += 1
            rep["disagree"].append({"id": c["id"], "request": c["request"], "error": err})
            if c["kind"] == "match":
                rep["match"] += 1
            elif c["kind"] != "device":
                rep["override"] += 1
                rep["repeats"] += 1
            continue
        if c["kind"] == "device":
            rep["device"] += 1
            continue
        same = same_request(plan, c, groups) if c["kind"] == "match" else repeats(plan, c)
        if c["kind"] == "match" and not same and any(same_action(o, c) for o in (plan or {}).get("offers") or []):
            rep["asked"] += 1           # it would ask "did you mean ...?" about the right thing: not right, but not wrong
        r = rep["by_route"].setdefault(c.get("route") or "?", {"match": 0, "agree": 0, "override": 0, "repeats": 0})
        ch = rep["by_channel"].setdefault(c.get("channel") or "?", {"cases": 0, "right": 0})
        ch["cases"] += 1
        ch["right"] += int(same if c["kind"] == "match" else not same)
        if c["kind"] == "match":
            rep["match"] += 1
            r["match"] += 1
            if same:
                rep["agree"] += 1
                r["agree"] += 1
            elif len(rep["disagree"]) < 25:
                rep["disagree"].append({"id": c["id"], "request": c["request"],
                                        "logged": {k: c.get(k) for k in ("entity_id", "action", "value")},
                                        "now": {k: (plan or {}).get(k) for k in ("entity_id", "action", "value")},
                                        **({"now_steps": len(steps_of(plan))} if len(steps_of(plan)) > 1 else {}),
                                        **({"asks": plan["answer"]} if (plan or {}).get("answer") else {})})
        else:
            rep["override"] += 1
            r["override"] += 1
            if same:
                rep["repeats"] += 1
                r["repeats"] += 1
                if len(rep["repeated"]) < 25:
                    rep["repeated"].append({"id": c["id"], "request": c["request"], "undone_by": c["override"]})
    ms = sorted(rep.pop("ms"))
    rep["p95_ms"] = ms[min(len(ms) - 1, int(0.95 * len(ms)))] if ms else None
    rep["agree_rate"] = round(rep["agree"] / rep["match"], 3) if rep["match"] else None
    rep["agree_90"] = [round(x, 3) for x in wilson(rep["agree"], rep["match"])] if rep["match"] else None
    rep["repeat_rate"] = round(rep["repeats"] / rep["override"], 3) if rep["override"] else None
    return rep


def compare(new, old):
    """Is a replay better, worse, or not distinguishable from an earlier one (e.g. against the frozen v1 set)?
    Only says better or worse when the 90% intervals don't overlap."""
    if not new.get("agree_90") or not old.get("agree_90"):
        return "not enough cases"
    lo_n, hi_n = new["agree_90"]
    lo_o, hi_o = old["agree_90"]
    if lo_n > hi_o:
        return "better"
    if hi_n < lo_o:
        return "worse"
    return "no clear difference"
