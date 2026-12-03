from aiblogger.memory.history import BlogHistory, PostRecord
from aiblogger.models import FAQ, BlogPost, ChartAsset, ImageAsset, SEOAssets, SubScores, Table, TopicCandidate
from aiblogger.topics.scoring import rank
from aiblogger.workspace import Workspace
from aiblogger.writing.schema import build_schema
from aiblogger.writing.validators import validate_post, word_count


def test_history_roundtrip(tmp_path):
    h = BlogHistory(tmp_path / "h.db")
    h.add(PostRecord(title="BC PNP draw", primary_keyword="bc pnp draw", tags=["bc", "pnp"], slug="bc-pnp-draw"))
    assert h.get("bc-pnp-draw").tags == ["bc", "pnp"]
    csv_path = tmp_path / "h.csv"
    assert h.export_csv(csv_path) == 1
    h2 = BlogHistory(tmp_path / "h2.db")
    assert h2.import_csv(csv_path) == 1
    assert h2.keywords() == {"bc pnp draw"}


def _cand(title, **s):
    base = dict(recency=5, authority=5, impact=5, audience_demand=5, market_demand=5, content_gap=5)
    return TopicCandidate(title=title, scores=SubScores(**{**base, **s}))


def test_rank_orders_and_breaks_ties():
    ws = Workspace.load("ansari-immigration")
    w = ws.profile.scoring_weights
    ranked = rank([_cand("a"), _cand("b", recency=9), _cand("c")], w)
    assert ranked[0].title == "b"
    # equal totals -> higher market_demand wins
    t1 = _cand("t1", market_demand=7, audience_demand=3)
    t2 = _cand("t2")
    assert rank([t2, t1], w)[0].title == "t1"


def _post(words=1600):
    kw = "express entry draw"
    body = ("Hook sentence. " + "word " * words + f"\n\n## What the {kw} means\n\nThe {kw} changed [1].")
    seo = SEOAssets(title=f"Latest {kw} explained", primary_keyword=kw, slug="express-entry-draw",
                    meta_description=f"What the latest {kw} means for you, who is affected, and what to do "
                                     "next. Plain-English guide from a Vancouver firm.")
    p = BlogPost(
        title=seo.title, body_markdown=body, seo=seo,
        faqs=[FAQ(question=f"Q{i}?", answer="A.") for i in range(3)],
        tables=[Table(caption="t", headers=["a"], rows=[["1"]])],
        charts=[ChartAsset(path="c.png", caption="c")],
        images=[ImageAsset(path=f"i{i}.jpg", alt="Vancouver BC", license="Unsplash") for i in range(2)],
    )
    p.schema_jsonld = build_schema(p, Workspace.load("ansari-immigration").profile)
    return p


def test_valid_post_passes():
    r = validate_post(_post(), Workspace.load("ansari-immigration").profile)
    assert r.ok, r.errors


def test_short_post_fails():
    r = validate_post(_post(words=100), Workspace.load("ansari-immigration").profile)
    assert any("words" in e for e in r.errors)


def test_word_count_ignores_markup():
    assert word_count("## Title here\n\nOne two [1] three.") == 5
