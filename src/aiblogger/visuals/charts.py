"""Charts rendered with matplotlib to PNG for embedding in the .docx."""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from ..models import ChartAsset

COLOR = "#2563eb"
MUTED = "#6b7280"


class ChartSpec(BaseModel):
    """What the outline step asks the LLM for. Values must come from the sources."""

    type: Literal["timeline", "bar"]
    title: str
    caption: str = ""
    labels: list[str]                 # timeline: date labels; bar: category names
    values: list[float] = []          # bar only
    descriptions: list[str] = []      # timeline only: what happened at each date
    unit: str = ""                    # bar only, e.g. "CRS points"


def _plt():
    import matplotlib

    matplotlib.use("Agg")  # no display needed
    import matplotlib.pyplot as plt

    return plt


def timeline_chart(labels: list[str], descriptions: list[str], out: Path, title: str) -> Path:
    plt = _plt()
    n = len(labels)
    fig, ax = plt.subplots(figsize=(10, 1.6 + 0.9 * n))
    ax.axvline(0, color=MUTED, lw=2)
    for i, (lab, desc) in enumerate(zip(labels, descriptions)):
        y = n - i
        ax.plot(0, y, "o", color=COLOR, ms=10)
        ax.text(-0.15, y, lab, ha="right", va="center", fontsize=11, fontweight="bold")
        ax.text(0.15, y, "\n".join(textwrap.wrap(desc, 70)), ha="left", va="center", fontsize=10)
    ax.set_xlim(-3, 7)
    ax.set_ylim(0.3, n + 0.7)
    ax.axis("off")
    ax.set_title(title, fontsize=13, fontweight="bold", loc="left")
    fig.tight_layout()
    fig.savefig(out, dpi=200)
    plt.close(fig)
    return out


def bar_chart(labels: list[str], values: list[float], out: Path, title: str, unit: str = "") -> Path:
    plt = _plt()
    fig, ax = plt.subplots(figsize=(10, 0.6 * len(labels) + 1.8))
    wrapped = ["\n".join(textwrap.wrap(l, 30)) for l in labels]
    bars = ax.barh(wrapped[::-1], values[::-1], color=COLOR)
    ax.bar_label(bars, labels=[f"{v:g}{(' ' + unit) if unit else ''}" for v in values[::-1]], padding=4)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.set_title(title, fontsize=13, fontweight="bold", loc="left")
    if unit:
        ax.set_xlabel(unit)
    fig.tight_layout()
    fig.savefig(out, dpi=200)
    plt.close(fig)
    return out


def render_chart(spec: ChartSpec, out: Path, alt: str = "") -> ChartAsset:
    out.parent.mkdir(parents=True, exist_ok=True)
    if spec.type == "timeline":
        n = min(len(spec.labels), len(spec.descriptions))
        if n == 0:
            raise ValueError("Timeline chart needs labels and descriptions")
        timeline_chart(spec.labels[:n], spec.descriptions[:n], out, spec.title)
    else:
        n = min(len(spec.labels), len(spec.values))
        if n == 0:
            raise ValueError("Bar chart needs labels and values")
        bar_chart(spec.labels[:n], spec.values[:n], out, spec.title, spec.unit)
    return ChartAsset(path=str(out), caption=spec.caption or spec.title, alt=alt or spec.title)
