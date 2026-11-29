"""Unit tests for `fxradar.docs.tavily` (`TavilyClient`, request/response schemas, allowlists,
retries, exponential backoff, atomic disk cache TTL, and `DocumentRecord` conversion)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import requests

from fxradar.ask import config as ask_config
from fxradar.docs.schema import DocumentRecord, sha256_text
from fxradar.docs.sources import DisallowedSourceError
from fxradar.docs.tavily import (
    DEFAULT_NEWS_DOMAINS,
    DEFAULT_OFFICIAL_DOMAINS,
    TAVILY_EXTRACT_URL,
    TAVILY_SEARCH_URL,
    TavilyAuthError,
    TavilyClient,
    TavilyError,
    TavilyResultItem,
    TavilySearchRequest,
    canonical_url_key,
    canonicalize_url,
    infer_publisher_code,
    match_allowed_domain,
    normalize_published_at,
)


def test_request_validation_forbids_open_web_and_synthesized_answers() -> None:
    req = TavilySearchRequest(query="ECB deposit facility rate")
    payload = req.to_payload()
    assert payload["include_answer"] is False
    assert payload["include_domains"] == list(DEFAULT_OFFICIAL_DOMAINS)
    assert len(req.cache_key()) == 64

    with pytest.raises(ValueError, match="non-empty"):
        TavilySearchRequest(query="   ")

    with pytest.raises(ValueError, match="include_domains"):
        TavilySearchRequest(query="ECB", include_domains=())

    with pytest.raises(ValueError, match="include_answer=True is forbidden"):
        TavilySearchRequest(query="ECB", include_answer=True)

    with pytest.raises(ValueError, match="topic"):
        TavilySearchRequest(query="ECB", topic="social")

    with pytest.raises(ValueError, match="search_depth"):
        TavilySearchRequest(query="ECB", search_depth="ultra")

    with pytest.raises(ValueError, match="max_results"):
        TavilySearchRequest(query="ECB", max_results=0)

    with pytest.raises(ValueError, match="time_range"):
        TavilySearchRequest(query="ECB", time_range="decade")


def test_domain_matching_rejects_http_and_spoofed_subdomains() -> None:
    assert (
        match_allowed_domain(
            "https://www.ecb.europa.eu/press/pr/html/index.en.html", DEFAULT_OFFICIAL_DOMAINS
        )
        == "ecb.europa.eu"
    )
    assert (
        match_allowed_domain("https://apps.bea.gov/rss/rss.xml", DEFAULT_OFFICIAL_DOMAINS)
        == "apps.bea.gov"
    )
    # Unencrypted HTTP is strictly rejected
    assert (
        match_allowed_domain(
            "http://www.federalreserve.gov/newsevents.htm", DEFAULT_OFFICIAL_DOMAINS
        )
        is None
    )
    # Spoofed suffix domain (`federalreserve.gov.attacker.example`) is strictly rejected
    assert (
        match_allowed_domain(
            "https://federalreserve.gov.attacker.example/statement", DEFAULT_OFFICIAL_DOMAINS
        )
        is None
    )
    # Commercial news domain is NOT in DEFAULT_OFFICIAL_DOMAINS
    assert (
        match_allowed_domain(
            "https://www.reuters.com/markets/currencies/", DEFAULT_OFFICIAL_DOMAINS
        )
        is None
    )
    assert (
        match_allowed_domain("https://www.reuters.com/markets/currencies/", DEFAULT_NEWS_DOMAINS)
        == "reuters.com"
    )


def test_url_canonicalization_strips_tracking_and_fragments() -> None:
    u1 = "https://www.ecb.europa.eu/press/pr/date/2026/html/pr1.en.html/?utm_source=x&b=2&a=1#sec"
    u2 = "https://ecb.europa.eu/press/pr/date/2026/html/pr1.en.html?a=1&b=2&fbclid=abc"
    assert (
        canonicalize_url(u1)
        == "https://www.ecb.europa.eu/press/pr/date/2026/html/pr1.en.html?a=1&b=2"
    )
    assert canonical_url_key(u1) == canonical_url_key(u2)


def test_published_at_normalization_formats() -> None:
    assert normalize_published_at("2026-11-26T14:15:00Z") == "2026-11-26T14:15:00+00:00"
    assert normalize_published_at("2026-11-26") == "2026-11-26T12:00:00+00:00"
    assert normalize_published_at("Thu, 26 Nov 2026 09:30:00 GMT") == "2026-11-26T09:30:00+00:00"
    assert normalize_published_at("2026-11-26 08:30:00") == "2026-11-26T08:30:00+00:00"
    fb = "2026-11-29T00:00:00+00:00"
    assert normalize_published_at("not-a-date", fallback_utc=fb) == fb


def test_publisher_inference_covers_g10_and_news_tiers() -> None:
    assert infer_publisher_code("boj.or.jp") == ("BOJ", "official_institution")
    assert infer_publisher_code("rba.gov.au") == ("RBA", "official_institution")
    assert infer_publisher_code("riksbank.se") == ("RIKSBANK", "official_institution")
    assert infer_publisher_code("ft.com") == ("FT", "financial_news")
    assert infer_publisher_code("reuters.com") == ("REUTERS", "financial_news")


def test_api_key_resolution_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(ask_config, "tavily_key", lambda: None)

    c_none = TavilyClient()
    assert c_none.is_configured is False
    with pytest.raises(TavilyAuthError):
        c_none.search_official("SNB policy rate")

    monkeypatch.setattr(ask_config, "tavily_key", lambda: "ask-cfg-key")
    c_ask = TavilyClient()
    assert c_ask.is_configured is True

    monkeypatch.setenv("TAVILY_API_KEY", "env-key-123")
    seen_auth: list[str] = []

    def _transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        seen_auth.append(headers["Authorization"])
        return 200, {"request_id": "r1", "usage": {"credits": 1}, "results": []}

    c_env = TavilyClient(transport=_transport)
    c_env.search_official("SNB")
    assert seen_auth[-1] == "Bearer env-key-123"

    c_explicit = TavilyClient(api_key="explicit-key-999", transport=_transport)
    c_explicit.search_official("SNB")
    assert seen_auth[-1] == "Bearer explicit-key-999"


def test_search_filters_disallowed_http_and_duplicate_urls() -> None:
    def _transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        assert url == TAVILY_SEARCH_URL
        assert payload["include_answer"] is False
        return 200, {
            "request_id": "req-filter-01",
            "usage": {"credits": 1.5},
            "results": [
                {
                    "title": "SNB Monetary Policy Assessment",
                    "url": "https://www.snb.ch/en/publications/pr1?utm_source=feed",
                    "content": "The Swiss National Bank leaves its policy rate at 0.50%.",
                    "score": 0.94,
                    "published_date": "2026-09-24T09:30:00+02:00",
                },
                # Duplicate canonical URL -> deduplicated cleanly
                {
                    "title": "SNB Assessment Mirror",
                    "url": "https://snb.ch/en/publications/pr1/",
                    "content": "The Swiss National Bank leaves its policy rate at 0.50%.",
                    "score": 0.90,
                },
                # Disallowed commercial blog -> dropped
                {
                    "title": "Random FX Blog",
                    "url": "https://untrusted-fx-tips.example.com/snb",
                    "content": "Buy CHF immediately!",
                    "score": 0.99,
                },
                # Unencrypted http:// on official host -> dropped
                {
                    "title": "Insecure Link",
                    "url": "http://www.snb.ch/en/publications/pr2",
                    "content": "Plaintext HTTP should never pass.",
                    "score": 0.88,
                },
                # Empty content -> dropped
                {
                    "title": "Empty",
                    "url": "https://www.snb.ch/en/empty",
                    "content": "   ",
                },
            ],
        }

    client = TavilyClient(api_key="tvly-test", transport=_transport)
    resp = client.search_official("SNB policy rate", institutions="SNB")
    assert len(resp.results) == 1
    assert resp.dropped_urls == 3
    assert resp.credits == pytest.approx(1.5)
    assert client.total_credits == pytest.approx(1.5)

    item = resp.results[0]
    assert item.domain == "snb.ch"
    assert item.institution == "SNB"
    assert item.source_tier == "official_institution"
    assert "utm_source" not in item.url
    assert item.content_sha256 == sha256_text(item.best_text)


def test_result_item_converts_to_valid_document_record() -> None:
    body = "The Bank of Japan decided by an 8-1 majority vote to maintain the uncollateralized overnight call rate at around 0.5 percent."
    item = TavilyResultItem(
        title="Statement on Monetary Policy",
        url="https://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261031a.htm",
        domain="boj.or.jp",
        content=body,
        published_at="2026-10-31T12:00:00+09:00",
        fetched_at="2026-10-31T04:00:00+00:00",
        source_tier="official_institution",
        institution="BOJ",
        content_sha256=sha256_text(body),
    )
    rec = item.to_document_record(doc_type="monetary_policy_statement")
    assert isinstance(rec, DocumentRecord)
    assert rec.institution == "BOJ"
    assert rec.sha256 == sha256_text(body)
    assert rec.doc_id.startswith("BOJ_2026-10-31_")


def test_search_news_sets_news_topic_days_and_tier() -> None:
    captured: list[dict[str, Any]] = []

    def _transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        captured.append(payload)
        return 200, {
            "request_id": "news-01",
            "usage": {"credits": 1.0},
            "results": [
                {
                    "title": "ECB policymakers weigh euro area inflation persistence",
                    "url": "https://www.reuters.com/markets/europe/ecb-inflation-2026-11-28/",
                    "content": "European Central Bank Governing Council members discussed services inflation.",
                    "published_date": "2026-11-28T10:00:00Z",
                    "score": 0.85,
                }
            ],
        }

    client = TavilyClient(api_key="tvly-test", transport=_transport)
    resp = client.search_news("ECB inflation", days=5, max_results=4)
    assert captured[0]["topic"] == "news"
    assert captured[0]["days"] == 5
    assert captured[0]["include_domains"] == list(DEFAULT_NEWS_DOMAINS)
    assert len(resp.results) == 1
    assert resp.results[0].source_tier == "financial_news"
    assert resp.results[0].institution == "REUTERS"


def test_retries_exponential_backoff_on_429_503_and_timeout() -> None:
    attempts = {"n": 0}
    sleeps: list[float] = []

    def _flaky_transport(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
    ):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return 429, {"error": "rate limit"}
        if attempts["n"] == 2:
            raise requests.Timeout("read timed out")
        return 200, {
            "request_id": "ok-3",
            "usage": {"credits": 1.0},
            "results": [
                {
                    "title": "BIS Bulletin",
                    "url": "https://www.bis.org/publ/bisbull99.htm",
                    "content": "Cross-border dollar funding conditions remained orderly.",
                    "published_date": "2026-11-20",
                }
            ],
        }

    client = TavilyClient(
        api_key="tvly-test",
        max_retries=3,
        backoff_base_s=0.25,
        transport=_flaky_transport,
        sleep_fn=sleeps.append,
    )
    resp = client.search_official("dollar funding", institutions="BIS")
    assert attempts["n"] == 3
    assert sleeps == [pytest.approx(0.25), pytest.approx(0.50)]
    assert len(resp.results) == 1


def test_auth_401_fails_immediately_without_retries() -> None:
    calls = {"n": 0}
    sleeps: list[float] = []

    def _unauth(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        calls["n"] += 1
        return 401, {"error": "invalid api key"}

    client = TavilyClient(
        api_key="bad-key", max_retries=4, transport=_unauth, sleep_fn=sleeps.append
    )
    with pytest.raises(TavilyAuthError):
        client.search_official("FOMC")
    assert calls["n"] == 1
    assert sleeps == []


def test_exhausted_503_retries_raise_tavily_error() -> None:
    sleeps: list[float] = []
    client = TavilyClient(
        api_key="tvly-test",
        max_retries=2,
        backoff_base_s=0.1,
        transport=lambda u, p, h, t: (503, {}),
        sleep_fn=sleeps.append,
    )
    with pytest.raises(TavilyError, match="503"):
        client.search_official("FOMC")
    assert len(sleeps) == 1


def test_atomic_disk_cache_hit_and_ttl_expiry(tmp_path: Path) -> None:
    clock = {"now": datetime(2026, 11, 29, 10, 0, tzinfo=UTC)}
    calls = {"n": 0}

    def _transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        calls["n"] += 1
        return 200, {
            "request_id": f"req-{calls['n']}",
            "usage": {"credits": 2.0},
            "results": [
                {
                    "title": "FOMC Statement",
                    "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261107a.htm",
                    "content": "The Committee decided to maintain the target range for the federal funds rate.",
                    "published_date": "2026-11-07T14:00:00-05:00",
                }
            ],
        }

    client = TavilyClient(
        api_key="tvly-test",
        cache_dir=tmp_path / "tavily_cache",
        cache_ttl_s=3600.0,
        transport=_transport,
        now_fn=lambda: clock["now"],
    )

    r1 = client.search_official("federal funds rate", institutions="FOMC")
    assert r1.cache_hit is False and calls["n"] == 1 and client.total_credits == pytest.approx(2.0)

    # Within TTL -> served from atomic disk cache with 0 transport calls & 0 extra credits
    clock["now"] += timedelta(minutes=30)
    r2 = client.search_official("federal funds rate", institutions="FOMC")
    assert r2.cache_hit is True and calls["n"] == 1 and client.total_credits == pytest.approx(2.0)
    assert r2.results[0].content_sha256 == r1.results[0].content_sha256

    # Past TTL -> re-fetches from transport
    clock["now"] += timedelta(hours=2)
    r3 = client.search_official("federal funds rate", institutions="FOMC")
    assert r3.cache_hit is False and calls["n"] == 2 and client.total_credits == pytest.approx(4.0)


def test_extract_enforces_allowlist_and_caches_results(tmp_path: Path) -> None:
    calls = {"n": 0}

    def _transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        assert url == TAVILY_EXTRACT_URL
        calls["n"] += 1
        return 200, {
            "request_id": "ext-1",
            "usage": {"credits": 1.0},
            "results": [
                {
                    "url": "https://www.bankofengland.co.uk/monetary-policy-summary/2026/november",
                    "raw_content": "The Bank of England Monetary Policy Committee voted to maintain Bank Rate.",
                }
            ],
            "failed_results": [{"url": "https://www.ecb.europa.eu/missing"}],
        }

    client = TavilyClient(
        api_key="tvly-test",
        cache_dir=tmp_path / "ext_cache",
        transport=_transport,
    )

    # Disallowed URL raises BEFORE any network/transport call!
    with pytest.raises(DisallowedSourceError):
        client.extract(["https://evil.example.com/phish"])
    assert calls["n"] == 0

    target_url = "https://www.bankofengland.co.uk/monetary-policy-summary/2026/november"
    ext1 = client.extract([target_url], allowed_domains=DEFAULT_OFFICIAL_DOMAINS)
    assert calls["n"] == 1 and ext1.cache_hit is False
    assert "Monetary Policy Committee" in ext1.results[target_url]
    assert "https://www.ecb.europa.eu/missing" in ext1.failed_urls

    ext2 = client.extract([target_url], allowed_domains=DEFAULT_OFFICIAL_DOMAINS)
    assert calls["n"] == 1 and ext2.cache_hit is True


@pytest.mark.parametrize(
    ("url", "domains", "expected"),
    [
        (
            "https://www.federalreserve.gov/newsevents/pressreleases.htm",
            DEFAULT_OFFICIAL_DOMAINS,
            "federalreserve.gov",
        ),
        ("https://www.boj.or.jp/en/mopo/index.htm", DEFAULT_OFFICIAL_DOMAINS, "boj.or.jp"),
        (
            "https://www.bankofcanada.ca/press/press-releases/",
            DEFAULT_OFFICIAL_DOMAINS,
            "bankofcanada.ca",
        ),
        ("https://www.rba.gov.au/media-releases/", DEFAULT_OFFICIAL_DOMAINS, "rba.gov.au"),
        ("https://www.rbnz.govt.nz/hub/news", DEFAULT_OFFICIAL_DOMAINS, "rbnz.govt.nz"),
        (
            "https://www.riksbank.se/en-gb/press-and-published/",
            DEFAULT_OFFICIAL_DOMAINS,
            "riksbank.se",
        ),
        ("https://www.bloomberg.com/markets/currencies", DEFAULT_NEWS_DOMAINS, "bloomberg.com"),
        ("https://www.wsj.com/economy/central-banking", DEFAULT_NEWS_DOMAINS, "wsj.com"),
        ("https://www.economist.com/finance-and-economics", DEFAULT_NEWS_DOMAINS, "economist.com"),
        ("ftp://www.snb.ch/pub/file.txt", DEFAULT_OFFICIAL_DOMAINS, None),
    ],
)
def test_parametrized_g10_and_news_allowlist_matching(
    url: str, domains: tuple[str, ...], expected: str | None
) -> None:
    assert match_allowed_domain(url, domains) == expected


def test_exclude_domains_and_empty_extract_short_circuit() -> None:
    def _transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        return 200, {
            "request_id": "exc-1",
            "usage": {"credits": 0.5},
            "results": [
                {
                    "title": "IMF Blog",
                    "url": "https://www.imf.org/en/Blogs/test",
                    "content": "IMF staff note.",
                },
                {
                    "title": "ECB Decision",
                    "url": "https://www.ecb.europa.eu/press/pr/test.html",
                    "content": "ECB Governing Council decision.",
                },
            ],
        }

    client = TavilyClient(api_key="tvly-test", transport=_transport)
    req = TavilySearchRequest(
        query="policy",
        include_domains=("imf.org", "ecb.europa.eu"),
        exclude_domains=("imf.org",),
    )
    resp = client.search(req)
    assert len(resp.results) == 1 and resp.results[0].domain == "ecb.europa.eu"
    assert resp.dropped_urls == 1

    # Empty URL list returns immediately with 0 transport calls
    empty_ext = client.extract([])
    assert empty_ext.results == {} and empty_ext.credits == 0.0
