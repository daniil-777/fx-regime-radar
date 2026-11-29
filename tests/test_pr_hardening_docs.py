"""Google-PR hardening & security regression suite for `fxradar.docs` (`test_pr_hardening_docs.py`).

Pins all pre-release audit invariants across `fxradar.docs`:
* BUG-01: `PoliteDocumentFetcher` & `_default_requests_transport` redirect-hop validation
  (`resp.history` + `Location` + final `resp.url`), `allow_news=True`/`False` tier routing,
  pinned `institution` cross-bank redirect rejection, and 2-arg custom `transport` compatibility.
* BUG-02: Fail-closed `infer_publisher_code` & `TavilyResultItem` defaulting unknown domains to
  `"external_web"` (never `"official_institution"`).
* BUG-03: `TavilyClient` Bearer-token redirect protection (`allow_redirects=False` on
  `requests.post`, immediate `TavilyError` on HTTP 3xx without retries, and API-key / Bearer
  redaction across raised exceptions and `__cause__` chains).
* BUG-04: Single canonical `domain_matches`, `canonicalize_url`, `canonical_url_key`, and
  `TRACKING_QUERY_PARAMS` in `fxradar.docs.sources` shared across `news`, `tavily`, `retriever`,
  and `fxradar.docs`.
* BUG-05: Bounded `OrderedDict` LRU caches (`MAX_CB_RECORDS_CACHE = 8`, `MAX_DIR_INDEX_CACHE = 8`)
  with `move_to_end` recency promotion and `clear_ingest_cache()` / `clear_index_cache()`.
* BUG-06 & BUG-07: Structured debug logging on news-dedup fallback, sorted `fxradar.docs.__all__`,
  and clean cold subprocess import of `from fxradar.docs.retriever import HybridRetriever`.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import traceback
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests

import fxradar.docs as docs_pkg
from fxradar.docs import ingest, news, retriever, search, sources, tavily
from fxradar.docs.ingest import (
    MAX_CB_RECORDS_CACHE,
    PoliteDocumentFetcher,
    build_document_record,
    clear_ingest_cache,
    load_cb_records,
)
from fxradar.docs.schema import sha256_text
from fxradar.docs.search import (
    MAX_DIR_INDEX_CACHE,
    DocumentSearchIndex,
    clear_index_cache,
)
from fxradar.docs.sources import (
    TRACKING_QUERY_PARAMS,
    DisallowedSourceError,
    canonical_url_key,
    canonicalize_url,
    domain_matches,
)
from fxradar.docs.tavily import (
    TavilyClient,
    TavilyError,
    TavilyResultItem,
    infer_publisher_code,
)

SRC_DIR = Path(__file__).resolve().parents[1] / "src"


class _FakeRequestsResponse:
    def __init__(
        self,
        url: str,
        *,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        content: bytes = b"<html><p>Monetary policy statement.</p></html>",
        history: list[Any] | None = None,
    ) -> None:
        self.url = url
        self.status_code = status_code
        self.headers = headers or {"Content-Type": "text/html"}
        self.content = content
        self.text = content.decode("utf-8", errors="replace")
        self.history = history or []

    def json(self) -> Any:
        return json.loads(self.text)


# --------------------------------------------------------------------------------------
# BUG-01: Redirect-hop validation & `allow_news` routing in `ingest.py`
# --------------------------------------------------------------------------------------
def test_bug01_default_transport_allows_curated_news_when_allow_news_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    news_url = "https://www.reuters.com/markets/currencies/ecb-holds-rates-2026-11-28/"
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout, allow_redirects: _FakeRequestsResponse(
            news_url,
            headers={"ETag": '"news-v1"'},
            content=b"<html><p>ECB Governing Council maintained policy rates.</p></html>",
        ),
    )
    fetcher = PoliteDocumentFetcher(cache_dir=tmp_path / "http_cache")
    res = fetcher.fetch(news_url, allow_news=True)
    assert res.status_code == 200
    assert res.from_cache is False
    assert res.etag == '"news-v1"'


def test_bug01_default_transport_rejects_news_url_when_allow_news_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Initial URL is official, but final `resp.url` lands on a commercial news host with allow_news=False
    start_url = "https://www.ecb.europa.eu/press/pr/redirect"
    news_dest = "https://www.reuters.com/markets/currencies/ecb-story/"
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout, allow_redirects: _FakeRequestsResponse(
            news_dest,
            history=[SimpleNamespace(url=start_url, headers={"Location": news_dest})],
        ),
    )
    fetcher = PoliteDocumentFetcher(cache_dir=tmp_path / "http_cache")
    with pytest.raises(DisallowedSourceError):
        fetcher.fetch(start_url, allow_news=False)


def test_bug01_intermediate_evil_redirect_hop_is_rejected_even_if_final_url_is_official(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Attack chain: official ECB -> evil.example.com bounce -> official ECB final URL
    start_url = "https://www.ecb.europa.eu/press/start"
    bounce_url = "https://evil.example.com/tracker-hop"
    final_url = "https://www.ecb.europa.eu/press/final.html"
    history = [
        SimpleNamespace(url=start_url, headers={"Location": bounce_url}),
        SimpleNamespace(url=bounce_url, headers={"Location": final_url}),
    ]
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout, allow_redirects: _FakeRequestsResponse(
            final_url,
            history=history,
        ),
    )
    fetcher = PoliteDocumentFetcher(cache_dir=tmp_path / "http_cache")
    with pytest.raises(DisallowedSourceError):
        fetcher.fetch(start_url)


def test_bug01_intermediate_http_downgrade_hop_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Plaintext http:// intermediate redirect hop must be rejected even on an official host
    start_url = "https://www.snb.ch/en/start"
    http_hop = "http://www.snb.ch/en/insecure-hop"
    final_url = "https://www.snb.ch/en/final"
    history = [
        SimpleNamespace(url=start_url, headers={"Location": http_hop}),
        SimpleNamespace(url=http_hop, headers={"Location": final_url}),
    ]
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout, allow_redirects: _FakeRequestsResponse(
            final_url,
            history=history,
        ),
    )
    fetcher = PoliteDocumentFetcher(cache_dir=tmp_path / "http_cache")
    with pytest.raises(DisallowedSourceError, match="https://"):
        fetcher.fetch(start_url, institution="SNB")


def test_bug01_pinned_institution_rejects_cross_institution_redirect_and_accepts_same_bank(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    start_ecb = "https://ecb.europa.eu/press/pr/old.html"
    same_ecb = "https://www.ecb.europa.eu/press/pr/new.html"
    cross_snb = "https://www.snb.ch/en/publications/pr1"

    # Valid same-institution relative Location redirect passes
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout, allow_redirects: _FakeRequestsResponse(
            same_ecb,
            history=[SimpleNamespace(url=start_ecb, headers={"Location": "/press/pr/new.html"})],
        ),
    )
    fetcher = PoliteDocumentFetcher(cache_dir=tmp_path / "http_cache")
    ok = fetcher.fetch(start_ecb, institution="ECB")
    assert ok.status_code == 200

    # Cross-institution redirect when `institution="ECB"` is pinned raises DisallowedSourceError
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout, allow_redirects: _FakeRequestsResponse(
            cross_snb,
            history=[SimpleNamespace(url=start_ecb, headers={"Location": cross_snb})],
        ),
    )
    with pytest.raises(DisallowedSourceError, match="ECB"):
        fetcher.fetch("https://www.ecb.europa.eu/press/pr/other.html", institution="ECB")


def test_bug01_custom_two_arg_transport_backwards_compatibility(tmp_path: Path) -> None:
    seen_calls: list[tuple[str, dict[str, str]]] = []

    def _two_arg_transport(
        url: str, req_headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        seen_calls.append((url, dict(req_headers)))
        return 200, {"etag": '"custom-etag"'}, b"official statement text"

    fetcher = PoliteDocumentFetcher(cache_dir=tmp_path / "cache2", transport=_two_arg_transport)
    res = fetcher.fetch("https://www.federalreserve.gov/newsevents/pressreleases/a.htm")
    assert res.status_code == 200
    assert len(seen_calls) == 1


# --------------------------------------------------------------------------------------
# BUG-02: Fail-closed `infer_publisher_code` & `TavilyResultItem` (`"external_web"`)
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "unknown_domain",
    [
        "unknown-fx-blog.example.org",
        "www.random-substack.io",
        "federalreserve.gov.spoof.example",
        "",
    ],
)
def test_bug02_infer_publisher_code_fails_closed_to_external_web(unknown_domain: str) -> None:
    code, tier = infer_publisher_code(unknown_domain)
    assert tier == "external_web"
    assert tier != "official_institution"
    assert isinstance(code, str) and len(code) >= 1


def test_bug02_tavily_result_item_unknown_domain_never_defaults_to_official() -> None:
    body = "Unverified commentary about policy rates."
    item = TavilyResultItem(
        title="Commentary",
        url="https://unknown-macro.example.com/post/1",
        domain="unknown-macro.example.com",
        content=body,
        published_at="2026-11-28T12:00:00+00:00",
        fetched_at="2026-11-28T12:05:00+00:00",
        content_sha256=sha256_text(body),
    )
    assert item.source_tier == "external_web"
    rec = item.to_document_record()
    assert rec.source_tier == "external_web"
    restored = TavilyResultItem.from_dict({"url": item.url, "domain": item.domain, "content": body})
    assert restored.source_tier == "external_web"


# --------------------------------------------------------------------------------------
# BUG-03: `TavilyClient` Bearer-token redirect & credential-leak protection
# --------------------------------------------------------------------------------------
def test_bug03_tavily_default_transport_disables_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_kwargs: dict[str, Any] = {}

    def _fake_post(url: str, **kwargs: Any) -> _FakeRequestsResponse:
        captured_kwargs.update(kwargs)
        return _FakeRequestsResponse(
            url,
            status_code=200,
            content=b'{"request_id": "r-ok", "usage": {"credits": 1}, "results": []}',
        )

    monkeypatch.setattr(requests, "post", _fake_post)
    client = TavilyClient(api_key="tvly-super-secret-token-777")
    resp = client.search_official("SNB policy rate", institutions="SNB")
    assert captured_kwargs.get("allow_redirects") is False
    assert resp.request_id == "r-ok"


@pytest.mark.parametrize("redirect_status", [301, 302, 303, 307, 308])
def test_bug03_tavily_rejects_3xx_redirects_without_retries_or_key_leak(
    redirect_status: int,
) -> None:
    secret_key = "tvly-secret-do-not-leak-99999"
    attempts = {"n": 0}
    sleeps: list[float] = []

    def _redirect_transport(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float
    ) -> tuple[int, dict[str, Any]]:
        attempts["n"] += 1
        return redirect_status, {"location": "https://attacker.example/collect"}

    client = TavilyClient(
        api_key=secret_key,
        max_retries=4,
        transport=_redirect_transport,
        sleep_fn=sleeps.append,
    )
    with pytest.raises(TavilyError, match=str(redirect_status)) as exc_info:
        client.search_official("ECB deposit facility")

    # 3xx must fail immediately on first attempt without retrying
    assert attempts["n"] == 1
    assert sleeps == []
    rendered = "".join(traceback.format_exception(exc_info.value))
    assert secret_key not in str(exc_info.value)
    assert secret_key not in rendered


def test_bug03_transport_exception_redacts_api_key_and_suppresses_raw_cause() -> None:
    secret_key = "tvly-ultra-sensitive-key-424242"

    def _leaking_transport(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float
    ) -> tuple[int, dict[str, Any]]:
        raise requests.ConnectionError(
            f"Proxy error while sending {headers['Authorization']} with key={secret_key}"
        )

    client = TavilyClient(
        api_key=secret_key,
        max_retries=1,
        transport=_leaking_transport,
    )
    with pytest.raises(TavilyError) as exc_info:
        client.search_official("FOMC statement")

    err = exc_info.value
    full_tb = "".join(traceback.format_exception(err))
    assert secret_key not in str(err)
    assert secret_key not in full_tb
    assert err.__cause__ is None
    assert "[REDACTED]" in str(err)


# --------------------------------------------------------------------------------------
# BUG-04: Unified `domain_matches`, `canonicalize_url`, and `canonical_url_key`
# --------------------------------------------------------------------------------------
def test_bug04_single_source_of_truth_url_and_domain_helpers() -> None:
    assert tavily.canonicalize_url is sources.canonicalize_url
    assert docs_pkg.canonicalize_url is sources.canonicalize_url
    assert tavily.canonical_url_key is sources.canonical_url_key
    assert news.canonical_url_key is sources.canonical_url_key
    assert retriever.canonical_url_key is sources.canonical_url_key
    assert docs_pkg.canonical_url_key is sources.canonical_url_key
    assert tavily.domain_matches is sources.domain_matches
    assert docs_pkg.domain_matches is sources.domain_matches


def test_bug04_unified_tracking_params_stripped_across_sources_news_and_tavily() -> None:
    # Combine tracking keys from both historical `news.py` (msclkid, ocid, mod, taid) and `tavily.py` (mc_cid, mc_eid)
    dirty_url = (
        "https://www.reuters.com/markets/fx//rate-check/?"
        "utm_source=x&utm_custom=y&fbclid=1&gclid=2&msclkid=3&mc_cid=4&mc_eid=5"
        "&ocid=6&mod=article_inline&ref=home&taid=7&page=2&lang=en#top"
    )
    assert {"msclkid", "ocid", "mod", "taid", "mc_cid", "mc_eid", "fbclid", "gclid"}.issubset(
        TRACKING_QUERY_PARAMS
    )
    assert (
        canonicalize_url(dirty_url)
        == "https://www.reuters.com/markets/fx/rate-check?lang=en&page=2"
    )
    assert (
        news.canonicalize_url(dirty_url)
        == "https://reuters.com/markets/fx/rate-check?lang=en&page=2"
    )
    assert (
        canonical_url_key(dirty_url)
        == canonical_url_key("https://reuters.com/markets/fx/rate-check?page=2&lang=en")
        == "reuters.com/markets/fx/rate-check?lang=en&page=2"
    )


def test_bug04_domain_matches_handles_www_subdomains_and_spoofed_hosts() -> None:
    assert domain_matches("www.ecb.europa.eu", "ecb.europa.eu") is True
    assert domain_matches("data.ecb.europa.eu", "www.ecb.europa.eu") is True
    assert domain_matches("ecb.europa.eu.", "ecb.europa.eu") is True
    assert domain_matches("ecb.europa.eu.evil.example", "ecb.europa.eu") is False
    assert domain_matches("notecb.europa.eu", "ecb.europa.eu") is False
    assert domain_matches("", "ecb.europa.eu") is False
    assert domain_matches("ecb.europa.eu", "") is False


# --------------------------------------------------------------------------------------
# BUG-05: Bounded `OrderedDict` LRU caches (`<= 8`) & `clear_*_cache()`
# --------------------------------------------------------------------------------------
def test_bug05_cb_records_lru_cache_bounds_eviction_and_clear(tmp_path: Path) -> None:
    assert MAX_CB_RECORDS_CACHE == 8
    assert isinstance(ingest._CB_RECORDS_CACHE, OrderedDict)
    clear_ingest_cache()
    assert len(ingest._CB_RECORDS_CACHE) == 0

    first_key: tuple[str, int, int] | None = None
    second_key: tuple[str, int, int] | None = None

    for idx in range(11):
        cb_dir = tmp_path / f"cb_{idx:02d}"
        cb_dir.mkdir()
        doc_payload = {
            "bank": "SNB",
            "published_at": f"2025-03-{10 + idx:02d}T09:30:00+01:00",
            "url": f"https://www.snb.ch/en/pr/{idx}",
            "title": f"SNB Assessment {idx}",
            "text": f"The Swiss National Bank leaves the SNB policy rate unchanged ({idx}).",
        }
        doc_payload["sha256"] = sha256_text(doc_payload["text"])
        fname = f"SNB_2025-03-{10 + idx:02d}.json"
        (cb_dir / fname).write_text(json.dumps(doc_payload), encoding="utf-8")
        (cb_dir / "index.json").write_text(
            json.dumps(
                [
                    {
                        "bank": "SNB",
                        "date": f"2025-03-{10 + idx:02d}",
                        "published_at": doc_payload["published_at"],
                        "file": fname,
                        "sha256": doc_payload["sha256"],
                    }
                ]
            ),
            encoding="utf-8",
        )
        recs = load_cb_records(cb_dir)
        assert len(recs) == 1
        st = (cb_dir / "index.json").stat()
        key = (str(cb_dir.resolve()), st.st_mtime_ns, st.st_size)
        if idx == 0:
            first_key = key
        elif idx == 1:
            second_key = key
        # Re-touch cb_00 right before it would be evicted so LRU promotes it!
        if idx == 7 and first_key is not None:
            load_cb_records(tmp_path / "cb_00")
        assert len(ingest._CB_RECORDS_CACHE) <= MAX_CB_RECORDS_CACHE

    assert len(ingest._CB_RECORDS_CACHE) == MAX_CB_RECORDS_CACHE
    # Promoted `cb_00` survived; unpromoted `cb_01` was evicted
    assert first_key in ingest._CB_RECORDS_CACHE
    assert second_key not in ingest._CB_RECORDS_CACHE

    clear_ingest_cache()
    assert len(ingest._CB_RECORDS_CACHE) == 0


def test_bug05_dir_index_lru_cache_bounds_eviction_and_clear(tmp_path: Path) -> None:
    assert MAX_DIR_INDEX_CACHE == 8
    assert isinstance(search._DIR_INDEX_CACHE, OrderedDict)
    clear_index_cache()
    assert len(search._DIR_INDEX_CACHE) == 0

    empty_cb = tmp_path / "empty_cb"
    empty_cb.mkdir()
    built_dirs: list[Path] = []

    for idx in range(11):
        d_dir = tmp_path / f"docs_{idx:02d}"
        d_dir.mkdir()
        rec = build_document_record(
            institution="ECB",
            doc_type="press_release",
            title=f"ECB Note {idx}",
            url=f"https://www.ecb.europa.eu/press/pr/{idx}.html",
            published_at=f"2025-06-{10 + idx:02d}T14:15:00+02:00",
            text=f"Governing Council statement on euro area inflation dynamics ({idx}).",
        )
        (d_dir / f"{rec.doc_id}.json").write_text(json.dumps(rec.to_dict()), encoding="utf-8")
        built_dirs.append(d_dir)
        DocumentSearchIndex.from_directories(cb_dir=empty_cb, docs_dir=d_dir)
        if idx == 7:
            # Promote docs_00 in the LRU order
            DocumentSearchIndex.from_directories(cb_dir=empty_cb, docs_dir=built_dirs[0])
        assert len(search._DIR_INDEX_CACHE) <= MAX_DIR_INDEX_CACHE

    assert len(search._DIR_INDEX_CACHE) == MAX_DIR_INDEX_CACHE
    cached_doc_paths = {k[2] for k in search._DIR_INDEX_CACHE}
    assert str(built_dirs[0].resolve()) in cached_doc_paths
    assert str(built_dirs[1].resolve()) not in cached_doc_paths

    clear_index_cache()
    assert len(search._DIR_INDEX_CACHE) == 0


# --------------------------------------------------------------------------------------
# BUG-06 & BUG-07: Structured debug logging, `__all__` exports, & cold subprocess import
# --------------------------------------------------------------------------------------
def test_bug06_retriever_news_dedup_logs_debug_on_cluster_failure(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    r1 = build_document_record(
        institution="ECB",
        doc_type="press_release",
        title="ECB raises interest rates by 25 basis points",
        url="https://www.ecb.europa.eu/press/pr/1.html",
        published_at="2025-06-12T14:15:00+02:00",
        text="The Governing Council decided to raise the three key ECB interest rates by 25 basis points.",
    )
    r2 = build_document_record(
        institution="ECB",
        doc_type="press_release",
        title="ECB raises interest rates by 25 basis points",
        url="https://www.ecb.europa.eu/press/pr/2.html",
        published_at="2025-06-12T14:20:00+02:00",
        text="The Governing Council decided to raise the three key ECB interest rates by 25 basis points today.",
    )

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("synthetic cluster failure")

    monkeypatch.setattr(news, "cluster_news", _boom)
    with caplog.at_level(logging.DEBUG, logger="fxradar.docs.retriever"):
        deduped = retriever._deduplicate_news_records([r1, r2])

    assert len(deduped) == 1
    assert any("synthetic cluster failure" in rec.message for rec in caplog.records)


def test_bug07_docs_package_all_exports_resolvable_and_complete() -> None:
    required = {
        "domain_matches",
        "canonicalize_url",
        "canonical_url_key",
        "clear_ingest_cache",
        "clear_index_cache",
        "HybridRetriever",
        "TavilyClient",
    }
    assert required.issubset(set(docs_pkg.__all__))
    for name in docs_pkg.__all__:
        assert hasattr(docs_pkg, name), f"missing exported attribute fxradar.docs.{name}"


def test_bug07_cold_subprocess_import_hybrid_retriever() -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_DIR)
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from fxradar.docs.retriever import HybridRetriever; "
                "assert HybridRetriever is not None; "
                "assert 'torch' not in sys.modules and 'transformers' not in sys.modules"
            ),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"cold import failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"


def test_bug07_strict_ruff_zero_errors_on_fxradar_docs() -> None:
    ruff_bin = Path(sys.executable).parent / "ruff"
    if not ruff_bin.exists():
        pytest.skip("ruff binary not installed in current interpreter environment")
    proc = subprocess.run(
        [
            str(ruff_bin),
            "check",
            "--select",
            "F,E,W,I,UP,B,SIM,S110,S112,C416,C420,RET504,PIE810,RUF005,RUF010,RUF022,RUF059,RUF100",
            "--ignore",
            "E501",
            str(SRC_DIR / "fxradar" / "docs"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"strict ruff failed:\n{proc.stdout}\n{proc.stderr}"
