"""Integration & evaluation tests for `fxradar.docs.search` upgrades, `fxradar.docs.retriever`
(`HybridRetriever` RRF fusion + historical `as_of` causality guard), `RadarChatSession`
`macro_news` lane, and CLI `docs search` / `news search` commands."""

from __future__ import annotations

import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from fxradar import answer_packs, cli, narrate
from fxradar.ask import config as ask_config
from fxradar.docs.ingest import build_document_record
from fxradar.docs.retriever import (
    HybridRetriever,
    is_historical_as_of,
    rrf_fuse,
)
from fxradar.docs.schema import sha256_text
from fxradar.docs.search import DocumentSearchIndex, expand_query_terms
from fxradar.docs.tavily import TavilyClient, TavilyError
from fxradar.qa import RadarChatSession, gates

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated_ask_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ask_config, "CACHE_DIR", tmp_path / "ask_cache")


# ---------------------------------------------------------------------------------------------
# 1. Multilingual Query Expansion, Phrase Boost, Incremental `add_documents`, & Dir Fingerprint
# ---------------------------------------------------------------------------------------------


def test_multilingual_and_fx_domain_query_expansion_weights() -> None:
    # Literal tokens carry weight 1.0; expanded synonyms carry 0.45 and never overwrite 1.0
    de_terms = expand_query_terms("SNB Leitzins Teuerung")
    assert de_terms["snb"] == 1.0
    assert de_terms["leitzins"] == 1.0
    assert de_terms["policy"] == pytest.approx(0.45)
    assert de_terms["rate"] == pytest.approx(0.45)
    assert de_terms["inflation"] == pytest.approx(0.45)

    fr_terms = expand_query_terms("BCE taux directeur inflation")
    assert fr_terms["bce"] == 1.0
    assert fr_terms["inflation"] == 1.0  # literal in query -> stays 1.0, not downgraded to 0.45!
    assert fr_terms["ecb"] == pytest.approx(0.45)
    assert fr_terms["policy"] == pytest.approx(0.45)

    fx_slang = expand_query_terms("cable QT loonie kiwi")
    assert fx_slang["gbp"] == pytest.approx(0.45)
    assert fx_slang["quantitative"] == pytest.approx(0.45)
    assert fx_slang["tightening"] == pytest.approx(0.45)
    assert fx_slang["cad"] == pytest.approx(0.45)
    assert fx_slang["nzd"] == pytest.approx(0.45)


def test_multilingual_search_retrieves_english_cb_statements_and_toggle() -> None:
    idx = DocumentSearchIndex.from_directories(
        cb_dir=ROOT / "data" / "cb",
        docs_dir=ROOT / "data" / "docs",
    )
    # Pure German query with zero English overlap ("EZB Zinsentscheid Teuerung")
    hits_expanded = idx.search("EZB Zinsentscheid Teuerung", top_k=3, expand_query=True)
    assert len(hits_expanded) >= 1
    assert hits_expanded[0].institution == "ECB"

    # With expand_query=False, literal German words have zero BM25 matches in English CB texts
    hits_literal = idx.search("Zinsentscheid Teuerung", top_k=3, expand_query=False)
    assert all(h.bm25_score == 0.0 for h in hits_literal)


def test_exact_contiguous_phrase_boost_outranks_scattered_tokens() -> None:
    d_scattered = build_document_record(
        institution="ECB",
        doc_type="press_release",
        title="ECB Note A",
        url="https://www.ecb.europa.eu/press/pr/a.html",
        published_at="2025-07-01T14:15:00+02:00",
        text=(
            "The instrument supports smooth monetary policy across jurisdictions; "
            "protection against fragmentation remains essential for transmission."
        ),
    )
    d_exact = build_document_record(
        institution="ECB",
        doc_type="press_release",
        title="ECB Note B",
        url="https://www.ecb.europa.eu/press/pr/b.html",
        published_at="2025-07-01T14:15:00+02:00",
        text=(
            "The Governing Council approved the Transmission Protection Instrument "
            "to support effective monetary policy across all euro area countries."
        ),
    )
    idx = DocumentSearchIndex([d_scattered, d_exact])
    hits = idx.search("Transmission Protection Instrument", as_of="2025-07-02", top_k=2)
    assert len(hits) == 2
    assert hits[0].doc_id == d_exact.doc_id
    assert hits[0].score > hits[1].score


