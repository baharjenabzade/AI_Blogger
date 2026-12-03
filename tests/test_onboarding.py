import yaml

from aiblogger.config import Settings
from aiblogger.onboarding.onboard import OnboardingDraft, draft_company, write_company
from aiblogger.workspace import Workspace


class FakeLLM:
    def __init__(self, draft):
        self.draft, self.prompt = draft, None

    def complete_json(self, prompt, schema, role="fast", system=None):
        self.prompt = prompt
        return schema.model_validate(self.draft)


DRAFT = {
    "industry_pack": "dentistry",  # not a real pack -> falls back to generic
    "city": "Toronto", "region": "Ontario", "country": "Canada",
    "audience": "Families in Toronto", "tone": "Warm", "goals": ["More bookings"],
    "cta_text": "Book a checkup", "seed_keywords": ["dentist toronto"],
    "priority_sources": [
        {"name": "Good", "url": "https://good.example", "authority": "official"},
        {"name": "Bad", "url": "https://bad.example"},
    ],
}


def test_onboard_writes_loadable_company(tmp_path, monkeypatch):
    root = tmp_path
    real = Settings.load()
    (root / "config").mkdir()
    (root / "config" / "settings.yaml").write_text((real.root / "config" / "settings.yaml").read_text())
    import shutil
    shutil.copytree(real.root / "packs", root / "packs")
    (root / "companies").mkdir()
    settings = Settings.load(root)

    doc = tmp_path / "about.md"
    doc.write_text("We are a family dental clinic in Toronto.")
    llm = FakeLLM(DRAFT)
    draft = draft_company(settings, llm, "acme-dental", "Acme Dental", "Grow bookings", [doc])
    assert draft.industry_pack == "generic"
    assert "family dental clinic" in llm.prompt

    monkeypatch.setattr("aiblogger.onboarding.onboard.url_reachable", lambda u: "good" in u)
    dest = write_company(settings, "acme-dental", "Acme Dental", "", draft, [doc])

    ws = Workspace.load("acme-dental", settings)
    assert ws.profile.location.city == "Toronto"
    assert ws.profile.seed_keywords == ["dentist toronto"]
    assert [s.name for s in ws.sources.priority_sources] == ["Good"]
    assert "https://bad.example" in (dest / "sources.yaml").read_text()  # kept as a comment
    assert (dest / "knowledge" / "about.md").exists()
