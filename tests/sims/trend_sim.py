"""How often would Trends show a link between things that have nothing to do with each other? (homemind/trends.py)

Each simulated home has 12 measures of a person, 18 of the house and the weather, with drifts, slow swings, whole numbers
and missing days, none of them related. Counts the homes that would be shown any pair, next to what plain correlation would
do, and how often a real link is found.

  python tests/sims/trend_sim.py [--homes 60] [--gate]
"""
import argparse
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "home_mind", "rootfs", "app"))
from homemind import trends as T  # noqa: E402


def ar(rng, n, phi):
    x = np.zeros(n)
    for i in range(1, n):
        x[i] = phi * x[i - 1] + rng.standard_normal()
    return x


def measure(rng, n):
    k = rng.integers(4)
    x = ar(rng, n, .3) if k == 0 else ar(rng, n, .7) if k == 1 else np.cumsum(rng.standard_normal(n)) if k == 2 else \
        ar(rng, n, .4) + rng.normal() * 6 * np.arange(n) / n
    if rng.random() < .4:
        x = np.round(x)
    miss = rng.random(n) < rng.choice([0, .2, .5])
    return [None if m else float(v) for v, m in zip(x, miss)]


def home(cols):
    ms = [{"key": k, "label": k, "unit": "", "group": k[0], "kind": None} for k in cols]
    return {"measures": ms, "values": cols}


def plain(tab):
    """What ordinary correlation, with the usual 5% line for each pair, would have shown."""
    v = {k: np.array([np.nan if x is None else x for x in xs], dtype=float) for k, xs in tab["values"].items()}
    return any(t and t[1] < .05 for a in v if a[0] == "a" for b in v if b[0] == "b" for t in [T.correlate(v[a], v[b])])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--homes", type=int, default=60)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--gate", action="store_true", help="exit 1 when over 7%% of unrelated homes are shown a pair")
    o = ap.parse_args()
    rng, bad = np.random.default_rng(o.seed), False
    for n in (49, 120):
        false = naive = found = 0
        for _ in range(o.homes):
            tab = home({**{f"a{i}": measure(rng, n) for i in range(12)}, **{f"b{i}": measure(rng, n) for i in range(18)}})
            false += bool(T.together(tab)["pairs"])
            naive += plain(tab)
            x = ar(rng, n, .5)
            y = .7 * x / x.std() + rng.standard_normal(n) * math.sqrt(1 - .49)
            tab["values"]["a0"], tab["values"]["b0"] = list(map(float, x)), list(map(float, y))
            found += any({p["a"], p["b"]} == {"a0", "b0"} for p in T.together(tab)["pairs"])
        print(f"{n} days: homes with nothing related that are shown a pair: {false}/{o.homes} (plain correlation: {naive}/{o.homes}); "
              f"a strong real link found: {found}/{o.homes}")
        bad = bad or false > .07 * o.homes
    sys.exit(1 if o.gate and bad else 0)


if __name__ == "__main__":
    main()