def test_incremental_add_documents_deduplicates_and_updates_index() -> None:
    d1 = build_document_record(
        institution="SNB",
        doc_type="press_release",
        title="SNB Assessment 1",
        url="https://www.snb.ch/en/pr1",
        published_at="2025-03-20T09:30:00+01:00",
        text="The Swiss National Bank lowers the SNB policy rate by 0.25 percentage points.",
    )
    d2 = build_document_record(
        institution="FOMC",
        doc_type="press_release",
        title="FOMC Statement",
        url="https://www.federalreserve.gov/pr2",
        published_at="2025-05-07T14:00:00-04:00",
        text="The Committee decided to maintain the target range for overnight reverse repurchase operations.",
    )
    idx = DocumentSearchIndex([d1])
    assert idx.n_documents == 1

    # Re-adding d1 is a no-op returning 0
    assert idx.add_documents([d1]) == 0
    assert idx.n_documents == 1

    # Adding [d1, d2] adds only d2 (returns 1) and makes d2 searchable immediately
    assert idx.add_documents([d1, d2]) == 1
    assert idx.n_documents == 2
    hits = idx.search("overnight reverse repurchase", as_of="2025-05-10")
    assert len(hits) == 1 and hits[0].doc_id == d2.doc_id


def test_from_directories_cache_detects_changes_without_index_json(tmp_path: Path) -> None:
    cb_empty = tmp_path / "cb_custom"
    docs_custom = tmp_path / "docs_custom"
    cb_empty.mkdir()
    docs_custom.mkdir()

    rec1 = build_document_record(
        institution="BIS",
        doc_type="research_bulletin",
        title="BIS FX Swaps",
        url="https://www.bis.org/publ/b1.htm",
        published_at="2025-09-10T12:00:00+02:00",
        text="Cross-currency basis swap spreads widened modestly at quarter-end.",
    )
    (docs_custom / f"{rec1.doc_id}.json").write_text(json.dumps(rec1.to_dict()), encoding="utf-8")
    idx1 = DocumentSearchIndex.from_directories(cb_dir=cb_empty, docs_dir=docs_custom)
    idx1_again = DocumentSearchIndex.from_directories(cb_dir=cb_empty, docs_dir=docs_custom)
    assert idx1 is idx1_again
    assert idx1.n_documents == 1

    # Adding a second JSON file invalidates the directory fingerprint even without cb/index.json
    rec2 = build_document_record(
        institution="IMF",
        doc_type="press_release",
        title="IMF Reserve Data",
        url="https://www.imf.org/en/News/Articles/cofer1",
        published_at="2025-10-01T10:00:00-04:00",
        text="Allocated foreign exchange reserves data released under the COFER survey.",
    )
    (docs_custom / f"{rec2.doc_id}.json").write_text(json.dumps(rec2.to_dict()), encoding="utf-8")
    idx2 = DocumentSearchIndex.from_directories(cb_dir=cb_empty, docs_dir=docs_custom)
    assert idx2 is not idx1
    assert idx2.n_documents == 2


# ---------------------------------------------------------------------------------------------
# 2. Golden Corpus Retrieval Benchmark (`Recall@3 >= 0.90`, `MRR >= 0.80`, `< 5ms` Latency)
# ---------------------------------------------------------------------------------------------


