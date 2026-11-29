"""Offline tests for Wave 5 G10/news sources, HTML/feed ingestion, and `fxradar.docs.news`."""

from __future__ import annotations

import dataclasses
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

_WT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_WT_SRC) not in sys.path:
    sys.path.insert(0, str(_WT_SRC))
import fxradar  # noqa: E402

if str(_WT_SRC / "fxradar") not in fxradar.__path__:
    fxradar.__path__.insert(0, str(_WT_SRC / "fxradar"))

from fxradar import answer_packs, narrate  # noqa: E402
from fxradar.docs import ingest as docs_ingest  # noqa: E402
from fxradar.docs.mood import PANEL_COLUMNS  # noqa: E402
from fxradar.docs.news import (  # noqa: E402
    NEWS_EVENT_TYPES,
    canonicalize_url,
    classify_news_event,
    cluster_news,
    score_news_item,
    summarize_news_mood,
    tag_entities,
)
from fxradar.docs.schema import NewsSourceSpec  # noqa: E402
from fxradar.docs.sources import (  # noqa: E402
    ALL_CENTRAL_BANKS,
    ALLOWLIST_DOMAINS,
    CENTRAL_BANKS,
    EXTENDED_CENTRAL_BANKS,
    INSTITUTIONS,
    NEWS_ALLOWLIST_DOMAINS,
    NEWS_SOURCES,
    DisallowedSourceError,
    infer_news_source_from_url,
    is_allowed_news_url,
    is_allowed_url,
    resolve_institution,
    stamp_published_at,
    validate_news_url,
    validate_official_url,
    validate_source_url,
)
from fxradar.external import atomic as ext_atomic  # noqa: E402


# --------------------------------------------------------------------------------------
# 1. Sources: G10 Central Banks, Preserved `CENTRAL_BANKS`, and Two-Tier News Allowlist
# --------------------------------------------------------------------------------------
def test_central_banks_preserved_for_panel_columns_compatibility() -> None:
    assert CENTRAL_BANKS == ("FOMC", "ECB", "SNB", "BOE")
    assert EXTENDED_CENTRAL_BANKS == ("BOJ", "BOC", "RBA", "RBNZ", "RIKSBANK")
    assert ALL_CENTRAL_BANKS == (
        "FOMC",
        "ECB",
        "SNB",
        "BOE",
        "BOJ",
        "BOC",
        "RBA",
        "RBNZ",
        "RIKSBANK",
    )
    assert "mood_boj_tone" not in PANEL_COLUMNS
    assert "mood_fomc_tone" in PANEL_COLUMNS


@pytest.mark.parametrize(
    ("alias", "expected_code", "expected_domain", "expected_ccy"),
    [
        ("BoJ", "BOJ", "boj.or.jp", "JPY"),
        ("Bank of Japan", "BOJ", "boj.or.jp", "JPY"),
        ("BoC", "BOC", "bankofcanada.ca", "CAD"),
        ("Bank of Canada", "BOC", "bankofcanada.ca", "CAD"),
        ("RBA", "RBA", "rba.gov.au", "AUD"),
        ("Reserve Bank of Australia", "RBA", "rba.gov.au", "AUD"),
        ("RBNZ", "RBNZ", "rbnz.govt.nz", "NZD"),
        ("Sveriges Riksbank", "RIKSBANK", "riksbank.se", "SEK"),
    ],
)
def test_g10_extended_central_bank_specs_and_aliases(
    alias: str, expected_code: str, expected_domain: str, expected_ccy: str
) -> None:
    spec = resolve_institution(alias)
    assert spec.code == expected_code
    assert spec.primary_domain == expected_domain
    assert expected_ccy in spec.currencies
    assert spec.is_central_bank is True
    stamped = stamp_published_at(spec.code, date(2025, 6, 18))
    assert stamped.startswith("2025-06-18T")


