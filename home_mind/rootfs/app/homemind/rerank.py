"""A cross-encoder reranker in numpy (0.59.0): reads the question and one passage together and scores how well the
passage answers it. The model is cross-encoder/ms-marco-MiniLM-L6-v2 (a 6-layer MiniLM, BERT's design, trained on MS
MARCO question-passage pairs), so it judges "does this answer the question", which word counts and superlative rules
only approximate. Same parts as wikisense.py: BERT's WordPiece tokenizer from vocab.txt and the weights read straight
from model.safetensors; no torch or onnx in the image.

  input   [CLS] question [SEP] passage [SEP], token types 0 then 1, at most MAX_LEN tokens (the passage is cut)
  output  BERT's pooler (tanh of a dense layer on [CLS]) and one linear unit: a relevance logit, higher is better

The passages of one question are scored in one padded batch.
"""
import json
import os

import numpy as np

from .wikisense import WordPiece, _gelu, _ln, read_safetensors

MAX_LEN = 256          # question plus passage, in tokens
MAX_Q = 64


class CrossEncoder:
    def __init__(self, model_dir):
        with open(os.path.join(model_dir, "config.json")) as f:
            cfg = json.load(f)
        self.heads = cfg.get("num_attention_heads", 12)
        self.layers = cfg.get("num_hidden_layers", 6)
        self.eps = float(cfg.get("layer_norm_eps", 1e-12))
        self.max_pos = int(cfg.get("max_position_embeddings", 512))
        self.tok = WordPiece(os.path.join(model_dir, "vocab.txt"))
        w = read_safetensors(os.path.join(model_dir, "model.safetensors"))
        self.w = {k[5:] if k.startswith("bert.") else k: v for k, v in w.items()}
        for need in ("embeddings.word_embeddings.weight", "pooler.dense.weight", "classifier.weight"):
            if need not in self.w:
                raise ValueError(f"not a BERT sequence-classification model (no {need})")
        self._cache = {}

    def _g(self, name):
        a = self._cache.get(name)
        if a is None:
            a = self._cache[name] = np.asarray(self.w[name], dtype=np.float32)
        return a

    def _pieces(self, text):
        return [i for w in self.tok._basic(text or "") for i in self.tok._piece(w)]

    def pair(self, question, passage, max_len=MAX_LEN):
        """Token ids and types for one (question, passage) pair."""
        max_len = min(max_len, self.max_pos)
        q = self._pieces(question)[:MAX_Q]
        p = self._pieces(passage)[:max(0, max_len - 3 - len(q))]
        ids = [self.tok.cls] + q + [self.tok.sep] + p + [self.tok.sep]
        types = [0] * (len(q) + 2) + [1] * (len(p) + 1)
        return ids, types

    def scores(self, question, passages, max_len=MAX_LEN):
        """One relevance logit per passage, in the passages' order."""
        if not passages:
            return []
        pairs = [self.pair(question, p, max_len) for p in passages]
        n = max(len(i) for i, _ in pairs)
        B = len(pairs)
        ids = np.zeros((B, n), dtype=np.int64)
        types = np.zeros((B, n), dtype=np.int64)
        mask = np.zeros((B, n), dtype=np.float32)
        for b, (i, t) in enumerate(pairs):
            ids[b, :len(i)], types[b, :len(t)], mask[b, :len(i)] = i, t, 1.0
        g = self._g
        x = g("embeddings.word_embeddings.weight")[ids] + g("embeddings.position_embeddings.weight")[:n][None] + \
            g("embeddings.token_type_embeddings.weight")[types]
        x = _ln(x, g("embeddings.LayerNorm.weight"), g("embeddings.LayerNorm.bias"), self.eps)
        h = self.heads
        d = x.shape[-1]
        dk = d // h
        scale = np.float32(1.0 / np.sqrt(dk))
        add = ((1.0 - mask) * np.float32(-1e9))[:, None, None, :]          # padding gets no attention
        for i in range(self.layers):
            L = f"encoder.layer.{i}."

            def lin(t, name):
                return t @ g(L + name + ".weight").T + g(L + name + ".bias")
            q = lin(x, "attention.self.query").reshape(B, n, h, dk).transpose(0, 2, 1, 3)
            k = lin(x, "attention.self.key").reshape(B, n, h, dk).transpose(0, 2, 1, 3)
            v = lin(x, "attention.self.value").reshape(B, n, h, dk).transpose(0, 2, 1, 3)
            s = (q @ k.transpose(0, 1, 3, 2)) * scale + add
            s = np.exp(s - s.max(-1, keepdims=True))
            s /= s.sum(-1, keepdims=True)
            a = (s @ v).transpose(0, 2, 1, 3).reshape(B, n, d)
            x = _ln(lin(a, "attention.output.dense") + x, g(L + "attention.output.LayerNorm.weight"),
                    g(L + "attention.output.LayerNorm.bias"), self.eps)
            m = _gelu(lin(x, "intermediate.dense"))
            x = _ln(lin(m, "output.dense") + x, g(L + "output.LayerNorm.weight"), g(L + "output.LayerNorm.bias"),
                    self.eps)
        pooled = np.tanh(x[:, 0] @ g("pooler.dense.weight").T + g("pooler.dense.bias"))
        logits = pooled @ g("classifier.weight").T + g("classifier.bias")
        return [float(v) for v in logits[:, 0]]