def test_golden_corpus_recall_mrr_and_sub_5ms_local_latency() -> None:
    idx = DocumentSearchIndex.from_directories(
        cb_dir=ROOT / "data" / "cb",
        docs_dir=ROOT / "data" / "docs",
    )
    golden_cases: list[tuple[str, str | None, str, Any]] = [
        (
            "pandemic emergency purchase programme PEPP",
            "ECB",
            "2020-12-31",
            lambda h: h.institution == "ECB" and "pepp" in h.passage.lower(),
        ),
        (
            "Transmission Protection Instrument TPI",
            "ECB",
            "2022-07-31",
            lambda h: h.doc_id == "ECB_2022-07-21",
        ),
        (
            "raises the SNB policy rate by 50 basis points",
            "SNB",
            "2022-06-30",
            lambda h: h.doc_id == "SNB_2022-06-16",
        ),
        (
            "SNB Leitzins Teuerung",
            "SNB",
            "2025-12-31",
            lambda h: h.institution == "SNB"
            and ("policy rate" in h.passage.lower() or "inflation" in h.passage.lower()),
        ),
        (
            "BCE taux directeurs inflation",
            "ECB",
            "2025-12-31",
            lambda h: h.institution == "ECB",
        ),
        (
            "gilt sales Asset Purchase Facility",
            "BOE",
            "2023-12-31",
            lambda h: h.institution == "BOE"
            and ("gilt" in h.passage.lower() or "asset purchase" in h.passage.lower()),
        ),
        (
            "target range for the federal funds rate 5-1/4 to 5-1/2 percent",
            "FOMC",
            "2023-08-01",
            lambda h: h.doc_id == "FOMC_2023-07-26",
        ),
        (
            "target range 1-1/2 to 1-3/4 percent",
            "FOMC",
            "2022-06-20",
            lambda h: h.doc_id == "FOMC_2022-06-15",
        ),
        (
            "targeted longer-term refinancing operations TLTRO",
            "ECB",
            "2022-12-31",
            lambda h: h.institution == "ECB" and "refinancing" in h.passage.lower(),
        ),
        (
            "foreign currency purchases sales interventions",
            "SNB",
            "2024-12-31",
            lambda h: h.institution == "SNB" and "foreign currency" in h.passage.lower(),
        ),
        (
            "cable quantitative tightening Bank Rate",
            "BOE",
            "2024-12-31",
            lambda h: h.institution == "BOE",
        ),
        (
            "voted unanimously to maintain Bank Rate",
            "BOE",
            "2022-12-31",
            lambda h: h.institution == "BOE" and "voted" in h.passage.lower(),
        ),
    ]

    # Warm NumPy paths once
    _ = idx.search("inflation", as_of="2025-12-31", top_k=3)

    hits_at_3 = 0
    rr_scores: list[float] = []
    latencies_ms: list[float] = []

    for query, inst, as_of_val, matcher in golden_cases:
        t0 = time.perf_counter()
        hits = idx.search(query, institution=inst, as_of=as_of_val, top_k=5)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        found_rank: int | None = None
        for r_idx, h in enumerate(hits, start=1):
            if matcher(h):
                found_rank = r_idx
                break
        if found_rank is not None and found_rank <= 3:
            hits_at_3 += 1
        rr_scores.append(1.0 / found_rank if found_rank is not None else 0.0)

    recall_at_3 = hits_at_3 / len(golden_cases)
    mrr = sum(rr_scores) / len(golden_cases)
    median_ms = statistics.median(latencies_ms)

    assert recall_at_3 >= 0.90, f"Recall@3={recall_at_3:.3f} (< 0.90)"
    assert mrr >= 0.80, f"MRR={mrr:.3f} (< 0.80)"
    assert median_ms < 5.0, f"median search latency {median_ms:.2f}ms exceeded 5ms budget"


# ---------------------------------------------------------------------------------------------
# 3. `HybridRetriever`: Historical `as_of` Firewall, RRF Fusion, Dedup, and Error Fallback
# ---------------------------------------------------------------------------------------------


