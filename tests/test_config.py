import pytest

from aiblogger.config import LLMOverride, ScoringWeights, Settings
from aiblogger.llm import LLM, extract_json, render
from aiblogger.workspace import Workspace, list_companies


def test_ansari_profile_loads():
    ws = Workspace.load("ansari-immigration")
    assert ws.profile.name == "Ansari Immigration"
    assert ws.pack.name == "immigration"
    assert len(ws.sources.priority_sources) == 12
    # immigration pack extends generic: rules from both
    assert any("hook" in r for r in ws.pack.writing_rules)
    assert any("IRPA" in r for r in ws.pack.writing_rules)
    assert "$primary_keyword" in ws.pack.prompt("outline")  # resolves via generic pack


def test_list_companies():
    assert "ansari-immigration" in list_companies()


def test_weights_must_sum_to_one():
    with pytest.raises(ValueError):
        ScoringWeights(recency=0.5)


def test_company_llm_override():
    ws = Workspace.load("ansari-immigration")
    ws.profile.llm = LLMOverride(roles={"writer": "anthropic/claude-opus-5-5"}, temperature=0.2)
    llm = LLM.for_workspace(ws)
    assert llm.model_for("writer") == "anthropic/claude-opus-5-5"
    assert llm.model_for("fast") == Settings.load().llm.roles["fast"]  # other roles kept
    assert llm.settings.temperature == 0.2
    assert llm.settings.fallbacks == Settings.load().llm.fallbacks    # unset fields kept


def test_extract_json_handles_fences():
    assert extract_json('Sure!\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here: {"a": [1,2]} done') == {"a": [1, 2]}


def test_render_keeps_json_braces():
    out = render('Return {"x": 1} for $name', name="Ansari")
    assert out == 'Return {"x": 1} for Ansari'


def test_llm_cache_skips_repeat_calls(tmp_path, monkeypatch):
    llm = LLM(Settings.load().llm, cache_dir=tmp_path)
    calls = []
    monkeypatch.setattr(llm, "_call", lambda p, r, s, j: calls.append(p) or "answer")
    assert llm.complete("hi") == llm.complete("hi") == "answer"
    assert calls == ["hi"]
