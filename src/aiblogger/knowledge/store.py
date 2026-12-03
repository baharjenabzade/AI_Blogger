"""On-disk knowledge index for one company: chunks (JSONL) + embeddings (numpy) + BM25.

No database server needed. A few thousand chunks (IRPA + IRPR is ~2,000) search in
milliseconds. Embeddings are optional: without sentence-transformers it falls back to BM25.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .ingest import Chunk

log = logging.getLogger(__name__)

_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)*")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


_EMBEDDERS: dict = {}


def get_embedder(model_name: str | None):
    if not model_name:
        return None
    if model_name not in _EMBEDDERS:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError:
            log.warning("sentence-transformers not installed; using keyword search only")
            _EMBEDDERS[model_name] = None
        else:
            _EMBEDDERS[model_name] = SentenceTransformer(model_name)
    return _EMBEDDERS[model_name]


class KnowledgeStore:
    def __init__(self, directory: Path):
        self.dir = directory
        self._chunks: list[Chunk] | None = None
        self._bm25 = None
        self._emb = None
        self._meta: dict | None = None

    # ---- build ----
    def build(self, chunks: list[Chunk], model_name: str | None) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / "chunks.jsonl").open("w", encoding="utf-8") as f:
            for c in chunks:
                f.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")
        emb_path = self.dir / "embeddings.npy"
        embedder = get_embedder(model_name)
        if embedder is not None and chunks:
            import numpy as np

            vecs = embedder.encode([c.text for c in chunks], batch_size=32,
                                   normalize_embeddings=True, show_progress_bar=True)
            np.save(emb_path, np.asarray(vecs, dtype="float32"))
        elif emb_path.exists():
            emb_path.unlink()
        versions = {}
        for c in chunks:
            versions.setdefault(c.doc_name, c.version)
        meta = {"built": datetime.now().isoformat(timespec="seconds"), "model": model_name,
                "embeddings": embedder is not None, "chunks": len(chunks), "documents": versions}
        (self.dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        self._chunks = self._bm25 = self._emb = self._meta = None

    # ---- load ----
    @property
    def exists(self) -> bool:
        return (self.dir / "chunks.jsonl").exists()

    @property
    def meta(self) -> dict:
        if self._meta is None:
            p = self.dir / "meta.json"
            self._meta = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return self._meta

    @property
    def chunks(self) -> list[Chunk]:
        if self._chunks is None:
            if not self.exists:
                raise FileNotFoundError(f"No knowledge index in {self.dir}; run `aiblogger ingest`")
            with (self.dir / "chunks.jsonl").open(encoding="utf-8") as f:
                self._chunks = [Chunk(**json.loads(line)) for line in f if line.strip()]
        return self._chunks

    def bm25(self):
        if self._bm25 is None:
            from rank_bm25 import BM25Plus  # never-zero idf, works on tiny indexes too

            self._bm25 = BM25Plus([tokenize(c.text) for c in self.chunks] or [[""]])
        return self._bm25

    def embeddings(self):
        if self._emb is None:
            p = self.dir / "embeddings.npy"
            if p.exists():
                import numpy as np

                self._emb = np.load(p)
        return self._emb
