"""Builds tests/data/rerank: a tiny random BertForSequenceClassification (num_labels=1) saved like the Hub's
cross-encoder/ms-marco-MiniLM-L6-v2, and the logits transformers gives for some (question, passage) pairs."""
import json, os, shutil, sys
import torch
from transformers import BertConfig, BertForSequenceClassification
HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
OUT = os.path.join(HERE, "rerank")
sys.path.insert(0, os.path.join(HERE, "..", "..", "home_mind", "rootfs", "app"))
shutil.copy(os.path.join(HERE, "wikisense", "model", "vocab.txt"), os.path.join(OUT, "model", "vocab.txt"))
vocab = open(os.path.join(OUT, "model", "vocab.txt")).read().split("\n")
torch.manual_seed(7)
cfg = BertConfig(vocab_size=len([v for v in vocab if v]), hidden_size=32, num_hidden_layers=2, num_attention_heads=4,
                 intermediate_size=64, max_position_embeddings=64, num_labels=1, hidden_act="gelu")
m = BertForSequenceClassification(cfg).eval()
with torch.no_grad():
    for p in m.parameters():
        p.add_(torch.randn_like(p) * 0.4)
m.save_pretrained(os.path.join(OUT, "model"), safe_serialization=True)
for extra in ("pytorch_model.bin",):
    pth = os.path.join(OUT, "model", extra)
    if os.path.exists(pth):
        os.remove(pth)
from homemind.rerank import CrossEncoder
ce = CrossEncoder(os.path.join(OUT, "model"))
pairs = [("salmon egg", "Salmon eggs are laid in gravel."), ("cafe safety", "A cafe is a small restaurant!"),
         ("Who was first?", "The first woman in space was a cosmonaut, and the salmon egg came later.")]
exp = []
for q, p in pairs:
    ids, types = ce.pair(q, p, max_len=40)
    with torch.no_grad():
        out = m(input_ids=torch.tensor([ids]), token_type_ids=torch.tensor([types]),
                attention_mask=torch.ones(1, len(ids), dtype=torch.long)).logits[0, 0].item()
    exp.append({"q": q, "p": p, "ids": ids, "types": types, "logit": out})
json.dump({"max_len": 40, "pairs": exp}, open(os.path.join(OUT, "expected.json"), "w"), indent=1)
print(os.listdir(os.path.join(OUT, "model")), [round(e["logit"], 5) for e in exp])
print("numpy:", [round(x, 5) for x in ce.scores(pairs[0][0], [pairs[0][1]], max_len=40)], [round(ce.scores(q, [p], max_len=40)[0], 5) for q, p in pairs], [round(x, 5) for x in ce.scores("salmon egg", [p for _, p in pairs], max_len=40)])
