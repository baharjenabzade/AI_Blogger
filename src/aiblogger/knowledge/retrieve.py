"""Hybrid retrieval over one company's knowledge base.

Combines three signals with reciprocal rank fusion:
- exact section references in the query ("s. 205", "R205", "section 12") — always first
- BM25 keyword match (catches exact legal terms)
- embedding similarity (catches paraphrases), when embeddings were built
"""

from __future__ import annotations

import re

from ..models import Citation
from ..workspace import Workspace
from .ingest import Chunk
from .store import KnowledgeStore, get_embedder, tokenize

_SECTION_REF = re.compile(r"\b(?:s\.|ss\.|sec\.|section|r|a)\s?(\d+(?:\.\d+)?)", re.I)
RRF_K = 60


def section_refs(query: str) -> set[str]:
    return set(_SECTION_REF.findall(query))


def search_store(store: KnowledgeStore, query: str, k: int = 8,
                 model_name: str | None = None) -> list[Chunk]:
    chunks = store.chunks
    if not chunks:
        return []
    scores: dict[int, float] = {}

    refs = section_refs(query)
    for i, c in enumerate(chunks):
        if c.label and c.label in refs:
            scores[i] = scores.get(i, 0) + 1.0  # outranks any fused score (max ~2/61)

    bm = store.bm25().get_scores(tokenize(query))
    for rank, i in enumerate(sorted(range(len(chunks)), key=lambda j: -bm[j])[: k * 5]):
        if bm[i] > 0:
            scores[i] = scores.get(i, 0) + 1 / (RRF_K + rank + 1)

    emb = store.embeddings()
    embedder = get_embedder(model_name or store.meta.get("model")) if emb is not None else None
    if embedder is not None:
        q = embedder.encode([query], normalize_embeddings=True)[0]
        sims = emb @ q
        for rank, i in enumerate(sims.argsort()[::-1][: k * 5]):
            scores[int(i)] = scores.get(int(i), 0) + 1 / (RRF_K + rank + 1)

    best = sorted(scores, key=lambda i: -scores[i])[:k]
    return [chunks[i] for i in best]


def search(ws: Workspace, query: str, k: int = 8) -> list[Chunk]:
    store = KnowledgeStore(ws.data_dir / "knowledge")
    if not store.exists:
        return []
    return search_store(store, query, k, ws.settings.embeddings.get("model"))


def to_citation(chunk: Chunk) -> Citation:
    authority = "official" if chunk.label else "trusted"
    return Citation(url=chunk.url, title=chunk.doc_name, section=chunk.section, authority=authority)