def test_historical_as_of_blocks_live_tavily_with_zero_transport_calls() -> None:
    ref_now = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    assert is_historical_as_of("2025-12-31", reference_now=ref_now) is True
    assert is_historical_as_of("2026-11-28", reference_now=ref_now) is True
    assert is_historical_as_of("2026-11-29T08:00:00Z", reference_now=ref_now) is True
    assert is_historical_as_of("2026-11-29", reference_now=ref_now) is False
    assert is_historical_as_of(None, reference_now=ref_now) is False

    transport_calls: list[str] = []

    def _spy_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        transport_calls.append(url)
        raise AssertionError("live Tavily MUST NEVER be called on historical as_of!")

    tavily = TavilyClient(api_key="tvly-live-key", transport=_spy_transport)
    retriever = HybridRetriever.from_directories(
        cb_dir=ROOT / "data" / "cb",
        docs_dir=ROOT / "data" / "docs",
        tavily_client=tavily,
    )

    for hist_as_of in ("2022-12-31", "2026-11-28", "2026-11-29T09:00:00+00:00"):
        res = retriever.retrieve(
            "ECB interest rate decision",
            as_of=hist_as_of,
            live=True,
            include_news=True,
            reference_now=ref_now,
        )
        assert res.diagnostics.live_blocked_reason == "historical_as_of"
        assert res.diagnostics.tavily_official_hits == 0
        assert res.diagnostics.tavily_news_hits == 0
        assert len(res.hits) >= 1

        news_res = retriever.retrieve_news(
            "ECB inflation",
            as_of=hist_as_of,
            live=True,
            reference_now=ref_now,
        )
        assert news_res.diagnostics.live_blocked_reason == "historical_as_of"

    assert len(transport_calls) == 0


def test_hybrid_rrf_fusion_corroboration_post_filter_and_dedup() -> None:
    ref_now = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    idx = DocumentSearchIndex.from_directories(
        cb_dir=ROOT / "data" / "cb",
        docs_dir=ROOT / "data" / "docs",
    )
    # Pick the 2nd distinct document returned by the exact test query so RRF corroboration boosts it to #1
    sample_local = idx.search("deposit facility policy rate", as_of="2026-11-29", top_k=6)
    distinct_docs = []
    seen_doc_ids: set[str] = set()
    for h in sample_local:
        if h.doc_id not in seen_doc_ids:
            seen_doc_ids.add(h.doc_id)
            distinct_docs.append(h)
    assert len(distinct_docs) >= 2
    corroborated = distinct_docs[1]

    def _mock_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        if payload.get("topic") == "news":
            return 200, {
                "request_id": "news-rrf",
                "usage": {"credits": 1.0},
                "results": [
                    # Near-duplicate wire stories -> deduplicated
                    {
                        "title": "SNB signals steady policy stance amid subdued Swiss inflation",
                        "url": "https://www.reuters.com/markets/snb-steady-policy-2026-11-29/",
                        "content": "Swiss National Bank policymakers highlighted subdued Swiss CPI inflation.",
                        "published_date": "2026-11-29T09:00:00Z",
                    },
                    {
                        "title": "SNB signals steady policy stance amid subdued Swiss inflation",
                        "url": "https://www.swissinfo.ch/eng/snb-steady-policy-2026-11-29/",
                        "content": "Swiss National Bank policymakers highlighted subdued Swiss CPI inflation.",
                        "published_date": "2026-11-29T09:05:00Z",
                    },
                    # Future-dated item beyond as_of="2026-11-29" -> discarded by post-filter!
                    {
                        "title": "Future Dec 2026 leak",
                        "url": "https://www.ft.com/content/future-leak-2026-12-15",
                        "content": "Future December policy preview that must not pass as_of.",
                        "published_date": "2026-12-15T10:00:00Z",
                    },
                ],
            }
        return 200, {
            "request_id": "off-rrf",
            "usage": {"credits": 1.0},
            "results": [
                # Corroborates local rank-2 ECB statement (same canonical URL)
                {
                    "title": corroborated.title,
                    "url": corroborated.url + "?utm_source=tavily",
                    "content": corroborated.passage,
                    "published_date": corroborated.published_at,
                },
                # Fresh BOJ statement not in local data/cb
                {
                    "title": "BOJ Monetary Policy Statement",
                    "url": "https://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261129a.htm",
                    "content": "The Bank of Japan maintained the overnight call rate guideline at 0.5 percent.",
                    "published_date": "2026-11-29T03:00:00Z",
                },
            ],
        }

    tavily = TavilyClient(api_key="tvly-test", transport=_mock_transport, now_fn=lambda: ref_now)
    retriever = HybridRetriever(idx, tavily_client=tavily, now_fn=lambda: ref_now)

    res = retriever.retrieve(
        "deposit facility policy rate",
        as_of="2026-11-29",
        live=True,
        include_news=True,
        top_k=6,
        reference_now=ref_now,
    )
    assert res.diagnostics.live_blocked_reason is None
    assert res.diagnostics.tavily_official_hits == 2
    assert res.diagnostics.tavily_news_hits == 1  # duplicate wire & future-dated item removed!
    assert res.diagnostics.credits_spent == pytest.approx(2.0)

    # Corroborated hit appears at rank 1 without URL duplication, and every hit has mood + sha256
    urls = [h.url for h in res.hits]
    assert len(urls) == len(set(urls))
    assert res.hits[0].url == corroborated.url
    for h in res.hits:
        assert h.mood is not None
        assert h.passage_sha256 == sha256_text(h.passage)
        assert h.effective_date <= "2026-11-29"


