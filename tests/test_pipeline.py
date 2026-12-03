"""Pipeline order + export gate, with every stage replaced by a fake (no network, no LLM)."""

import pytest

from aiblogger import pipeline
from aiblogger.models import (CandidateDraft, DemandSummary, ResearchBrief, Shortlist, SubScores,
                              TopicBrief, TopicCandidate)
from aiblogger.workspace import Workspace
from test_core import _post


@pytest.fixture
def fakes(monkeypatch, tmp_path):
    calls = {}
    shortlist = Shortlist(candidates=[
        CandidateDraft(title="A", seed_keywords=["express entry draw", "crs score"]),
        CandidateDraft(title="B", seed_keywords=["bc pnp tech"]),
    ])
    topic = TopicBrief(
        chosen=TopicCandidate(title="A", scores=SubScores(recency=8, authority=8, impact=8,
                              audience_demand=5, market_demand=5, content_gap=8)),
        candidates=[], primary_keyword="express entry draw")

    def fake_demand(ws, sl):
        calls["demand_terms"] = sl.demand_terms()
        return DemandSummary()

    def fake_export(ws, post, topic, *a, **k):
        calls["exported"] = True
        return tmp_path / "out.docx"

    monkeypatch.setattr("aiblogger.research.brief.build_research_brief", lambda ws, llm: ResearchBrief())
    monkeypatch.setattr("aiblogger.topics.select.shortlist_candidates", lambda *a, **k: shortlist)
    monkeypatch.setattr("aiblogger.demand.summary.build_demand_summary", fake_demand)
    monkeypatch.setattr("aiblogger.topics.select.select_topic", lambda *a, **k: topic)
    monkeypatch.setattr("aiblogger.export.docx_export.export_docx", fake_export)
    calls["post"] = _post()
    monkeypatch.setattr("aiblogger.writing.writer.write_post", lambda *a, **k: (calls["post"], None))

    ws = Workspace.load("ansari-immigration")
    ws.settings.paths.data_dir = str(tmp_path / "data")
    return ws, calls


def test_demand_uses_shortlist_keywords(fakes, tmp_path):
    ws, calls = fakes
    pipeline.Run(ws, run_dir=tmp_path / "run", llm=object()).run(stop_after="demand")
    assert calls["demand_terms"] == ["express entry draw", "bc pnp tech"]


def test_valid_post_exports_and_records_history(fakes, tmp_path):
    ws, calls = fakes
    r = pipeline.Run(ws, run_dir=tmp_path / "run", llm=object())
    r.run()
    assert calls.get("exported")
    assert r.history.keywords() == {"express entry draw"}


def test_failed_checks_block_export(fakes, tmp_path):
    ws, calls = fakes
    calls["post"] = _post(words=50)
    r = pipeline.Run(ws, run_dir=tmp_path / "run", llm=object())
    with pytest.raises(pipeline.ValidationFailed):
        r.run()
    assert "exported" not in calls
    assert r.history.all() == []
    r.run(force=True)  # resume from saved stages, forced
    assert calls.get("exported")