def test_two_tier_allowlist_strict_disjointness_and_required_news_domains() -> None:
    required_news_domains = {
        "reuters.com",
        "ft.com",
        "bloomberg.com",
        "wsj.com",
        "cnbc.com",
        "marketwatch.com",
        "swissinfo.ch",
        "fxstreet.com",
        "forexlive.com",
        "investing.com",
        "apnews.com",
        "bbc.com",
        "economist.com",
    }
    assert required_news_domains <= set(NEWS_ALLOWLIST_DOMAINS)
    assert ALLOWLIST_DOMAINS.isdisjoint(NEWS_ALLOWLIST_DOMAINS)
    for spec in NEWS_SOURCES.values():
        assert isinstance(spec, NewsSourceSpec)
        assert spec.source_tier == "financial_news"
        with pytest.raises(dataclasses.FrozenInstanceError):
            spec.name = "x"  # type: ignore[misc]


def test_validate_official_url_rejects_news_while_validate_news_url_accepts() -> None:
    reuters_url = "https://www.reuters.com/markets/currencies/dollar-steady-2025-06-18/"
    boj_url = "https://www.boj.or.jp/en/mopo/mpmdeci/state_2025/k250618a.htm"

    # Official validator MUST reject commercial news URLs
    assert not is_allowed_url(reuters_url)
    with pytest.raises(DisallowedSourceError):
        validate_official_url(reuters_url)

    # News validator accepts curated HTTPS news URLs and rejects official or HTTP or unapproved URLs
    assert is_allowed_news_url(reuters_url)
    assert infer_news_source_from_url(reuters_url) == NEWS_SOURCES["REUTERS"]
    assert validate_news_url(reuters_url, source="Reuters").code == "REUTERS"
    assert not is_allowed_news_url("http://www.reuters.com/markets")
    assert not is_allowed_news_url(boj_url)
    assert not is_allowed_news_url("https://untrusted-crypto-blog.example/post")
    with pytest.raises(DisallowedSourceError):
        validate_news_url(reuters_url, source="FT")

    # Unified two-tier `validate_source_url`
    assert validate_source_url(boj_url, allow_news=False).code == "BOJ"
    with pytest.raises(DisallowedSourceError):
        validate_source_url(reuters_url, allow_news=False)
    assert validate_source_url(reuters_url, allow_news=True).code == "REUTERS"


# --------------------------------------------------------------------------------------
# 2. Ingest: Single-Source Atomic Writers, HTML Metadata, Batch Feeds & News Records
# --------------------------------------------------------------------------------------
def test_ingest_reexports_atomic_writers_without_duplication() -> None:
    assert docs_ingest.atomic_write_bytes is ext_atomic.atomic_write_bytes
    assert docs_ingest.atomic_write_text is ext_atomic.atomic_write_text
    assert docs_ingest.atomic_write_json is ext_atomic.atomic_write_json


def test_extract_html_metadata_from_meta_tags_time_and_json_ld() -> None:
    html_meta = """
    <html><head>
      <meta property="og:title" content="SNB Policy Assessment"/>
      <meta property="article:published_time" content="2025-06-19T09:30:00+02:00"/>
      <meta name="author" content="SNB Communications"/>
      <meta name="description" content="Quarterly monetary policy review."/>
    </head><body><p>Body</p></body></html>
    """
    m1 = docs_ingest.extract_html_metadata(html_meta)
    assert m1["published_at"] == "2025-06-19T09:30:00+02:00"
    assert m1["title"] == "SNB Policy Assessment"
    assert m1["author"] == "SNB Communications"
    assert m1["description"] == "Quarterly monetary policy review."

    html_ld = """
    <html><head>
      <script type="application/ld+json">
      {"@context": "https://schema.org", "@graph": [{
        "@type": "NewsArticle",
        "headline": "BOJ Keeps Policy Rate Steady",
        "datePublished": "2025-06-17T03:00:00Z",
        "author": [{"@type": "Person", "name": "Leika Kihara"}]
      }]}
      </script>
    </head><body></body></html>
    """
    m2 = docs_ingest.extract_html_metadata(html_ld)
    assert m2["published_at"] == "2025-06-17T03:00:00+00:00"
    assert m2["title"] == "BOJ Keeps Policy Rate Steady"
    assert m2["author"] == "Leika Kihara"

    html_time = '<html><head><title>BoC Note</title></head><body><time datetime="2025-06-04T09:45:00-04:00">June 4</time></body></html>'
    m3 = docs_ingest.extract_html_metadata(html_time)
    assert m3["published_at"] == "2025-06-04T09:45:00-04:00"
    assert m3["title"] == "BoC Note"


