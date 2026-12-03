"""Blog history ("memory"): every post written for a company, used to avoid repeats.

Stored in data/<company>/history.db (SQLite). Edit it with the CLI
(`aiblogger history export|import`) via CSV, or any SQLite browser.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT NOT NULL,
    publish_date    TEXT,
    primary_keyword TEXT,
    tags            TEXT DEFAULT '[]',   -- JSON list
    summary         TEXT DEFAULT '',
    slug            TEXT UNIQUE,
    url             TEXT DEFAULT '',
    part_of         TEXT                 -- slug of the post this continues ("Part 2")
);
"""

FIELDS = ["title", "publish_date", "primary_keyword", "tags", "summary", "slug", "url", "part_of"]


@dataclass
class PostRecord:
    title: str
    publish_date: str = ""
    primary_keyword: str = ""
    tags: list[str] = field(default_factory=list)
    summary: str = ""
    slug: str = ""
    url: str = ""
    part_of: str | None = None


class BlogHistory:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def add(self, post: PostRecord) -> None:
        d = asdict(post)
        d["tags"] = json.dumps(d["tags"])
        with self._conn() as c:
            c.execute(
                f"INSERT OR REPLACE INTO posts ({', '.join(FIELDS)}) "
                f"VALUES ({', '.join('?' * len(FIELDS))})",
                [d[f] for f in FIELDS],
            )

    def all(self) -> list[PostRecord]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM posts ORDER BY publish_date DESC, id DESC").fetchall()
        return [self._row(r) for r in rows]

    def get(self, slug: str) -> PostRecord | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM posts WHERE slug = ?", (slug,)).fetchone()
        return self._row(r) if r else None

    def keywords(self) -> set[str]:
        return {p.primary_keyword.lower() for p in self.all() if p.primary_keyword}

    def export_csv(self, path: Path) -> int:
        posts = self.all()
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            for p in posts:
                d = asdict(p)
                d["tags"] = ";".join(p.tags)
                w.writerow(d)
        return len(posts)

    def import_csv(self, path: Path) -> int:
        n = 0
        with path.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                tags = [t.strip() for t in (row.get("tags") or "").split(";") if t.strip()]
                self.add(PostRecord(**{**{k: row.get(k) or "" for k in FIELDS},
                                       "tags": tags, "part_of": row.get("part_of") or None}))
                n += 1
        return n

    @staticmethod
    def _row(r: sqlite3.Row) -> PostRecord:
        d = dict(r)
        d.pop("id", None)
        d["tags"] = json.loads(d.get("tags") or "[]")
        return PostRecord(**d)