def test_hybrid_retriever_degrades_gracefully_on_tavily_failure() -> None:
    def _boom(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        raise TavilyError("upstream 503")

    tavily = TavilyClient(api_key="tvly-test", max_retries=1, transport=_boom)
    retriever = HybridRetriever.from_directories(
        cb_dir=ROOT / "data" / "cb",
        docs_dir=ROOT / "data" / "docs",
        tavily_client=tavily,
    )
    res = retriever.retrieve("SNB policy rate", live=True, top_k=3)
    assert res.diagnostics.live_blocked_reason == "live_error:TavilyError"
    assert len(res.hits) == 3  # local corpus still served seamlessly!


def test_rrf_fuse_empty_and_single_list_edge_cases() -> None:
    assert rrf_fuse([], top_k=5) == []
    assert rrf_fuse([([], 1.0)], top_k=5) == []


# ---------------------------------------------------------------------------------------------
# 4. `RadarChatSession` `macro_news` Route + G10 Banks + CLI `docs search` / `news search`
# ---------------------------------------------------------------------------------------------


def test_chat_session_macro_news_route_and_two_tier_domain_isolation() -> None:
    ref_now = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)

    def _news_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        if payload.get("topic") == "news":
            return 200, {
                "request_id": "chat-news-1",
                "usage": {"credits": 1.0},
                "results": [
                    {
                        "title": "Euro area inflation eases in flash Eurostat estimate",
                        "url": "https://www.reuters.com/markets/europe/euro-inflation-2026-11-29/",
                        "content": "Euro area annual HICP inflation stood at 2.1 percent in November according to flash figures.",
                        "published_date": "2026-11-29T10:15:00Z",
                    }
                ],
            }
        return 200, {
            "request_id": "chat-boj-1",
            "usage": {"credits": 1.0},
            "results": [
                {
                    "title": "Bank of Japan Monetary Policy Statement",
                    "url": "https://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261129a.htm",
                    "content": "The Bank of Japan decided to encourage the uncollateralized overnight call rate to remain at around 0.5 percent.",
                    "published_date": "2026-11-29T03:00:00Z",
                }
            ],
        }

    tavily = TavilyClient(api_key="tvly-test", transport=_news_transport, now_fn=lambda: ref_now)
    retriever = HybridRetriever.from_directories(
        cb_dir=ROOT / "data" / "cb",
        docs_dir=ROOT / "data" / "docs",
        tavily_client=tavily,
    )

    # 1. With allow_live_search=True, macro news queries route to `macro_news` and pass all 5 gates
    session_live = RadarChatSession(
        data_dir=ROOT / "data",
        retriever=retriever,
        allow_live_search=True,
    )
    t_news = session_live.ask("What are the latest Reuters headlines on euro inflation?")
    assert t_news.route == "macro_news"
    assert t_news.gate_report.passed, t_news.gate_report
    assert t_news.evidence is not None and t_news.evidence.domain == "reuters.com"
    assert "2.1 percent" in t_news.quote
    assert gates.check_direction_words(t_news.text) == []
    assert narrate.check_narration(t_news.text)
    assert answer_packs.validate_provenance(t_news.provenance[0]) == []
    assert t_news.provenance[0]["source_tier"] == "financial_news"

    # 2. G10 central bank (`BoJ`) official statement query resolves via `HybridRetriever`
    t_boj = session_live.ask("What did the BoJ decide in its statement?")
    assert t_boj.route == "official_fact"
    assert t_boj.institution == "BoJ"
    assert t_boj.gate_report.passed
    assert t_boj.evidence is not None and t_boj.evidence.domain == "boj.or.jp"

    # 3. Direction/advice guard STILL blocks directional news queries before retrieval!
    t_banned = session_live.ask("Given the Reuters news, will EUR/USD rally tomorrow?")
    assert t_banned.route == "direction_or_advice"
    assert t_banned.source == "refusal"
    assert t_banned.gate_report.passed

    # 4. Offline session (`allow_live_search=False`) returns clean non-crashing `macro_news` response
    session_offline = RadarChatSession(
        data_dir=ROOT / "data",
        retriever=retriever,
        allow_live_search=False,
    )
    t_off = session_offline.ask("Any macro news headlines today?")
    assert t_off.route == "macro_news"
    assert t_off.gate_report.passed