def test_ingest_feeds_batch_runner_deduplicates_and_fetches_articles(tmp_path: Path) -> None:
    boj_feed = INSTITUTIONS["BOJ"].feed_urls[0]
    art_url = "https://www.boj.or.jp/en/mopo/mpmdeci/state_2025/k250617a.htm"
    rss_payload = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Statement on Monetary Policy</title>
        <link>{art_url}</link>
        <pubDate>Tue, 17 Jun 2025 12:00:00 +0900</pubDate>
        <description>Short feed summary.</description>
      </item>
      <item>
        <title>Duplicate Entry Same Link</title>
        <link>{art_url}</link>
        <pubDate>Tue, 17 Jun 2025 12:00:00 +0900</pubDate>
        <description>Short feed summary.</description>
      </item>
    </channel></rss>""".encode()

    article_html = (
        b"<html><head><meta property='article:published_time' content='2025-06-17T12:05:00+09:00'/>"
        b"</head><body><h1>Statement on Monetary Policy</h1>"
        b"<p>The Bank of Japan decided by an 8-1 majority vote to maintain the policy rate at 0.50%.</p>"
        b"</body></html>"
    )

    def transport(url: str, _headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        if url == boj_feed:
            return 200, {"ETag": '"f1"'}, rss_payload
        if url == art_url:
            return 200, {"ETag": '"a1"'}, article_html
        return 404, {}, b""

    fetcher = docs_ingest.PoliteDocumentFetcher(cache_dir=tmp_path / "cache", transport=transport)
    docs_dir = tmp_path / "docs"
    records = docs_ingest.ingest_feeds(
        ["BOJ"],
        fetcher=fetcher,
        docs_dir=docs_dir,
        max_items_per_feed=5,
        fetch_articles=True,
    )
    assert len(records) == 1
    assert records[0].institution == "BOJ"
    assert records[0].published_at == "2025-06-17T12:05:00+09:00"
    assert "0.50%" in records[0].text
    assert len(list(docs_dir.glob("*.json"))) == 1


def test_build_news_document_record_validates_and_sets_financial_news_tier() -> None:
    rec = docs_ingest.build_news_document_record(
        url="https://www.ft.com/content/ecb-policy-review-2025",
        title="ECB weighs policy path amid eurozone disinflation",
        published_at="2025-06-10T08:30:00+00:00",
        text="Officials noted moderating wage pressures across the euro area.",
    )
    assert rec.institution == "FT"
    assert rec.doc_type == "financial_news"
    assert rec.source_tier == "financial_news"
    prov = rec.to_provenance(display_label="financial news report")
    assert prov["source_tier"] == "financial_news"
    assert answer_packs.validate_provenance(prov) == []

    with pytest.raises(DisallowedSourceError):
        docs_ingest.build_news_document_record(
            url="https://www.ecb.europa.eu/press/pr/date/2025/html/index.en.html",
            title="Official URL passed to news builder",
            published_at="2025-06-10",
            text="Should fail news tier check.",
        )


# --------------------------------------------------------------------------------------
# 3. `fxradar.docs.news`: Classification, Entity Tagging, Scoring, Clustering & Mood
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("headline", "body", "expected_event"),
    [
        ("ECB cuts deposit facility rate by 25 basis points", "", "rate_decision"),
        ("US core CPI inflation eases in May report", "", "inflation_print"),
        ("US nonfarm payrolls beat expectations as jobless rate holds", "", "labor_report"),
        ("Japan conducts currency intervention in Tokyo trading", "", "fx_intervention"),
        (
            "Emergency liquidity facility announced amid bank funding stress",
            "",
            "financial_stability",
        ),
        (
            "New trade tariffs and sanctions trigger supply chain disruption",
            "",
            "geopolitical_shock",
        ),
        ("Treasury issuance rises as budget deficit debate intensifies", "", "fiscal_policy"),
        ("Eurozone industrial production and retail sales steady", "", "general_macro"),
    ],
)
def test_classify_news_event_across_all_eight_categories(
    headline: str, body: str, expected_event: str
) -> None:
    assert expected_event in NEWS_EVENT_TYPES
    ev, conf = classify_news_event(headline, body)
    assert ev == expected_event
    assert 0.35 <= conf <= 1.0


def test_classify_news_event_weights_headline_above_incidental_body_mention() -> None:
    ev, _ = classify_news_event(
        "Japan conducts foreign exchange intervention to counter disorderly moves",
        "Earlier this month CPI inflation and unemployment rate figures were published.",
    )
    assert ev == "fx_intervention"


def test_tag_entities_resolves_slang_crypto_em_and_g10_institutions() -> None:
    ccys, pairs, insts = tag_entities(
        "Cable and swissie volatility shifted after Governor Ueda at the Bank of Japan, "
        "Governor Macklem at BoC, RBA, RBNZ, and Riksbank reviewed USD/MXN and BTC-USD flows."
    )
    assert {
        "GBPUSD",
        "USDCHF",
        "USDJPY",
        "USDCAD",
        "AUDUSD",
        "NZDUSD",
        "USDSEK",
        "USDMXN",
        "BTC-USD",
    } <= set(pairs)
    assert {"GBP", "CHF", "JPY", "CAD", "AUD", "NZD", "SEK", "MXN", "BTC", "USD"} <= set(ccys)
    assert {"BOJ", "BOC", "RBA", "RBNZ", "RIKSBANK"} <= set(insts)


def test_score_news_item_headline_weighting_negation_and_provenance() -> None:
    hawk_head = score_news_item(
        "Fed signals rate hike and restrictive stance",
        "Analysts noted patient gradual moderation in one region.",
        url="https://www.bloomberg.com/news/articles/2025-06-18/fed-policy?utm_source=rss#top",
        published_at="2025-06-18T18:10:00+00:00",
    )
    neg_head = score_news_item(
        "Fed unlikely to hike rates and will refrain from tightening",
        "Inflation pressures were discussed briefly.",
        url="https://www.wsj.com/articles/fed-policy-hold-2025",
        published_at="2025-06-18T18:15:00+00:00",
    )
    # Unweighted text has 2 hawk hits vs 3 dove hits (-0.20), whereas 2x headline weight flips > 0!
    assert hawk_head.tone > 0.10 and hawk_head.stance_label == "hawkish"
    assert "FOMC" in hawk_head.institutions and "USD" in hawk_head.currencies
    assert neg_head.tone < -0.25 and neg_head.stance_label == "dovish"
    assert hawk_head.canonical_url == "https://bloomberg.com/news/articles/2025-06-18/fed-policy"

    doc_rec = hawk_head.to_document_record()
    assert doc_rec.source_tier == "financial_news"
    assert answer_packs.validate_provenance(hawk_head.to_provenance()) == []


def test_canonicalize_url_strips_tracking_parameters_and_fragments() -> None:
    u1 = "https://www.reuters.com/markets/fx/snb-rate/?utm_source=twitter&utm_medium=social&id=42#section"
    u2 = "https://reuters.com/markets/fx/snb-rate?id=42&fbclid=abc123"
    assert (
        canonicalize_url(u1)
        == canonicalize_url(u2)
        == "https://reuters.com/markets/fx/snb-rate?id=42"
    )


def test_cluster_news_merges_wire_rewrites_and_elects_official_lead() -> None:
    # Wire flash at 12:14Z, official ECB release at 12:15Z, second wire rewrite at 12:20Z,
    # plus an unrelated US payrolls report and a >72h-later story
    wire1 = score_news_item(
        "ECB Governing Council raises three key interest rates by 50 basis points",
        "European Central Bank policymakers approved Transmission Protection Instrument.",
        url="https://www.reuters.com/markets/europe/ecb-hikes-50bps-2022-07-21/",
        published_at="2022-07-21T12:14:00+00:00",
    )
    official = score_news_item(
        "Monetary policy decisions: Governing Council raises three key ECB interest rates by 50 basis points",
        "The Governing Council approved the Transmission Protection Instrument (TPI).",
        url="https://www.ecb.europa.eu/press/pr/date/2022/html/ecb.mp220721.en.html",
        published_at="2022-07-21T12:15:00+00:00",
    )
    wire2 = score_news_item(
        "ECB raises key interest rates by 50 basis points and unveils TPI",
        "Governing Council hikes rates 50 basis points with Transmission Protection Instrument.",
        url="https://www.ft.com/content/ecb-50bps-tpi-2022-07-21?utm_campaign=breaking",
        published_at="2022-07-21T12:20:00+00:00",
    )
    unrelated = score_news_item(
        "US nonfarm payrolls surge in July employment report",
        "Unemployment rate steady in Bureau of Labor Statistics release.",
        url="https://www.apnews.com/article/us-jobs-payrolls-july-2022",
        published_at="2022-07-21T12:30:00+00:00",
    )
    distant_time = score_news_item(
        "ECB Governing Council raises three key interest rates by 50 basis points",
        "Follow-up commentary four days later.",
        url="https://www.cnbc.com/2022/07/25/ecb-rates-review.html",
        published_at="2022-07-25T15:00:00+00:00",
    )

    clusters = cluster_news([wire1, official, wire2, unrelated, distant_time])
    assert len(clusters) == 3

    ecb_cluster = next(c for c in clusters if c.item_count == 3)
    assert ecb_cluster.lead_item.source == "ECB"
    assert ecb_cluster.lead_item.source_tier == "official_institution"
    assert set(ecb_cluster.sources) == {"REUTERS", "ECB", "FT"}


def test_summarize_news_mood_as_of_causality_wire_de_biasing_and_narration_gate() -> None:
    t_early = datetime(2025, 6, 18, 10, 0, tzinfo=ZoneInfo("UTC"))
    t_mid = datetime(2025, 6, 18, 14, 0, tzinfo=ZoneInfo("UTC"))
    t_future = datetime(2025, 6, 18, 20, 0, tzinfo=ZoneInfo("UTC"))

    dove_story = score_news_item(
        "SNB cuts policy rate by 25 basis points amid subdued inflation",
        "Swiss National Bank monetary easing addresses weak demand.",
        url="https://www.swissinfo.ch/eng/snb-rate-cut-june-2025",
        published_at=t_early,
    )
    # Three syndicated copies of one hawkish BOJ story at 14:00Z
    boj_copies = [
        score_news_item(
            "Bank of Japan signals rate hike and tighter monetary policy",
            "Governor Ueda cites persistent inflation pressures in Tokyo.",
            url=f"https://www.{dom}/boj-hawkish-june-2025",
            published_at=t_mid,
        )
        for dom in ("reuters.com", "ft.com", "bloomberg.com")
    ]
    future_story = score_news_item(
        "Emergency liquidity turmoil and bank run shock markets",
        "Severe disruption and systemic stress after close.",
        url="https://www.wsj.com/articles/late-shock-2025",
        published_at=t_future,
    )

    all_items = [dove_story, *boj_copies, future_story]

    # 1. At 12:00Z: only `dove_story` is causally known
    snap_12z = summarize_news_mood(all_items, as_of="2025-06-18T12:00:00+00:00")
    assert snap_12z.n_items == 1 and snap_12z.n_clusters == 1
    assert snap_12z.mean_tone < -0.2
    assert narrate.check_narration(snap_12z.summary_text) == snap_12z.summary_text

    # 2. At 15:00Z: `dove_story` (1 item) + `boj_copies` (3 syndicated items -> 1 cluster!) = 2 clusters!
    snap_15z = summarize_news_mood(all_items, as_of="2025-06-18T15:00:00+00:00", window_hours=12.0)
    assert snap_15z.n_items == 4 and snap_15z.n_clusters == 2
    assert 0.0 <= snap_15z.news_mood_index <= 100.0
    assert 0.0 <= snap_15z.regime_shift_pressure <= 1.0
    assert narrate.check_narration(snap_15z.summary_text) == snap_15z.summary_text
    assert answer_packs.validate_provenance(snap_15z.to_provenance()) == []

    # 3. Empty window passes `check_narration` cleanly
    snap_empty = summarize_news_mood(all_items, as_of="2025-06-17")
    assert snap_empty.n_items == 0 and snap_empty.news_mood_index == 50.0
    assert narrate.check_narration(snap_empty.summary_text) == snap_empty.summary_text
