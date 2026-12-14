"""PyTorch-free runtime for shipping: onnxruntime + tokenizers + numpy, reading the bundle made by export_onnx.

Same ranking as the training code: fusion of the retriever (CLS embedding, cosine) and the reranker over the
retriever's top-k (z-scored, 1:1), and the RL cut policy (a 2-layer MLP) choosing how many candidates to show.
"""
import json
import os
from pathlib import Path

import numpy as np

from .cutfeat import CUTS, cut_features


def bundle_dir():
    """ELEM_RANK_LITE, else the bundle shipped inside the package, else the repo's dist/ folder."""
    for p in (os.environ.get("ELEM_RANK_LITE"), Path(__file__).parent / "models-lite",
              Path(__file__).resolve().parent.parent / "dist" / "models-lite"):
        if p and (Path(p) / "lite.json").exists():
            return Path(p)
    return None


class LiteRanker:
    name = "fusion-lite"

    def __init__(self, home=None):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.home = Path(home or bundle_dir())
        self.cfg = json.loads((self.home / "lite.json").read_text())
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        self.bi = ort.InferenceSession(str(self.home / "bi.onnx"), so, providers=["CPUExecutionProvider"])
        self.ce = ort.InferenceSession(str(self.home / "ce.onnx"), so, providers=["CPUExecutionProvider"])
        self.tb = Tokenizer.from_file(str(self.home / "bi_tokenizer.json"))
        self.tc = Tokenizer.from_file(str(self.home / "ce_tokenizer.json"))
        for t, n in ((self.tb, self.cfg["bi_max_len"]), (self.tc, self.cfg["ce_max_len"])):
            t.enable_truncation(max_length=n)
            t.enable_padding(pad_id=0, pad_token="[PAD]")
        self.k, self.cache, self.policies = self.cfg["k"], {}, {}

    def _run(self, sess, encs):
        feed = {"input_ids": np.array([e.ids for e in encs], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encs], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in encs], dtype=np.int64)}
        return sess.run(None, feed)[0]

    def embed(self, texts, bs=64):
        out = []
        for i in range(0, len(texts), bs):
            v = self._run(self.bi, self.tb.encode_batch(texts[i:i + bs]))
            out.append(v / np.linalg.norm(v, axis=1, keepdims=True).clip(1e-12))
        return np.concatenate(out) if out else np.zeros((0, 384), np.float32)

    VEC_CAP = 8192      # per-element vectors kept (about 1.5 KB each)

    def first(self, query, docs, key):
        """Retriever scores. Default (as in 0.3.2): one embedding batch per page, cached under `key`; with the int8
        model a vector then depends a little on its batch neighbours. per_element=True: each element is embedded
        alone and cached by its text across pages, so a vector never depends on the page around it and an element
        seen before is free. On 1,500 held-out queries (388 unseen pages) hit@1 0.877 vs 0.881 (McNemar p = 0.31),
        embedding 7.8x faster, top-1 differs on 9% of queries."""
        if getattr(self, "per_element", False):
            vec = self.__dict__.setdefault("vec", {})
            for d in dict.fromkeys(docs):
                if d in vec:
                    vec[d] = vec.pop(d)          # most recently used last
                else:
                    vec[d] = self.embed([d])[0]
            m = np.stack([vec[d] for d in docs]) if docs else np.zeros((0, 384), np.float32)
            while len(vec) > self.VEC_CAP:       # after the stack: a page larger than the cap still ranks
                vec.pop(next(iter(vec)))
        else:
            if key not in self.cache:
                self.cache = dict(list(self.cache.items())[-64:])
                self.cache[key] = self.embed(docs)
            m = self.cache[key]
        return m @ self.query_vec(query)

    def query_vec(self, query):
        """A query is always embedded alone, so caching it changes nothing but time."""
        qc = self.__dict__.setdefault("qcache", {})
        if query not in qc:
            if len(qc) >= 256:
                qc.pop(next(iter(qc)))
            qc[query] = self.embed([self.cfg["query_prefix"] + query])[0]
        return qc[query]

    def logits(self, query, docs, bs=64):
        return np.concatenate([self._run(self.ce, self.tc.encode_batch([(query, d) for d in docs[i:i + bs]]))
                               for i in range(0, len(docs), bs)])

    def rank(self, query, docs, key):
        """Fusion scores for every doc (outside the retriever's top-k: below, in retriever order) and the reranker
        logits over the top-k, for the cut policy."""
        s1 = self.first(query, docs, key)
        top = np.argsort(-s1)[: self.k]
        lg = self.logits(query, [docs[i] for i in top])
        z = lambda x: (x - x.mean()) / (x.std() + 1e-6)
        out = s1 - s1.max() - 1000.0
        out[top] = z(lg) + z(s1[top])
        return out, lg

    def cut(self, lg, lam):
        if lam not in self.policies:
            f = self.home / f"cut_{lam}.npz"
            if not f.exists():
                return None
            self.policies[lam] = dict(np.load(f))
        w = self.policies[lam]
        x = cut_features(np.sort(lg)[::-1])
        h = np.maximum(0, w["net_0_weight"] @ x + w["net_0_bias"])
        return CUTS[int(np.argmax(w["net_2_weight"] @ h + w["net_2_bias"]))]


class GroupMatcher:
    """Matches a phrase ("jobs listed", "todo items in the list") to one of a page's repeated groups. A small embedding
    model (33 MB int8) fine-tuned on Haiku-written phrasings of real pages' groups; evaluated on whole sites it never saw:
    76% top-1
    overall and 96% on the half of the cases where its margin over the second-best group is at least MARGIN. Below the margin
    the caller must not trust it."""
    PREFIX = "Represent this sentence for searching relevant passages: "
    MARGIN = 0.11
    FLOOR = 0.40        # the best group must also match the phrase in absolute terms: "cart badge" names no group

    def __init__(self, home=None):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.home = Path(home or bundle_dir())
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        self.sess = ort.InferenceSession(str(self.home / "grp.onnx"), so, providers=["CPUExecutionProvider"])
        self.tok = Tokenizer.from_file(str(self.home / "grp_tokenizer.json"))
        self.tok.enable_truncation(max_length=64)
        self.tok.enable_padding(pad_id=0, pad_token="[PAD]")

    @staticmethod
    def available(home=None):
        return (Path(home or bundle_dir()) / "grp.onnx").exists()

    def embed(self, texts):
        encs = self.tok.encode_batch(texts)
        feed = {"input_ids": np.array([e.ids for e in encs], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encs], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in encs], dtype=np.int64)}
        v = self.sess.run(None, feed)[0]
        return v / np.linalg.norm(v, axis=1, keepdims=True).clip(1e-12)

    def scores(self, phrase, docs):
        return self.embed(docs) @ self.embed([self.PREFIX + phrase])[0]

    def best(self, phrase, docs):
        """(index, margin) of the best doc, or (None, 0) when even the best one matches the phrase too weakly (a phrase that
        names none of the groups). margin = its score minus the next best (its own score when there is only one doc)."""
        if not docs:
            return None, 0.0
        s = self.scores(phrase, docs)
        o = np.argsort(-s)
        if s[o[0]] < self.FLOOR:
            return None, 0.0
        return int(o[0]), float(s[o[0]] - (s[o[1]] if len(o) > 1 else 0.0))