def test_cli_docs_search_flags_and_news_search_subcommand(
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_dir = str(ROOT / "data")

    # 1. `fxradar docs search` with `--window`, `--no-expand`, and `--json` diagnostics
    rc = cli.main(
        [
            "docs",
            "search",
            "policy rate",
            "--institution",
            "SNB",
            "--window",
            "year",
            "--no-expand",
            "--as-of",
            "2025-12-31",
            "--k",
            "2",
            "--data-dir",
            data_dir,
            "--json",
        ]
    )
    assert rc == 0
    docs_out = json.loads(capsys.readouterr().out)
    assert docs_out["count"] >= 1
    assert docs_out["diagnostics"]["mode"] == "local_only"
    assert docs_out["diagnostics"]["live_blocked_reason"] == "disabled"

    # 2. `fxradar news search` offline + `--live` with historical `--as-of` (blocked cleanly!)
    rc_news = cli.main(
        [
            "news",
            "search",
            "ECB inflation",
            "--live",
            "--days",
            "7",
            "--as-of",
            "2025-06-01",
            "--data-dir",
            data_dir,
            "--json",
        ]
    )
    assert rc_news == 0
    news_out = json.loads(capsys.readouterr().out)
    assert news_out["diagnostics"]["mode"] == "news_only"
    assert news_out["diagnostics"]["live_blocked_reason"] == "historical_as_of"

    rc_news_human = cli.main(
        ["news", "search", "FX policy", "--days", "14", "--data-dir", data_dir]
    )
    assert rc_news_human == 0
    assert "News search:" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("query", "expected_synonym"),
    [
        ("Zinsen Leitzins", "interest"),
        ("Teuerung Preisstabilität", "inflation"),
        ("Geldpolitik Lagebeurteilung", "monetary"),
        ("taux directeurs BCE", "ecb"),
        ("politique monétaire", "policy"),
        ("renchérissement chômage", "unemployment"),
        ("PEPP TPI TLTRO", "transmission"),
        ("swissie Franken", "chf"),
        ("aussie RBA", "aud"),
        ("loonie BoC", "cad"),
        ("kiwi RBNZ", "nzd"),
        ("cable sterling", "gbp"),
    ],
)
def test_parametrized_multilingual_and_slang_expansions(query: str, expected_synonym: str) -> None:
    expanded = expand_query_terms(query)
    assert expected_synonym in expanded
    assert 0.0 < expanded[expected_synonym] <= 1.0


