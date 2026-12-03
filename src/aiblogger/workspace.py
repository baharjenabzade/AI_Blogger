"""A Workspace bundles everything one company's run needs: profile, sources, pack, paths."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import (
    CompanyProfile,
    Pack,
    Settings,
    SourcesConfig,
    _read_yaml,
    load_pack,
)


@dataclass
class Workspace:
    settings: Settings
    profile: CompanyProfile
    sources: SourcesConfig
    pack: Pack

    @property
    def company_dir(self) -> Path:
        return self.settings.path("companies_dir") / self.profile.slug

    @property
    def data_dir(self) -> Path:
        """Per-company runtime data. Companies never share a directory."""
        d = self.settings.path("data_dir") / self.profile.slug
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def output_dir(self) -> Path:
        d = self.settings.path("output_dir") / self.profile.slug
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def knowledge_dir(self) -> Path:
        return self.company_dir / "knowledge"

    @classmethod
    def load(cls, slug: str, settings: Settings | None = None) -> "Workspace":
        settings = settings or Settings.load()
        cdir = settings.path("companies_dir") / slug
        if not (cdir / "profile.yaml").exists():
            raise FileNotFoundError(f"No company '{slug}' (expected {cdir / 'profile.yaml'})")
        profile = CompanyProfile(**_read_yaml(cdir / "profile.yaml"))
        sources_file = cdir / "sources.yaml"
        sources = SourcesConfig(**_read_yaml(sources_file)) if sources_file.exists() else SourcesConfig()
        pack = load_pack(profile.industry_pack, settings.path("packs_dir"))
        return cls(settings=settings, profile=profile, sources=sources, pack=pack)


def list_companies(settings: Settings | None = None) -> list[str]:
    settings = settings or Settings.load()
    cdir = settings.path("companies_dir")
    return sorted(p.name for p in cdir.iterdir() if (p / "profile.yaml").exists())
