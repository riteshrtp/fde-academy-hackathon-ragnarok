"""Hybrid retrieval over clause-level chunks: BM25 + TF-IDF (word and bigram) fused with reciprocal rank,
metadata filters applied before ranking, and a small clause-aware re-ranker.

If sentence-transformers is installed and a model can be loaded, a dense ranker joins the fusion.
"""
import math
import os
import re

from rank_bm25 import BM25Okapi

STOP = set("a an the of to in on for is are was were be been it its this that these those and or if then than as at by with from what which who whom how when where do does did can could should would may will shall any all my your our i me we you they their there here not no yes".split())
SYN = {"report": ["intimate", "intimation", "intimated"], "reporting": ["intimation"], "tow": ["towing", "towed"], "hauled": ["towing"], "flatbed": ["towing", "tow"],
       "depreciation": ["depreciation"], "nil": ["nil", "zero"], "zero": ["nil"], "dep": ["depreciation"], "rc": ["registration", "certificate"], "book": ["registration", "certificate"],
       "digilocker": ["digilocker"], "photos": ["photographs"], "photo": ["photographs", "photograph"], "cashless": ["cashless", "network"], "update": ["update"],
       "claimed": ["claim"], "bonus": ["ncb", "bonus"], "ncb": ["bonus"], "deductible": ["deductible"], "cap": ["limit", "up to"], "limit": ["cap", "up to"]}


def toks(s):
    out = []
    for w in re.findall(r"[a-z0-9\u20b9]+(?:[.-][a-z0-9]+)*", (s or "").lower()):
        if w in STOP:
            continue
        out.append(w)
        out.extend(SYN.get(w, []))
        if w.endswith("s") and len(w) > 4:
            out.append(w[:-1])
    return out


CUES = [(r"chat (message|screenshot)|whatsapp|customer'?s chat", "chat"), (r"field note|surveyor wrote|handwritten", "note"), (r"recorded (helpline )?call|helpline call|call recording|on a call", "call"),
        (r"in writing|authori[sz]ed|authori[sz]ation|letter", "letter"), (r"\bfax\b", "note"), (r"garages? (are )?in the (cashless )?network|network garages|register", "register")]


class Index:
    rerank = True

    def __init__(self, chunks):
        self.chunks = chunks
        self.docs = [toks(c.text + " " + c.loc) for c in chunks]
        self.bm25 = BM25Okapi(self.docs) if self.docs else None
        self._tfidf = None
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            self._vec = TfidfVectorizer(tokenizer=lambda s: toks(s), lowercase=False, ngram_range=(1, 2), sublinear_tf=True, token_pattern=None)
            self._mat = self._vec.fit_transform([c.text + " " + c.loc for c in chunks])
            self._tfidf = True
        except Exception:
            self._tfidf = None
        self._dense = None
        if os.environ.get("USE_DENSE", "0") == "1":
            try:
                from sentence_transformers import SentenceTransformer
                self._st = SentenceTransformer(os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5"))
                self._emb = self._st.encode([c.text for c in chunks], normalize_embeddings=True)
                self._dense = True
            except Exception as e:
                print("dense ranker unavailable:", type(e).__name__)

    def search(self, query, k=5, allow=None, boost_clause=True):
        """allow(chunk) -> bool is the metadata filter, applied BEFORE ranking."""
        idx = [i for i, c in enumerate(self.chunks) if (allow is None or allow(c))]
        if not idx:
            return []
        q = toks(query)
        rankings = []
        sub = {i: n for n, i in enumerate(idx)}
        bm = self.bm25.get_scores(q)
        rankings.append(sorted(idx, key=lambda i: -bm[i]))
        if self._tfidf:
            qv = self._vec.transform([query])
            sims = (self._mat @ qv.T).toarray().ravel()
            rankings.append(sorted(idx, key=lambda i: -sims[i]))
        if self._dense:
            qe = self._st.encode([query], normalize_embeddings=True)[0]
            sc = self._emb @ qe
            rankings.append(sorted(idx, key=lambda i: -sc[i]))
        fused = {}
        for r in rankings:
            for rank, i in enumerate(r[:50]):
                fused[i] = fused.get(i, 0) + 1.0 / (60 + rank)
        # re-rank: clause ids named in the question and phrase overlap
        qset = set(q)
        ql = query.lower()
        for i in fused:
            c = self.chunks[i]
            overlap = len(qset & set(self.docs[i])) / (1 + math.log(1 + len(self.docs[i])))
            fused[i] += 0.002 * overlap
            if boost_clause:
                code = re.search(r"(?:clause|section|endorsement)\s+(\S+)", c.loc)
                if code and re.search(r"\b" + re.escape(code.group(1).lower()) + r"\b", ql):
                    fused[i] += 0.05
        if self.rerank:
            for i in fused:
                c = self.chunks[i]
                fused[i] += 0.0008 * (6 - min(c.meta.get("authority", 9), 6))  # binding documents outrank restatements of them
                cid = re.findall(r"CL-\d\d-\d{7}", query)
                if cid and (c.meta.get("claim") in cid or any(x in c.loc for x in cid)):
                    fused[i] += 0.02  # the question names this claim and the chunk belongs to it
                for cue, dtype in CUES:
                    if re.search(cue, ql) and c.meta.get("doc_type") == dtype:
                        fused[i] += 0.012
        order = sorted(fused, key=lambda i: -fused[i])
        if self.rerank:  # collapse near-identical chunks (the weekly bulletins repeat their reminders) so the top results are distinct
            seen, keep = set(), []
            for i in order:
                key = re.sub(r"\W+", " ", self.chunks[i].text.lower())[:90]
                if key in seen:
                    continue
                seen.add(key)
                keep.append(i)
            order = keep
        order = order[:k]
        return [(self.chunks[i], fused[i]) for i in order]