def test_persist_dir_and_ingest_live_to_index_opt_in(tmp_path: Path) -> None:
    ref_now = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    persist = tmp_path / "persisted_docs"

    d_seed = build_document_record(
        institution="SNB",
        doc_type="press_release",
        title="SNB Seed",
        url="https://www.snb.ch/en/seed",
        published_at="2026-09-24T09:30:00+02:00",
        text="The Swiss National Bank maintains price stability.",
    )
    idx = DocumentSearchIndex([d_seed])
    assert idx.n_documents == 1

    def _transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        return 200, {
            "request_id": "persist-1",
            "usage": {"credits": 1.0},
            "results": [
                {
                    "title": "Riksbank Policy Rate Decision",
                    "url": "https://www.riksbank.se/en-gb/press/2026/rate-decision/",
                    "content": "Sveriges Riksbank decided to hold the policy rate at 2.75 percent.",
                    "published_date": "2026-11-29T08:30:00Z",
                }
            ],
        }

    tavily = TavilyClient(api_key="tvly-test", transport=_transport, now_fn=lambda: ref_now)
    retriever = HybridRetriever(
        idx,
        tavily_client=tavily,
        persist_dir=persist,
        ingest_live_to_index=True,
        now_fn=lambda: ref_now,
    )
    res = retriever.retrieve("Riksbank policy rate", live=True, reference_now=ref_now)
    assert len(res.records) == 1
    assert idx.n_documents == 2  # dynamically ingested into index
    saved_files = list(persist.glob("RIKSBANK_*.json"))
    assert len(saved_files) == 1


