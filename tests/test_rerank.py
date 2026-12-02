"""The numpy cross-encoder (rerank.py) against transformers' BertForSequenceClassification on a tiny random model
(tests/data/rerank, built with transformers and torch, saved the way the Hub's cross-encoder/ms-marco-MiniLM-L6-v2
is: bert.* weights, a pooler and a one-unit classifier)."""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "home_mind", "rootfs", "app"))
from homemind.rerank import CrossEncoder  # noqa: E402

DATA = os.path.join(HERE, "data", "rerank")
EXP = json.load(open(os.path.join(DATA, "expected.json")))
FAILS = []


def check(name, ok, info=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok or info is None else f"  {info}"))
    if not ok:
        FAILS.append(name)


ce = CrossEncoder(os.path.join(DATA, "model"))
ml = EXP["max_len"]
for e in EXP["pairs"]:
    ids, types = ce.pair(e["q"], e["p"], max_len=ml)
    check(f"pair: [CLS] question [SEP] passage [SEP] with token types ({e['q']})",
          ids == e["ids"] and types == e["types"], (ids, e["ids"]))
    got = ce.scores(e["q"], [e["p"]], max_len=ml)[0]
    check(f"score matches transformers ({e['q']})", abs(got - e["logit"]) < 1e-4, (got, e["logit"]))

q = "salmon egg"
ps = [e["p"] for e in EXP["pairs"]]
one = [ce.scores(q, [p], max_len=ml)[0] for p in ps]
many = ce.scores(q, ps, max_len=ml)
check("a padded batch scores each passage as it scores alone",
      all(abs(a - b) < 1e-4 for a, b in zip(one, many)), (one, many))
check("logits differ between passages (the model reads them)", len({round(x, 3) for x in many}) == len(many), many)
ids, types = ce.pair(q, "salmon " * 500, max_len=ml)
check("a long passage is cut to the length limit, still ending in [SEP]",
      len(ids) == ml and ids[-1] == ce.tok.sep and types.count(0) == len(ce.pair(q, "")[0]) - 1, len(ids))
ids, _ = ce.pair(q, "x", max_len=10_000)
check("never longer than the model's positions", len(ids) <= ce.max_pos)
check("no passages, no scores", ce.scores(q, []) == [])

bad = tempfile.mkdtemp()
for f in ("config.json", "vocab.txt"):
    with open(os.path.join(DATA, "model", f)) as src, open(os.path.join(bad, f), "w") as dst:
        dst.write(src.read())
from homemind.wikisense import read_safetensors  # noqa: E402
import numpy as np  # noqa: E402
import struct  # noqa: E402
arr = np.zeros((2, 2), dtype="<f4")
head = json.dumps({"bert.embeddings.word_embeddings.weight": {"dtype": "F32", "shape": [2, 2],
                                                              "data_offsets": [0, arr.nbytes]}}).encode()
with open(os.path.join(bad, "model.safetensors"), "wb") as f:
    f.write(struct.pack("<Q", len(head)) + head + arr.tobytes())
try:
    CrossEncoder(bad)
    check("a model without a classifier is refused", False)
except ValueError as e:
    check("a model without a classifier is refused", "pooler" in str(e) or "classifier" in str(e), str(e))

if FAILS:
    print(f"{len(FAILS)} FAILED")
    sys.exit(1)
print("RERANK OK")
