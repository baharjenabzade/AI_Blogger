"""Runs the stages in order and saves each stage's output, so a run can stop for human
review (e.g. after the topic brief) and resume later without redoing earlier stages.

Order: research -> shortlist -> demand -> topic -> write -> export
(demand runs on the shortlisted candidates' keywords, so Trends/Ads compare real options)

Run folder: data/<company>/runs/<timestamp>/
  01_research_brief.json  02_shortlist.json  03_demand_summary.json
  04_topic_brief.json     05_post.json       06_validation.json
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from .llm import LLM
from .memory.history import BlogHistory, PostRecord
from .models import BlogPost, DemandSummary, ResearchBrief, Shortlist, TopicBrief
from .workspace import Workspace

log = logging.getLogger(__name__)

STAGES = ["research", "shortlist", "demand", "topic", "write", "export"]


class ValidationFailed(RuntimeError):
    """Raised when a post fails the hard checks and export was not forced."""

    def __init__(self, errors: list[str], run_dir: Path):
        self.errors, self.run_dir = errors, run_dir
        super().__init__(f"{len(errors)} check(s) failed; see {run_dir / '06_validation.json'}")


class Run:
    def __init__(self, ws: Workspace, run_dir: Path | None = None, llm: LLM | None = None):
        self.ws = ws
        self.dir = run_dir or ws.data_dir / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.llm = llm or LLM.for_workspace(ws)
        if isinstance(self.llm, LLM) and self.llm.cache_dir is None:
            self.llm.cache_dir = self.dir / "llm_cache"  # --resume reuses answers already paid for
        self.history = BlogHistory(ws.data_dir / "history.db")

    # ---- persistence ----
    def _save(self, name: str, obj: BaseModel | dict) -> None:
        data = obj.model_dump(mode="json") if isinstance(obj, BaseModel) else obj
        (self.dir / name).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def _load(self, name: str, model: type[BaseModel]):
        p = self.dir / name
        return model.model_validate_json(p.read_text(encoding="utf-8")) if p.exists() else None

    def _stage(self, name: str, filename: str, model: type[BaseModel], produce):
        """Load a saved stage output, or produce and save it."""
        obj = self._load(filename, model)
        if obj is None:
            log.info("Stage: %s", name)
            obj = produce()
            self._save(filename, obj)
        return obj

    # ---- stages ----
    def run(self, stop_after: str | None = None, force: bool = False) -> Path:
        from .demand.summary import build_demand_summary
        from .export.docx_export import export_docx
        from .research.brief import build_research_brief
        from .topics.select import select_topic, shortlist_candidates
        from .writing.validators import validate_post
        from .writing.writer import write_post

        if stop_after and stop_after not in STAGES:
            raise ValueError(f"stop_after must be one of {STAGES}")
        ws, llm = self.ws, self.llm

        brief = self._stage("research", "01_research_brief.json", ResearchBrief,
                            lambda: build_research_brief(ws, llm))
        if stop_after == "research":
            return self.dir

        shortlist = self._stage("shortlist", "02_shortlist.json", Shortlist,
                                lambda: shortlist_candidates(ws, llm, brief, self.history))
        if stop_after == "shortlist":
            return self.dir

        demand = self._stage("demand", "03_demand_summary.json", DemandSummary,
                             lambda: build_demand_summary(ws, shortlist))
        if stop_after == "demand":
            return self.dir

        topic = self._stage("topic", "04_topic_brief.json", TopicBrief,
                            lambda: select_topic(ws, llm, shortlist, demand, self.history))
        if stop_after == "topic":
            return self.dir

        post = self._load("05_post.json", BlogPost)
        if post is None:
            log.info("Stage: write")
            post, _ = write_post(ws, llm, topic, brief, self.dir / "assets")
            self._save("05_post.json", post)
        # Always re-check, so a hand-edited 05_post.json is validated before export.
        report = validate_post(post, ws.profile)
        self._save("06_validation.json", {"errors": report.errors, "warnings": report.warnings})
        for w in report.warnings:
            log.warning(w)
        if stop_after == "write":
            return self.dir

        if not report.ok:
            if not force:
                raise ValidationFailed(report.errors, self.dir)
            log.warning("Exporting despite %d failed check(s) (--force)", len(report.errors))

        log.info("Stage: export")
        out = export_docx(ws, post, topic, demand, brief, report.warnings + report.errors)
        self.history.add(PostRecord(
            title=post.seo.title if post.seo else post.title,
            publish_date=(post.published.isoformat() if post.published else ""),
            primary_keyword=topic.primary_keyword,
            tags=topic.secondary_keywords[:8],
            summary=topic.chosen.angle,
            slug=post.seo.slug if post.seo else "",
            part_of=topic.chosen.is_part_two_of,
        ))
        log.info("Exported %s", out)
        return self.dir