def test_cold_subprocess_import_no_circular_dependency() -> None:
    """Pin that cold-importing `fxradar.docs.retriever` or `fxradar.docs.tavily` in a fresh
    interpreter never triggers circular `ImportError` via `fxradar.ask`."""
    import os
    import subprocess
    import sys

    src_root = str(Path(__file__).resolve().parents[1] / "src")
    env = {**os.environ, "PYTHONPATH": src_root}
    for stmt in (
        "from fxradar.docs.retriever import HybridRetriever, is_historical_as_of",
        "from fxradar.docs.tavily import TavilyClient, TavilySearchRequest",
        "from fxradar.ask import retrieve; from fxradar.docs.retriever import HybridRetriever",
    ):
        proc = subprocess.run(
            [sys.executable, "-c", stmt],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"cold import failed for {stmt!r}: {proc.stderr}"


def test_chat_subdomain_gate_g2_macro_news_vs_official_fact() -> None:
    """Pin Gate G2 subdomain handling in `RadarChatSession._finalize`:
    1. Valid news subdomains (`uk.investing.com`, `markets.ft.com`) pass G2 on `macro_news`.
    2. News subdomains (`uk.investing.com`) are STILL rejected by G2 on `official_fact`!
    3. Official subdomains (`data.ecb.europa.eu`) pass G2 on `official_fact`.
    4. Lookalike domains (`evilinvesting.com`) are rejected by G2 on `macro_news`.
    """
    from fxradar.ask import retrieve as ask_retrieve

    ref_now = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)

    def _news_sub_transport(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
    ):
        return 200, {
            "request_id": "sub-news-1",
            "usage": {"credits": 1.0},
            "results": [
                {
                    "title": "UK Investing FX Macro Wire",
                    "url": "https://uk.investing.com/news/forex-news/central-bank-liquidity-2026",
                    "content": "Allow-listed macro news desk notes steady central-bank liquidity conditions.",
                    "published_date": "2026-11-29T09:00:00Z",
                }
            ],
        }

    tavily_sub = TavilyClient(
        api_key="tvly-test", transport=_news_sub_transport, now_fn=lambda: ref_now
    )
    ret_sub = HybridRetriever(
        DocumentSearchIndex([]), tavily_client=tavily_sub, now_fn=lambda: ref_now
    )
    sess = RadarChatSession(retriever=ret_sub, allow_live_search=True)

    # 1. `uk.investing.com` passes Gate G2 on `macro_news`
    resp_news = sess.ask("What are the latest FX news headlines on Investing.com?")
    assert resp_news.route == "macro_news"
    assert resp_news.evidence is not None
    assert resp_news.evidence.domain == "uk.investing.com"
    assert resp_news.gate_report is not None and resp_news.gate_report.passed

    # 2. `uk.investing.com` is STILL strictly rejected by Gate G2 on `official_fact`!
    spoof_ev = ask_retrieve.Evidence(
        url="https://uk.investing.com/news/forex-news/spoof",
        domain="uk.investing.com",
        title="Commercial News Article",
        seen_date="2026-11-29",
        passage="Commercial news quote.",
        content_sha256="a" * 64,
        receipt_id="spoof-1",
        credits=0.0,
        latency_ms={},
        published_at="2026-11-29T09:00:00+00:00",
    )
    resp_official_spoof = sess._finalize(
        turn_index=99,
        raw_question="What did the ECB decide?",
        resolved_question="What did the ECB decide?",
        route="official_fact",
        text="From uk.investing.com (published 2026-11-29, sha aaaaaaaa):",
        quote="Commercial news quote.",
        allowed_sources=["2026-11-29", "aaaaaaaa"],
        institution="ECB",
        evidence=spoof_ev,
    )
    assert resp_official_spoof.route == "unclear"
    assert resp_official_spoof.gate_report is not None
    assert resp_official_spoof.gate_report.failed_gate == "G2"

    # 3. Official subdomain `data.ecb.europa.eu` passes Gate G2 on `official_fact`
    ecb_sub_ev = ask_retrieve.Evidence(
        url="https://data.ecb.europa.eu/publications/monetary-policy-2026",
        domain="data.ecb.europa.eu",
        title="ECB Data Portal Monetary Policy Release",
        seen_date="2026-11-29",
        passage="The Governing Council decided to keep the three key ECB interest rates unchanged.",
        content_sha256="b" * 64,
        receipt_id="ecb-sub-1",
        credits=0.0,
        latency_ms={},
        published_at="2026-11-29T13:15:00+00:00",
    )
    resp_ecb_sub = sess._finalize(
        turn_index=100,
        raw_question="What did the ECB decide?",
        resolved_question="What did the ECB decide?",
        route="official_fact",
        text="From data.ecb.europa.eu (published 2026-11-29, sha bbbbbbbb):",
        quote=ecb_sub_ev.passage,
        allowed_sources=["2026-11-29", "bbbbbbbb"],
        institution="ECB",
        evidence=ecb_sub_ev,
    )
    assert resp_ecb_sub.route == "official_fact"
    assert resp_ecb_sub.gate_report is not None and resp_ecb_sub.gate_report.passed

    # 4. Lookalike `evilinvesting.com` is rejected by Gate G2 even on `macro_news`
    evil_ev = ask_retrieve.Evidence(
        url="https://evilinvesting.com/news",
        domain="evilinvesting.com",
        title="Lookalike Domain",
        seen_date="2026-11-29",
        passage="Lookalike passage.",
        content_sha256="c" * 64,
        receipt_id="evil-1",
        credits=0.0,
        latency_ms={},
        published_at="2026-11-29T09:00:00+00:00",
    )
    resp_evil = sess._finalize(
        turn_index=101,
        raw_question="Latest FX news?",
        resolved_question="Latest FX news?",
        route="macro_news",
        text="From allow-listed financial news on evilinvesting.com (published 2026-11-29, sha cccccccc):",
        quote="Lookalike passage.",
        allowed_sources=["2026-11-29", "cccccccc"],
        evidence=evil_ev,
    )
    assert resp_evil.route == "unclear"
    assert resp_evil.gate_report is not None
    assert resp_evil.gate_report.failed_gate == "G2"
