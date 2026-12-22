"""Speech-to-text near misses, made WITHOUT the app's own matcher: real English words whose CMU-dictionary phonemes are
close to the word that was said, weighted by how common they are (a recogniser prefers common words). The app only uses
metaphone + letters, so the test isn't marking its own homework. Cached in stt_neighbors.json."""
import gzip, json, math, os, random, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "stt_neighbors.json")
V = set("AA AE AH AO AW AY EH ER EY IH IY OW OY UH UW".split())
CLS = [set("P B".split()), set("T D".split()), set("K G".split()), set("F V".split()), set("S Z".split()),
       set("SH ZH CH JH".split()), set("TH DH".split()), set("M N NG".split()), set("L R".split()), set("W Y HH".split())]
NEAR = [("B", "V"), ("P", "F"), ("T", "TH"), ("D", "DH"), ("S", "SH"), ("ER", "R"), ("S", "TH"), ("F", "TH"), ("T", "K")]


def sub(a, b):
    if a == b:
        return 0
    if a in V and b in V:
        return 0.35
    if any(a in c and b in c for c in CLS):
        return 0.35
    if (a, b) in NEAR or (b, a) in NEAR:
        return 0.5
    return 1.0


def dist(a, b):
    p = [0]
    for y in b:
        p.append(p[-1] + (0.5 if y in V else 0.8))
    for x in a:
        q = [p[0] + (0.5 if x in V else 0.8)]
        for j, y in enumerate(b):
            q.append(min(p[j] + sub(x, y), p[j + 1] + (0.5 if x in V else 0.8), q[j] + (0.5 if y in V else 0.8)))
        p = q
    return p[-1]


def build(words):
    sys.path.insert(0, os.path.join(HERE, "ext", "x"))
    import msgpack
    d = {}
    for line in open(os.path.join(HERE, "ext/x/cmudict/data/cmudict.dict"), encoding="utf-8"):
        w, *ph = line.split("#")[0].split()
        if "(" in w or not re.fullmatch(r"[a-z]+", w):
            continue
        d[w] = [re.sub(r"\d", "", x) for x in ph]
    raw = msgpack.unpackb(gzip.open(os.path.join(HERE, "ext/x/wordfreq/data/large_en.msgpack.gz")).read(), raw=False)
    freq = {}
    for i, b in enumerate(raw[1:]):
        for w in b:
            freq[w] = 10 ** (-i / 100)
    common = sorted((w for w in d if freq.get(w, 0) > 2e-6), key=lambda w: -freq[w])
    out = {}
    for w in words:
        if w not in d:
            continue
        s = []
        for c in common:
            if c == w or c.rstrip("s") == w.rstrip("s") or abs(len(d[c]) - len(d[w])) > 3 or len(c) < 3:
                continue
            x = dist(d[w], d[c]) / max(len(d[w]), 3)
            if x <= 0.42:
                s.append((round(x, 3), c, freq[c]))
        s.sort(key=lambda r: r[0] * 6 - 0.35 * math.log10(r[2]))
        out[w] = [[c, x] for x, c, _ in s[:14]]
    return out


# mishearings that are real: from the live house log, and names no dictionary has
FIXED = {"bedroom": [["better", 0.3], ["veteran", 0.3], ["bed room", 0.1]], "cozmo": [["cosmo", 0.05], ["cosmos", 0.1]],
         "desk": [["desktop", 0.3]]}


def neighbors(words):
    have = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    miss = sorted({w for w in words if w not in have})
    if miss:
        got = build(miss)
        for w in miss:
            have[w] = got.get(w, [])
        json.dump(have, open(CACHE, "w"), indent=0, sort_keys=True)
    for w, extra in FIXED.items():
        if w in have:
            have[w] = have[w] + [e for e in extra if e[0] not in {c for c, _ in have[w]}]
    return have


def mishear(rnd, word, table):
    c = table.get(word) or []
    if not c:
        return None
    ws = [math.exp(-x * 9) for _, x in c]
    return rnd.choices([w for w, _ in c], ws)[0]
