"""Offline tests for `fxradar.docs.{schema,sources,ingest,understand}`."""

from __future__ import annotations

import dataclasses
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

# Ensure the active worktree's `src/` takes precedence over any sibling editable install.
_WT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_WT_SRC) not in sys.path:
    sys.path.insert(0, str(_WT_SRC))
import fxradar  # noqa: E402

if str(_WT_SRC / "fxradar") not in fxradar.__path__:
    fxradar.__path__.insert(0, str(_WT_SRC / "fxradar"))

from fxradar import answer_packs, cb_features, cb_text  # noqa: E402
from fxradar.docs import (  # noqa: E402
    ALL_COVERED_PAIRS,
    INSTITUTIONS,
    DisallowedSourceError,
    DocumentRecord,
    MarketMoodComposite,
    PoliteDocumentFetcher,
    SearchHit,
    build_document_record,
    chunk_document,
    effective_date,
    extract_facts,
    ingest_url,
    is_allowed_url,
    load_all_documents,
    load_cb_records,
    parse_feed_xml,
    save_document,
    segment_document,
    sha256_text,
    strip_html_boilerplate,
    validate_official_url,
)

CB_DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "cb"


@pytest.fixture(scope="module")
def cb_records() -> list[DocumentRecord]:
    return load_cb_records(CB_DATA_DIR)


@pytest.fixture(scope="module")
def cb_by_id(cb_records: list[DocumentRecord]) -> dict[str, DocumentRecord]:
    return {r.doc_id: r for r in cb_records}


