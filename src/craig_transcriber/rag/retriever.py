"""
One search: meaning (embeddings) and exact words (BM25), merged by
reciprocal rank fusion, then reordered by the cross-encoder reranker.

The story chat searches the story only (notes, sheets, transcripts). The rules
chat searches the rulebooks and rules, plus the story so it can tie a rule or a
monster to what happened at the table; at most `story_share` of its passages
come from the story, so transcripts can't crowd out the books.

A focus (files picked in the chat: some sessions, some books) narrows each
collection it names: focusing the rules chat on two books leaves the other
books out but still reads the whole story; focusing it on a session too
narrows the story side to that session.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from .chunking import Passage
from .config import RetrievalConfig
from .index import Index
from .models import Embedder, Reranker

RRF_K = 60  # the usual constant: rank 1 scores 1/61, rank 10 scores 1/70
# Facts the group settled from a session's notes (settle.py) are the final word on what happened:
# they rank above a transcript passage that matches as well. The notes themselves complete the
# transcript (right names, what it missed), so they rank a little above it too.
KIND_WEIGHT = {"settled": 1.3}
NOTES_WEIGHT = 1.15
NOTE_KINDS = ("md", "txt", "pdf", "docx", "html")


def weight(p: Passage) -> float:
    if p.kind in NOTE_KINDS and p.collection != "rules" and "/sessions/" in f"/{p.doc_id}":
        return NOTES_WEIGHT
    return KIND_WEIGHT.get(p.kind, 1.0)


@dataclass
class Hit:
    passage: Passage
    score: float                 # what the ranking used: rerank score, else fused score
    dense: float | None = None   # cosine similarity
    keyword: float | None = None # BM25
    rerank: float | None = None  # 0..1
    query: str = ""

    def as_source(self, n: int) -> dict:
        p = self.passage
        return {
            "n": n, "id": p.id, "doc_id": p.doc_id, "title": p.title, "kind": p.kind,
            "collection": p.collection, "heading": p.heading, "location": p.location, "text": p.text,
            "score": round(self.score, 4),
            "dense": None if self.dense is None else round(self.dense, 4),
            "keyword": None if self.keyword is None else round(self.keyword, 3),
            "rerank": None if self.rerank is None else round(self.rerank, 4),
            "query": self.query,
        }


class Retriever:
    def __init__(self, cfg: RetrievalConfig, index: Index, embedder: Embedder,
                 reranker: Reranker | None, expand: Callable[[str], str] | None = None,
                 story_share: float = 0.5, focus: list[str] | None = None):
        self.cfg = cfg
        self.expand = expand      # extra words for the keyword search (other spellings of names)
        self.index = index
        self.embedder = embedder
        self.reranker = reranker
        self.story_share = story_share
        self.focus = index.of_docs(focus) if focus else None   # passages of the files picked

    def _among(self, collection: str | None) -> np.ndarray | None:
        """The passages one search may use: the collection, narrowed by the focus where it names any."""
        mask = self.index.among(collection)
        if self.focus is None:
            return mask
        narrowed = self.focus if mask is None else self.focus & mask
        return narrowed if narrowed.any() else mask

    def search(self, query: str, k: int, query_vec: np.ndarray | None = None,
               scope: str | None = None) -> list[Hit]:
        """scope: None searches everything, "story" leaves the rulebooks out, "rules" is rules first."""
        return self.search_many([query], k, scope, {query: query_vec} if query_vec is not None else None)[0]

    def search_many(self, queries: list[str], k: int, scope: str | None = None,
                    vecs: dict[str, np.ndarray] | None = None) -> list[list[Hit]]:
        """Several searches at once, as search() does each: the questions embedded together, and every passage
        found for any of them reranked in one go. `vecs`: the vectors of those embedded already."""
        if not self.index.passages:
            return [[] for _ in queries]
        vecs = dict(vecs or {})
        new = [q for q in dict.fromkeys(queries) if q not in vecs]
        if new:
            vecs |= dict(zip(new, self.embedder.encode(new, query=True)))
        half = max(4, self.cfg.candidates // 2)
        parts = [("rules", self.cfg.candidates), ("story", half)] if scope == "rules" else [(scope, self.cfg.candidates)]
        lists = [[self._shortlist(q, vecs[q], self._among(part), n) for part, n in parts] for q in queries]
        self._rerank([(q, shortlist) for q, found in zip(queries, lists) for shortlist in found])
        return [self._share(*(x[:k] for x in found), k) if scope == "rules" else found[0][:k] for found in lists]

    def _share(self, rules: list[Hit], story: list[Hit], k: int) -> list[Hit]:
        """The rules chat's: rules first, the story at most story_share of them."""
        cap = max(1, round(k * self.story_share))
        picked, spare = [], []
        for hit in sorted(rules + story, key=lambda h: h.score, reverse=True):
            from_story = hit.passage.collection != "rules"
            (spare if from_story and sum(h.passage.collection != "rules" for h in picked) >= cap
             else picked).append(hit)
        # too few rules passages (no books yet): the story fills the rest
        picked = picked[:k] + spare[:max(0, k - len(picked))]
        return sorted(picked, key=lambda h: h.score, reverse=True)

    def _shortlist(self, query: str, query_vec: np.ndarray, among: np.ndarray | None, candidates: int) -> list[Hit]:
        dense = self.index.dense_top(query_vec, self.cfg.dense_k, among)
        keyword = self.index.keyword.top(self.expand(query) if self.expand else query, self.cfg.keyword_k, among)

        fused: dict[int, Hit] = {}
        for rank, (i, sim) in enumerate(dense, start=1):
            fused[i] = Hit(self.index.passages[i], 1 / (RRF_K + rank), dense=sim, query=query)
        for rank, (i, s) in enumerate(keyword, start=1):
            hit = fused.setdefault(i, Hit(self.index.passages[i], 0.0, query=query))
            hit.keyword = s
            hit.score += 1 / (RRF_K + rank)
        for hit in fused.values():
            hit.score *= weight(hit.passage)
        return sorted(fused.values(), key=lambda h: h.score, reverse=True)[:candidates]

    def _rerank(self, searches: list[tuple[str, list[Hit]]]) -> None:
        """Each search's shortlist put in the reranker's order."""
        if self.reranker is None:
            return
        pairs = [(q, h.passage.rerank_text()) for q, hits in searches for h in hits]
        if not pairs:
            return
        if hasattr(self.reranker, "score_pairs"):
            scores = self.reranker.score_pairs(pairs)
        else:
            scores = [s for q, hits in searches if hits
                      for s in self.reranker.score(q, [h.passage.rerank_text() for h in hits])]
        scores = iter(scores)
        for _q, hits in searches:
            for hit in hits:
                hit.rerank = float(next(scores))
                hit.score = hit.rerank * weight(hit.passage)
            hits.sort(key=lambda h: h.score, reverse=True)
