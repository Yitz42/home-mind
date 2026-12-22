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
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .wikisense import WordPiece, _gelu, _ln, _softmax, read_safetensors

MAX_LEN = 256          # question plus passage, in tokens
MAX_Q = 64
GROUP_TOKENS = 450     # tokens (padding counted) scored together: more no longer fits the processor's cache
KEEP_SCORES = 2000     # question and passage pairs whose score is kept
WORKERS = max(1, min(4, os.cpu_count() or 1))
_pool, _pool_lock = None, threading.Lock()


def _workers():
    """The threads that score groups of passages, shared by every question (made on first use)."""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="rerank")
    return _pool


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
        self.path = os.path.join(model_dir, "model.safetensors")
        self.w = {k[5:] if k.startswith("bert.") else k: v for k, v in w.items()}
        for need in ("embeddings.word_embeddings.weight", "pooler.dense.weight", "classifier.weight"):
            if need not in self.w:
                raise ValueError(f"not a BERT sequence-classification model (no {need})")
        self._cache = {}
        self._prep = None
        self._scored, self._lock = OrderedDict(), threading.Lock()

    def _g(self, name):
        a = self._cache.get(name)
        if a is None:
            a = self._cache[name] = np.asarray(self.w[name], dtype=np.float32)
        return a

    def _prepare(self):
        if self._prep is not None:
            return self._prep
        g = self._g
        emb = (
            self.w["embeddings.word_embeddings.weight"],
            np.ascontiguousarray(g("embeddings.position_embeddings.weight")),
            np.ascontiguousarray(g("embeddings.token_type_embeddings.weight")),
            np.ascontiguousarray(g("embeddings.LayerNorm.weight")),
            np.ascontiguousarray(g("embeddings.LayerNorm.bias")),
        )
        layers = []
        for i in range(self.layers):
            L = f"encoder.layer.{i}."
            qkv_w = np.ascontiguousarray(np.concatenate([
                g(L + "attention.self.query.weight"),
                g(L + "attention.self.key.weight"),
                g(L + "attention.self.value.weight"),
            ], axis=0).T)
            qkv_b = np.ascontiguousarray(np.concatenate([
                g(L + "attention.self.query.bias"),
                g(L + "attention.self.key.bias"),
                g(L + "attention.self.value.bias"),
            ], axis=0))
            layers.append((
                qkv_w, qkv_b,
                np.ascontiguousarray(g(L + "attention.output.dense.weight").T),
                np.ascontiguousarray(g(L + "attention.output.dense.bias")),
                np.ascontiguousarray(g(L + "attention.output.LayerNorm.weight")),
                np.ascontiguousarray(g(L + "attention.output.LayerNorm.bias")),
                np.ascontiguousarray(g(L + "intermediate.dense.weight").T),
                np.ascontiguousarray(g(L + "intermediate.dense.bias")),
                np.ascontiguousarray(g(L + "output.dense.weight").T),
                np.ascontiguousarray(g(L + "output.dense.bias")),
                np.ascontiguousarray(g(L + "output.LayerNorm.weight")),
                np.ascontiguousarray(g(L + "output.LayerNorm.bias")),
            ))
        head = (
            np.ascontiguousarray(g("pooler.dense.weight").T),
            np.ascontiguousarray(g("pooler.dense.bias")),
            np.ascontiguousarray(g("classifier.weight").T),
            np.ascontiguousarray(g("classifier.bias")),
        )
        self._prep = (emb, layers, head)
        return self._prep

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

    def _run_batch(self, pairs):
        n = max(len(i) for i, _ in pairs)
        B = len(pairs)
        ids = np.zeros((B, n), dtype=np.int64)
        types = np.zeros((B, n), dtype=np.int64)
        mask = np.zeros((B, n), dtype=np.float32)
        has_pad = False
        for b, (i, t) in enumerate(pairs):
            li_len = len(i)
            ids[b, :li_len], types[b, :len(t)], mask[b, :li_len] = i, t, 1.0
            if li_len < n:
                has_pad = True
        (we, pe, tte, eln_g, eln_b), layers, (pw, pb, cw, cb) = self._prepare()
        x = np.asarray(we[ids], dtype=np.float32) + pe[:n][None] + tte[types]
        x = _ln(x, eln_g, eln_b, self.eps)
        h = self.heads
        d = x.shape[-1]
        dk = d // h
        scale = np.float32(1.0 / np.sqrt(dk))
        add = ((np.float32(1.0) - mask) * np.float32(-1e9))[:, None, None, :] if has_pad else None
        bn = B * n
        last_idx = len(layers) - 1
        cls = None
        for li, (qkv_w, qkv_b, ao_w, ao_b, aln_g, aln_b, int_w, int_b, out_w, out_b, oln_g, oln_b) in enumerate(layers):
            x2d = x.reshape(bn, d)
            if li == last_idx:
                # Pooler only reads token 0 ([CLS]): compute Q, attention, output, and FFN for [CLS] only.
                x0 = x[:, 0]
                q = (x0 @ qkv_w[:, :d] + qkv_b[:d]).reshape(B, h, 1, dk)
                kv = (x2d @ qkv_w[:, d:] + qkv_b[d:]).reshape(B, n, 2, h, dk)
                k = kv[:, :, 0].transpose(0, 2, 1, 3)
                v = kv[:, :, 1].transpose(0, 2, 1, 3)
                s = q @ k.transpose(0, 1, 3, 2)
                s *= scale
                if add is not None:
                    s += add
                s = _softmax(s)
                a0 = (s @ v).transpose(0, 2, 1, 3).reshape(B, d)
                c = _ln(a0 @ ao_w + ao_b + x0, aln_g, aln_b, self.eps)
                m = _gelu(c @ int_w + int_b)
                cls = _ln(m @ out_w + out_b + c, oln_g, oln_b, self.eps)
            else:
                qkv = (x2d @ qkv_w + qkv_b).reshape(B, n, 3, h, dk)
                q = qkv[:, :, 0].transpose(0, 2, 1, 3)
                k = qkv[:, :, 1].transpose(0, 2, 1, 3)
                v = qkv[:, :, 2].transpose(0, 2, 1, 3)
                s = q @ k.transpose(0, 1, 3, 2)
                s *= scale
                if add is not None:
                    s += add
                s = _softmax(s)
                a2d = (s @ v).transpose(0, 2, 1, 3).reshape(bn, d)
                x2d = _ln(a2d @ ao_w + ao_b + x2d, aln_g, aln_b, self.eps)
                m = _gelu(x2d @ int_w + int_b)
                x = _ln(m @ out_w + out_b + x2d, oln_g, oln_b, self.eps).reshape(B, n, d)
        pooled = np.tanh((cls if cls is not None else x[:, 0]) @ pw + pb)
        logits = pooled @ cw + cb
        return [float(v) for v in logits[:, 0]]

    def scores(self, question, passages, max_len=MAX_LEN):
        """One relevance logit per passage, in the passages' order. A pair scored before is not scored again: a
        household asks the same questions over mostly the same notes every day (0.82)."""
        keys = [(question or "", max_len, p or "") for p in passages]
        with self._lock:
            got = {k: self._scored[k] for k in keys if k in self._scored}
            for k in got:
                self._scored.move_to_end(k)
        todo = [k for k in dict.fromkeys(keys) if k not in got]
        if todo:
            got.update(zip(todo, self._score(question, [k[2] for k in todo], max_len)))
            with self._lock:
                self._scored.update((k, got[k]) for k in todo)
                while len(self._scored) > KEEP_SCORES:
                    self._scored.popitem(last=False)
        return [got[k] for k in keys]

    def _score(self, question, passages, max_len):
        """Passages of a like length are scored together, about GROUP_TOKENS at a time, and the groups side by side on
        the processor's cores: numpy lets go of Python's lock while it computes, and BLAS itself runs one thread
        (homemind/__init__.py), which for matrices this small is quicker than BLAS splitting each one up."""
        # Tokenize the question once instead of once per passage
        max_len = min(max_len, self.max_pos)
        q = self._pieces(question)[:MAX_Q]
        q_head = [self.tok.cls] + q + [self.tok.sep]
        q_types = [0] * len(q_head)
        p_lim = max(0, max_len - len(q_head) - 1)
        pairs = []
        for p in passages:
            pt = self._pieces(p)[:p_lim]
            pairs.append((q_head + pt + [self.tok.sep], q_types + [1] * (len(pt) + 1)))
        groups, longest = [], 0
        for idx in sorted(range(len(pairs)), key=lambda i: -len(pairs[i][0])):
            n = len(pairs[idx][0])
            if groups and longest * (len(groups[-1]) + 1) <= GROUP_TOKENS and n * 1.4 >= longest:
                groups[-1].append(idx)
            else:
                groups.append([idx])
                longest = n
        self._prepare()
        run = lambda g: self._run_batch([pairs[idx] for idx in g])
        done = _workers().map(run, groups) if len(groups) > 1 and WORKERS > 1 else map(run, groups)
        out = [0.0] * len(pairs)
        for g, vals in zip(groups, done):
            for idx, val in zip(g, vals):
                out[idx] = val
        return out