# --------------------------------------------------------------------------------------
# 1. Schema, SHA-256 integrity, 17:00 NY effective_date, and Provenance
# --------------------------------------------------------------------------------------
def test_schema_dataclasses_are_frozen_and_verify_sha256(cb_records: list[DocumentRecord]) -> None:
    assert len(cb_records) >= 190
    sample = cb_records[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        sample.title = "mutated"  # type: ignore[misc]

    bad_payload = sample.to_dict()
    bad_payload["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="sha256 mismatch"):
        DocumentRecord.from_dict(bad_payload)


def test_effective_date_ny_close_rule_and_cb_parity(cb_records: list[DocumentRecord]) -> None:
    # Before 17:00 America/New_York -> same NY calendar date
    assert effective_date("2025-06-05T14:15:00+02:00") == pd.Timestamp("2025-06-05")
    assert effective_date("2025-06-18T16:59:59-04:00") == pd.Timestamp("2025-06-18")
    # At or after 17:00 America/New_York -> next NY calendar date
    assert effective_date("2025-06-18T17:00:00-04:00") == pd.Timestamp("2025-06-19")
    assert effective_date("2025-06-18T17:00:00.000001-04:00") == pd.Timestamp("2025-06-19")
    assert effective_date("2025-06-18T22:30:00-04:00") == pd.Timestamp("2025-06-19")
    # Naive datetime is rejected
    with pytest.raises(ValueError, match="timezone-aware"):
        effective_date(datetime(2025, 6, 18, 14, 0))

    # Bit-for-bit parity against `cb_features.effective_date` across every stored CB document
    for rec in cb_records:
        assert rec.effective_timestamp == cb_features.effective_date(rec.published_at)


def test_provenance_records_pass_answer_packs_validator(cb_records: list[DocumentRecord]) -> None:
    rec = cb_records[0]
    assert answer_packs.validate_provenance(rec.to_provenance()) == []

    chunks = chunk_document(rec)
    assert chunks
    assert answer_packs.validate_provenance(chunks[0].to_provenance()) == []

    comp = MarketMoodComposite(
        date="2025-06-18",
        mood_index=54.2,
        policy_dispersion=0.22,
        uncertainty_pulse=0.03,
        regime_shift_pressure=0.31,
        aggregate_tone=0.12,
        mean_abs_surprise=0.18,
        active_banks=4,
    )
    assert answer_packs.validate_provenance(comp.to_provenance()) == []

    hit = SearchHit(
        rank=1,
        score=0.82,
        bm25_score=3.4,
        ngram_score=0.65,
        recency_score=0.90,
        doc_id=rec.doc_id,
        institution=rec.institution,
        doc_type=rec.doc_type,
        title=rec.title,
        url=rec.url,
        domain=rec.domain,
        published_at=rec.published_at,
        effective_date=rec.effective_date_str,
        section=chunks[0].section_type,
        context_header=chunks[0].context_header,
        passage=chunks[0].passage,
        sha256=rec.sha256,
        passage_sha256=chunks[0].passage_sha256,
        artifact_path=rec.artifact_path,
        retrieved_at=rec.fetched_at,
    )
    assert answer_packs.validate_provenance(hit.to_provenance()) == []


# --------------------------------------------------------------------------------------
# 2. Official Allowlist, Polite Conditional Caching, Atomic Writes, Feeds & HTML
# --------------------------------------------------------------------------------------
def test_sources_allowlist_accepts_official_and_rejects_unapproved() -> None:
    expected_codes = {"FOMC", "ECB", "SNB", "BOE", "BIS", "IMF", "EUROSTAT", "BLS", "BEA"}
    assert expected_codes <= set(INSTITUTIONS)
    assert validate_official_url("https://www.federalreserve.gov/newsevents.htm").code == "FOMC"
    assert (
        validate_official_url("https://apps.bea.gov/rss/rss.xml", institution="BEA").code == "BEA"
    )
    assert (
        validate_official_url("https://www.bis.org/speeches/sp2501.htm", institution="BIS").code
        == "BIS"
    )

    # Reject non-HTTPS, third-party news, lookalike domains, and cross-institution mismatches
    assert not is_allowed_url("http://www.federalreserve.gov/newsevents.htm")
    assert not is_allowed_url("https://www.reuters.com/markets/currencies")
    assert not is_allowed_url("https://fakefederalreserve.gov/statement.htm")
    with pytest.raises(DisallowedSourceError):
        validate_official_url("https://www.ecb.europa.eu/press.html", institution="SNB")


def test_polite_fetcher_etag_and_last_modified_304_cache(tmp_path: Path) -> None:
    calls: list[dict[str, str]] = []
    html_bytes = (
        b"<html><head><title>BIS Speech</title></head><body>"
        b"<nav>Menu</nav><h1>Central bank communication and volatility</h1>"
        b"<p>Monetary policy clarity anchors expectations across currency markets.</p>"
        b"<footer>Cookie settings</footer></body></html>"
    )

    def mock_transport(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        calls.append(dict(headers))
        if headers.get("If-None-Match") == '"etag-v1"' and headers.get("If-Modified-Since"):
            return 304, {}, b""
        return (
            200,
            {"ETag": '"etag-v1"', "Last-Modified": "Wed, 18 Jun 2025 12:00:00 GMT"},
            html_bytes,
        )

    fetcher = PoliteDocumentFetcher(cache_dir=tmp_path / "http_cache", transport=mock_transport)
    url = "https://www.bis.org/review/r250618a.htm"

    r1 = fetcher.fetch(url)
    assert r1.status_code == 200 and not r1.from_cache and r1.body == html_bytes
    assert "If-None-Match" not in calls[0]

    r2 = fetcher.fetch(url)
    assert r2.status_code == 304 and r2.from_cache and r2.body == html_bytes
    assert calls[1]["If-None-Match"] == '"etag-v1"'
    assert calls[1]["If-Modified-Since"] == "Wed, 18 Jun 2025 12:00:00 GMT"

    # Ingest end-to-end into `docs_dir` and reload with `load_all_documents`
    docs_dir = tmp_path / "docs"
    rec = ingest_url(
        url,
        institution="BIS",
        doc_type="speech",
        published_at=date(2025, 6, 18),
        fetcher=fetcher,
        docs_dir=docs_dir,
    )
    assert "Menu" not in rec.text and "Cookie settings" not in rec.text
    assert "Monetary policy clarity" in rec.text
    loaded = load_all_documents(cb_dir=tmp_path / "empty_cb", docs_dir=docs_dir)
    assert len(loaded) == 1 and loaded[0].sha256 == rec.sha256


def test_rss_rdf_and_atom_feed_parsing_and_xxe_rejection() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Federal Reserve issues FOMC statement</title>
        <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20250618a.htm</link>
        <pubDate>Wed, 18 Jun 2025 14:00:00 -0400</pubDate>
        <description>&lt;p&gt;The Committee decided to maintain the policy rate.&lt;/p&gt;</description>
      </item>
      <item>
        <title>External mirror ignored</title>
        <link>https://example.com/mirror.htm</link>
        <pubDate>Wed, 18 Jun 2025 14:00:00 -0400</pubDate>
      </item>
    </channel></rss>"""
    rss_items = parse_feed_xml(rss_xml, institution="Fed")
    assert len(rss_items) == 1
    assert rss_items[0].institution == "FOMC"
    assert rss_items[0].doc_type == "monetary_policy_statement"
    assert "maintain the policy rate" in rss_items[0].summary

    atom_xml = """<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>Remarks by Governor on inflation persistence</title>
        <link rel="alternate" href="https://www.bankofengland.co.uk/speech/2025/june/remarks"/>
        <published>2025-06-19T12:00:00Z</published>
        <summary>Speech on wage dynamics and inflation expectations.</summary>
      </entry>
    </feed>"""
    atom_items = parse_feed_xml(atom_xml, institution="BoE")
    assert len(atom_items) == 1
    assert atom_items[0].institution == "BOE" and atom_items[0].doc_type == "speech"

    with pytest.raises(ValueError, match="DOCTYPE"):
        parse_feed_xml("<!DOCTYPE foo [<!ENTITY xxe 'bad'>]><rss/>", institution="ECB")


def test_strip_html_boilerplate_and_cb_corpus_count(cb_records: list[DocumentRecord]) -> None:
    import json

    idx = json.loads((CB_DATA_DIR / "index.json").read_text(encoding="utf-8"))
    assert len(cb_records) == idx["n_docs"]
    for rec, entry in zip(cb_records, idx["docs"], strict=True):
        assert rec.sha256 == entry["sha256"]
        assert rec.sha256 == cb_text.sha256_text(rec.text)

    html = (
        "<html><body><header>Top nav</header><h1>Eurostat CPI Release</h1>"
        "<p>Euro area annual inflation stood at 2.4% in May.</p>"
        "<p>For media inquiries, contact press office.</p></body></html>"
    )
    title, body = strip_html_boilerplate(html, institution="EUROSTAT")
    assert title == "Eurostat CPI Release"
    assert body == "Euro area annual inflation stood at 2.4% in May."


# --------------------------------------------------------------------------------------
# 3. Discourse Segmentation, Verbatim Contextual Chunks & Fact Extraction
# --------------------------------------------------------------------------------------
def test_verbatim_chunk_offsets_and_sha256_on_entire_cb_corpus(
    cb_records: list[DocumentRecord],
) -> None:
    """Every chunk of every real CB statement must be an exact slice of `doc.text`."""
    total_chunks = 0
    for rec in cb_records:
        secs = segment_document(rec)
        assert secs, f"no sections produced for {rec.doc_id}"
        for sec in secs:
            assert rec.text[sec.char_start : sec.char_end] == sec.text

        chunks = chunk_document(rec, sections=secs)
        assert chunks, f"no non-boilerplate chunks for {rec.doc_id}"
        for ch in chunks:
            assert rec.text[ch.char_start : ch.char_end] == ch.passage
            assert ch.passage in rec.text
            assert ch.passage_sha256 == sha256_text(ch.passage)
            assert ch.doc_sha256 == rec.sha256
            assert ch.context_header.startswith(f"[{rec.institution} | ")
            assert ch.contextualized_text == f"{ch.context_header}\n{ch.passage}"
            total_chunks += 1
    assert total_chunks >= len(cb_records)


def test_discourse_sections_and_fact_extraction_on_real_cb_statements(
    cb_by_id: dict[str, DocumentRecord],
) -> None:
    # 1. FOMC 2022-06-15: mixed-fraction target range 1-1/2 to 1-3/4% + 10-1 roll-call vote
    fomc = cb_by_id["FOMC_2022-06-15"]
    fomc_secs = {s.section_type for s in segment_document(fomc)}
    assert {"decision", "forward_guidance", "dissent_vote"} <= fomc_secs
    fomc_facts = extract_facts(fomc)
    fomc_rates = [f for f in fomc_facts if f.fact_type == "rate_level"]
    assert any(
        f.attrs_dict().get("range_low") == 1.5 and f.attrs_dict().get("range_high") == 1.75
        for f in fomc_rates
    )
    fomc_votes = [f.value for f in fomc_facts if f.fact_type == "vote_split"]
    assert "10-1" in fomc_votes

    # 2. ECB 2022-07-21: +50 bps hike, TPI financial_stability section, boilerplate press note
    ecb = cb_by_id["ECB_2022-07-21"]
    ecb_secs = segment_document(ecb)
    ecb_sec_types = {s.section_type for s in ecb_secs}
    assert {"decision", "forward_guidance", "financial_stability", "boilerplate"} <= ecb_sec_types
    ecb_facts = extract_facts(ecb, sections=ecb_secs)
    assert any(f.fact_type == "rate_move_bps" and f.value == 50 for f in ecb_facts)
    assert any(f.fact_type == "rate_level" and f.attrs_dict().get("mro") == 0.50 for f in ecb_facts)

    # 3. SNB 2022-06-16: Unicode minus −0.25% rate level and "half a percentage point" -> +50 bps
    snb = cb_by_id["SNB_2022-06-16"]
    snb_facts = extract_facts(snb)
    assert any(f.fact_type == "rate_level" and f.value == -0.25 for f in snb_facts)
    assert any(f.fact_type == "rate_move_bps" and f.value == 50 for f in snb_facts)

    # 4. BOE 2022-08-04: 8-1 vote split, 0.5 percentage points -> +50 bps, 1.75% Bank Rate, horizons
    boe = cb_by_id["BOE_2022-08-04"]
    boe_facts = extract_facts(boe)
    assert any(f.fact_type == "vote_split" and f.value == "8-1" for f in boe_facts)
    assert any(f.fact_type == "rate_move_bps" and f.value == 50 for f in boe_facts)
    assert any(f.fact_type == "rate_level" and f.value == 1.75 for f in boe_facts)
    horizons = {f.value for f in boe_facts if f.fact_type == "policy_horizon"}
    assert "2022 q4" in horizons and "in the medium term" in horizons


def test_extractor_recognizes_all_23_covered_pairs_and_cuts(tmp_path: Path) -> None:
    from fxradar import universes

    expected_unique = {p for u in universes.UNIVERSES.values() for p in u.pairs}
    assert set(ALL_COVERED_PAIRS) == expected_unique
    assert sum(len(u.pairs) for u in universes.UNIVERSES.values()) == 23
    pair_str = ", ".join(f"{p[:3]}/{p[3:]}" if "-" not in p else p for p in ALL_COVERED_PAIRS)
    rec = build_document_record(
        institution="BIS",
        doc_type="research_bulletin",
        title="Cross-market volatility review",
        url="https://www.bis.org/publ/qtrpdf/r_qt2506.htm",
        published_at=datetime(2025, 6, 15, 12, 0, tzinfo=ZoneInfo("Europe/Zurich")),
        text=(
            f"The central bank voted unanimously to cut interest rates by 25 basis points "
            f"over the medium term across {pair_str}."
        ),
    )
    save_document(rec, docs_dir=tmp_path)
    facts = extract_facts(rec)
    found_pairs = {str(f.value) for f in facts if f.fact_type == "pair_mention"}
    assert found_pairs == set(ALL_COVERED_PAIRS)
    assert any(f.fact_type == "rate_move_bps" and f.value == -25 for f in facts)
    assert any(f.fact_type == "vote_split" and f.value == "unanimous" for f in facts)


def test_extended_fact_types_macro_intervention_and_speakers_preserve_exact_offsets(
    cb_by_id: dict[str, DocumentRecord],
) -> None:
    # 1. Real CB statements: SNB_2022-06-16 has inflation 2.9%, FX intervention preparedness, Thomas Jordan
    snb = cb_by_id["SNB_2022-06-16"]
    snb_facts = extract_facts(snb)
    for f in snb_facts:
        assert snb.text[f.char_start : f.char_end] == f.raw_span
    assert any(f.fact_type == "fx_intervention" and f.value == "preparedness" for f in snb_facts)
    assert any(
        f.fact_type == "macro_indicator" and f.value == 2.9 and f.unit == "percent"
        for f in snb_facts
    )

    # Real FOMC_2022-06-15 has Jerome H. Powell, Chair speaker attribution
    fomc = cb_by_id["FOMC_2022-06-15"]
    fomc_facts = extract_facts(fomc)
    for f in fomc_facts:
        assert fomc.text[f.char_start : f.char_end] == f.raw_span
    speakers = [f for f in fomc_facts if f.fact_type == "speaker_attribution"]
    assert any(
        "Powell" in str(f.value) and f.attrs_dict().get("institution") == "FOMC" for f in speakers
    )

    # 2. Multi-indicator & multi-speaker G10 official document
    rec = build_document_record(
        institution="BIS",
        doc_type="speech",
        title="Central Bank Panel Remarks",
        url="https://www.bis.org/speeches/sp250901.htm",
        published_at="2025-09-01T12:00:00+02:00",
        text=(
            "President Christine Lagarde noted that HICP inflation stood at 2.2%, while "
            "manufacturing PMI came in at 49.5. Chair Jerome Powell reported that the "
            "unemployment rate stood at 4.1% and nonfarm payrolls added 185,000. "
            "Governor Kazuo Ueda, Governor Andrew Bailey, Chairman Martin Schlegel, "
            "Governor Tiff Macklem, and Governor Michele Bullock discussed currency interventions "
            "and intervened in the foreign exchange market during periods of acute volatility."
        ),
    )
    facts = extract_facts(rec)
    for f in facts:
        assert rec.text[f.char_start : f.char_end] == f.raw_span

    macro_map = {
        f.attrs_dict()["indicator"]: (f.value, f.unit)
        for f in facts
        if f.fact_type == "macro_indicator"
    }
    assert macro_map["hicp"] == (2.2, "percent")
    assert macro_map["pmi"] == (49.5, "index")
    assert macro_map["unemployment"] == (4.1, "percent")
    assert macro_map["payrolls"] == (185000.0, "count")

    fx_int = [f for f in facts if f.fact_type == "fx_intervention"]
    assert len(fx_int) >= 1

    spk_insts = {
        str(f.value).split()[-1]: f.attrs_dict()["institution"]
        for f in facts
        if f.fact_type == "speaker_attribution"
    }
    assert spk_insts["Lagarde"] == "ECB"
    assert spk_insts["Powell"] == "FOMC"
    assert spk_insts["Ueda"] == "BOJ"
    assert spk_insts["Bailey"] == "BOE"
    assert spk_insts["Schlegel"] == "SNB"
    assert spk_insts["Macklem"] == "BOC"
    assert spk_insts["Bullock"] == "RBA"


def test_chunk_and_search_hit_source_tier_provenance() -> None:
    from fxradar.docs.ingest import build_news_document_record

    news_rec = build_news_document_record(
        url="https://www.reuters.com/markets/currencies/fx-update-2025-06-10",
        title="FX Volatility Update",
        published_at="2025-06-10T14:00:00+00:00",
        text="Currency markets digested central bank interest rate decisions calmly.",
    )
    assert news_rec.source_tier == "financial_news"
    chunks = chunk_document(news_rec)
    assert chunks and chunks[0].source_tier == "financial_news"
    c_prov = chunks[0].to_provenance()
    assert c_prov["source_tier"] == "financial_news"
    assert answer_packs.validate_provenance(c_prov) == []

    hit = SearchHit(
        rank=1,
        score=0.75,
        bm25_score=2.5,
        ngram_score=0.5,
        recency_score=0.9,
        doc_id=news_rec.doc_id,
        institution=news_rec.institution,
        doc_type=news_rec.doc_type,
        title=news_rec.title,
        url=news_rec.url,
        domain=news_rec.domain,
        published_at=news_rec.published_at,
        effective_date=news_rec.effective_date_str,
        section=chunks[0].section_type,
        context_header=chunks[0].context_header,
        passage=chunks[0].passage,
        sha256=news_rec.sha256,
        passage_sha256=chunks[0].passage_sha256,
        artifact_path=news_rec.artifact_path,
        retrieved_at=news_rec.fetched_at,
        source_tier=news_rec.source_tier,
    )
    assert hit.to_dict()["source_tier"] == "financial_news"
    h_prov = hit.to_provenance()
    assert h_prov["source_tier"] == "financial_news"
    assert answer_packs.validate_provenance(h_prov) == []
