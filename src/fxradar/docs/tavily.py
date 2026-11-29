"""Allow-listed, polite, offline-testable Tavily Search & Extract client (`fxradar.docs.tavily`).

Constitutional & engineering guarantees:
1. Never performs open-web searches: every `TavilySearchRequest` requires a non-empty `include_domains`
   allowlist, and `include_answer` is locked to `False` (synthesized search answers are never used).
2. Defense-in-depth URL verification: every URL returned by `/search` or `/extract` is re-validated
   for `https://` scheme and exact/subdomain membership in the active allowlist; off-domain or
   unencrypted URLs are dropped and counted in `dropped_urls`.
3. Bounded retries (`408`, `429`, `5xx`, transport timeouts) with exponential backoff and injectable
   `sleep_fn` + `transport` callable for 100% deterministic, zero-socket unit tests.
4. Atomic SHA-256-keyed disk cache (`fxradar.external.atomic.atomic_write_json`) with configurable TTL
   and cumulative `total_credits` accounting.
"""

from __future__ import annotations

import email.utils
import hashlib
import json
import logging
import os
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

from fxradar.docs.schema import (
    DocumentRecord,
    extract_domain,
    parse_aware_datetime,
    sha256_text,
)
from fxradar.docs.sources import DisallowedSourceError
from fxradar.external.atomic import atomic_write_json

log = logging.getLogger(__name__)

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TAVILY_EXTRACT_URL = "https://api.tavily.com/extract"
USER_AGENT = "fx-regime-radar/2.42.0 (allow-listed research retrieval)"

RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})

# 14 official central-bank, multilateral, and statistical agency domains (G10 + multilateral)
DEFAULT_OFFICIAL_DOMAINS: tuple[str, ...] = (
    "federalreserve.gov",
    "ecb.europa.eu",
    "snb.ch",
    "bankofengland.co.uk",
    "bis.org",
    "imf.org",
    "ec.europa.eu",
    "europa.eu",
    "bls.gov",
    "bea.gov",
    "apps.bea.gov",
    "boj.or.jp",
    "bankofcanada.ca",
    "rba.gov.au",
    "rbnz.govt.nz",
    "riksbank.se",
)

# Two-tier separate financial & macro news allowlist (never mixed into `official_fact` allowlists)
DEFAULT_NEWS_DOMAINS: tuple[str, ...] = (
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
)

_INSTITUTION_DOMAINS: dict[str, tuple[str, ...]] = {
    "FOMC": ("federalreserve.gov",),
    "FED": ("federalreserve.gov",),
    "ECB": ("ecb.europa.eu",),
    "SNB": ("snb.ch",),
    "BOE": ("bankofengland.co.uk",),
    "BIS": ("bis.org",),
    "IMF": ("imf.org",),
    "EUROSTAT": ("ec.europa.eu", "europa.eu"),
    "BLS": ("bls.gov",),
    "BEA": ("bea.gov", "apps.bea.gov"),
    "BOJ": ("boj.or.jp",),
    "BOC": ("bankofcanada.ca",),
    "RBA": ("rba.gov.au",),
    "RBNZ": ("rbnz.govt.nz",),
    "RIKSBANK": ("riksbank.se",),
}

_DOMAIN_TO_INSTITUTION: dict[str, str] = {
    "federalreserve.gov": "FOMC",
    "ecb.europa.eu": "ECB",
    "snb.ch": "SNB",
    "bankofengland.co.uk": "BOE",
    "bis.org": "BIS",
    "imf.org": "IMF",
    "ec.europa.eu": "EUROSTAT",
    "europa.eu": "EUROSTAT",
    "bls.gov": "BLS",
    "bea.gov": "BEA",
    "apps.bea.gov": "BEA",
    "boj.or.jp": "BOJ",
    "bankofcanada.ca": "BOC",
    "rba.gov.au": "RBA",
    "rbnz.govt.nz": "RBNZ",
    "riksbank.se": "RIKSBANK",
}

_DOMAIN_TO_NEWS_CODE: dict[str, str] = {
    "reuters.com": "REUTERS",
    "ft.com": "FT",
    "bloomberg.com": "BLOOMBERG",
    "wsj.com": "WSJ",
    "cnbc.com": "CNBC",
    "marketwatch.com": "MARKETWATCH",
    "swissinfo.ch": "SWISSINFO",
    "fxstreet.com": "FXSTREET",
    "forexlive.com": "FOREXLIVE",
    "investing.com": "INVESTING",
    "apnews.com": "AP",
    "bbc.com": "BBC",
    "economist.com": "ECONOMIST",
}

_TRACKING_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "ref",
    }
)

VALID_TIME_RANGES: frozenset[str] = frozenset({"day", "week", "month", "year", "d", "w", "m", "y"})

# Transport signature: (url, json_payload, headers, timeout_s) -> (status_code, response_json_dict)
TavilyTransport = Callable[
    [str, dict[str, Any], dict[str, str], float],
    tuple[int, dict[str, Any]],
]


class TavilyError(RuntimeError):
    """Raised on unrecoverable Tavily HTTP, transport, or response-contract errors."""


class TavilyAuthError(TavilyError):
    """Raised when `TAVILY_API_KEY` is missing or rejected (HTTP 401/403)."""


def _domain_matches(host: str, allowed: str) -> bool:
    clean_allowed = allowed.lower().removeprefix("www.")
    return host == clean_allowed or host.endswith("." + clean_allowed)


def match_allowed_domain(url: str, allowed_domains: Iterable[str]) -> str | None:
    """Return the normalized hostname if `url` is `https://` and matches `allowed_domains`, else `None`."""
    raw = (url or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return None
    host = extract_domain(raw)
    for allowed in allowed_domains:
        if _domain_matches(host, allowed):
            return host
    return None


def canonicalize_url(url: str) -> str:
    """Normalize an HTTPS URL by stripping fragments and tracking query parameters."""
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    netloc = (parsed.netloc or "").lower()
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_QUERY_KEYS and not k.lower().startswith("utm_")
    ]
    kept_params.sort()
    query = urlencode(kept_params)
    return urlunparse((scheme, netloc, path, "", query, ""))


def canonical_url_key(url: str) -> str:
    """Deduplication key folding `https://www.ecb.europa.eu/a/` and `https://ecb.europa.eu/a`."""
    canon = canonicalize_url(url)
    parsed = urlparse(canon)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path or "/"
    return f"{host}{path}?{parsed.query}" if parsed.query else f"{host}{path}"


def infer_publisher_code(domain: str) -> tuple[str, str]:
    """Return `(publisher_code, source_tier)` from a normalized domain."""
    host = domain.lower().removeprefix("www.")
    for dom, code in _DOMAIN_TO_INSTITUTION.items():
        if _domain_matches(host, dom):
            return code, "official_institution"
    for dom, code in _DOMAIN_TO_NEWS_CODE.items():
        if _domain_matches(host, dom):
            return code, "financial_news"
    return host.split(".")[0].upper() or "UNKNOWN", "official_institution"


def normalize_published_at(raw_pub: str | None, *, fallback_utc: str | None = None) -> str:
    """Normalize Tavily `published_date` / ISO / RFC-2822 / `YYYY-MM-DD` into aware ISO-8601."""
    fallback = fallback_utc or datetime.now(UTC).replace(microsecond=0).isoformat()
    if not raw_pub or not str(raw_pub).strip():
        return fallback
    txt = str(raw_pub).strip()
    # Date-only `"YYYY-MM-DD"` -> 12:00 UTC (before 17:00 America/New_York close on the same date)
    if len(txt) == 10 and txt[4] == "-" and txt[7] == "-":
        try:
            d_obj = date.fromisoformat(txt)
            return datetime(d_obj.year, d_obj.month, d_obj.day, 12, 0, tzinfo=UTC).isoformat()
        except ValueError:
            pass
    try:
        return parse_aware_datetime(txt).replace(microsecond=0).isoformat()
    except ValueError:
        pass
    # Naive ISO datetime `"YYYY-MM-DDTHH:MM:SS"` or `"YYYY-MM-DD HH:MM:SS"`
    try:
        dt_naive = datetime.fromisoformat(txt)
        if dt_naive.tzinfo is None:
            dt_naive = dt_naive.replace(tzinfo=UTC)
        return dt_naive.replace(microsecond=0).isoformat()
    except ValueError:
        pass
    # RFC-2822 (`"Wed, 26 Nov 2025 14:15:00 GMT"`)
    try:
        dt_rfc = email.utils.parsedate_to_datetime(txt)
        if dt_rfc.tzinfo is None:
            dt_rfc = dt_rfc.replace(tzinfo=UTC)
        return dt_rfc.replace(microsecond=0).isoformat()
    except (TypeError, ValueError):
        pass
    return fallback


@dataclass(frozen=True)
class TavilySearchRequest:
    """Immutable, allowlist-bound Tavily `/search` request specification."""

    query: str
    topic: str = "general"
    search_depth: str = "basic"
    max_results: int = 5
    include_domains: tuple[str, ...] = DEFAULT_OFFICIAL_DOMAINS
    exclude_domains: tuple[str, ...] = ()
    time_range: str | None = None
    days: int | None = None
    include_raw_content: bool = False
    include_answer: bool = False
    include_usage: bool = True

    def __post_init__(self) -> None:
        if not self.query or not self.query.strip():
            raise ValueError("TavilySearchRequest.query must be non-empty")
        if self.topic not in {"general", "news"}:
            raise ValueError(f"invalid topic {self.topic!r}; expected 'general' or 'news'")
        if self.search_depth not in {"basic", "advanced"}:
            raise ValueError(
                f"invalid search_depth {self.search_depth!r}; expected 'basic' or 'advanced'"
            )
        if self.max_results < 1 or self.max_results > 20:
            raise ValueError(f"max_results must be in [1, 20], got {self.max_results}")
        if not self.include_domains:
            raise ValueError("include_domains must be non-empty (open-web search is forbidden)")
        if self.include_answer:
            raise ValueError(
                "include_answer=True is forbidden; FX Regime Radar never uses synthesized answers"
            )
        if self.time_range is not None and self.time_range not in VALID_TIME_RANGES:
            raise ValueError(f"invalid time_range {self.time_range!r}")
        if self.days is not None and self.days < 1:
            raise ValueError(f"days must be >= 1, got {self.days}")

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "query": self.query.strip(),
            "topic": self.topic,
            "search_depth": self.search_depth,
            "max_results": int(self.max_results),
            "include_domains": list(self.include_domains),
            "include_raw_content": bool(self.include_raw_content),
            "include_answer": False,
            "include_usage": bool(self.include_usage),
        }
        if self.exclude_domains:
            payload["exclude_domains"] = list(self.exclude_domains)
        if self.time_range is not None:
            payload["time_range"] = self.time_range
        if self.days is not None and self.topic == "news":
            payload["days"] = int(self.days)
        return payload

    def cache_key(self) -> str:
        raw = json.dumps({"endpoint": "search", "payload": self.to_payload()}, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class TavilyResultItem:
    """Verified, content-hashed search result from an allow-listed domain."""

    title: str
    url: str
    domain: str
    content: str
    raw_content: str = ""
    score: float = 0.0
    published_at: str = ""
    fetched_at: str = ""
    source_tier: str = "official_institution"
    institution: str = ""
    content_sha256: str = ""

    @property
    def best_text(self) -> str:
        return (self.raw_content or "").strip() or (self.content or "").strip()

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "domain": self.domain,
            "content": self.content,
            "raw_content": self.raw_content,
            "score": self.score,
            "published_at": self.published_at,
            "fetched_at": self.fetched_at,
            "source_tier": self.source_tier,
            "institution": self.institution,
            "content_sha256": self.content_sha256,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TavilyResultItem:
        return cls(
            title=str(data.get("title") or ""),
            url=str(data["url"]),
            domain=str(data["domain"]),
            content=str(data.get("content") or ""),
            raw_content=str(data.get("raw_content") or ""),
            score=float(data.get("score") or 0.0),
            published_at=str(data.get("published_at") or ""),
            fetched_at=str(data.get("fetched_at") or ""),
            source_tier=str(data.get("source_tier") or "official_institution"),
            institution=str(data.get("institution") or ""),
            content_sha256=str(data.get("content_sha256") or ""),
        )

    def to_document_record(
        self,
        *,
        doc_type: str | None = None,
        artifact_path: str = "data/docs",
    ) -> DocumentRecord:
        """Convert this verified item into an immutable `DocumentRecord`."""
        text = self.best_text
        if not text:
            raise ValueError(f"cannot build DocumentRecord with empty text for {self.url!r}")
        pub_code, inferred_tier = infer_publisher_code(self.domain)
        inst = (self.institution or pub_code).upper()
        tier = self.source_tier or inferred_tier
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        fetched = self.fetched_at or now_iso
        pub_iso = normalize_published_at(self.published_at, fallback_utc=fetched)
        pub_day = parse_aware_datetime(pub_iso).date().isoformat()
        sha = sha256_text(text)
        resolved_dtype = doc_type or (
            "financial_news" if tier == "financial_news" else "press_release"
        )
        doc_id = f"{inst}_{pub_day}_{sha[:8]}"
        return DocumentRecord(
            doc_id=doc_id,
            institution=inst,
            doc_type=resolved_dtype,
            raw_doc_type=resolved_dtype,
            title=self.title.strip() or f"{inst} {resolved_dtype.replace('_', ' ')} ({pub_day})",
            url=self.url,
            domain=self.domain,
            published_at=pub_iso,
            fetched_at=fetched,
            text=text,
            sha256=sha,
            source_tier=tier,
            artifact_path=artifact_path,
        )


@dataclass(frozen=True)
class TavilySearchResponse:
    """Structured response from `TavilyClient.search*`."""

    query: str
    results: tuple[TavilyResultItem, ...]
    request_id: str = ""
    credits: float = 0.0
    latency_ms: float = 0.0
    cache_hit: bool = False
    dropped_urls: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "results": [r.to_dict() for r in self.results],
            "request_id": self.request_id,
            "credits": self.credits,
            "latency_ms": self.latency_ms,
            "cache_hit": self.cache_hit,
            "dropped_urls": self.dropped_urls,
        }


@dataclass(frozen=True)
class TavilyExtractResponse:
    """Structured response from `TavilyClient.extract`."""

    results: dict[str, str]
    failed_urls: tuple[str, ...] = ()
    request_id: str = ""
    credits: float = 0.0
    latency_ms: float = 0.0
    cache_hit: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "results": dict(self.results),
            "failed_urls": list(self.failed_urls),
            "request_id": self.request_id,
            "credits": self.credits,
            "latency_ms": self.latency_ms,
            "cache_hit": self.cache_hit,
        }


def _default_requests_transport(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_s: float,
) -> tuple[int, dict[str, Any]]:  # pragma: no cover - live network path
    resp = requests.post(url, json=payload, headers=headers, timeout=timeout_s)
    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        body = {"raw_error": resp.text[:300]}
    return int(resp.status_code), body if isinstance(body, dict) else {}


class TavilyClient:
    """Polite, allow-listed Tavily Search & Extract client with retries and atomic disk cache."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        cache_dir: Path | str | None = None,
        cache_ttl_s: float = 86400.0,
        timeout_s: float = 8.0,
        max_retries: int = 3,
        backoff_base_s: float = 0.5,
        backoff_cap_s: float = 8.0,
        official_domains: Sequence[str] = DEFAULT_OFFICIAL_DOMAINS,
        news_domains: Sequence[str] = DEFAULT_NEWS_DOMAINS,
        transport: TavilyTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        if max_retries < 1:
            raise ValueError("max_retries must be >= 1")
        self._explicit_api_key = api_key
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.cache_ttl_s = float(cache_ttl_s)
        self.timeout_s = float(timeout_s)
        self.max_retries = int(max_retries)
        self.backoff_base_s = float(backoff_base_s)
        self.backoff_cap_s = float(backoff_cap_s)
        self.official_domains = tuple(official_domains)
        self.news_domains = tuple(news_domains)
        self._transport = transport
        self._sleep = sleep_fn
        self._now_fn = now_fn or (lambda: datetime.now(UTC))
        self.total_credits: float = 0.0

    def _resolve_api_key(self) -> str | None:
        if self._explicit_api_key is not None:
            cleaned = self._explicit_api_key.strip()
            return cleaned or None
        env_val = (os.environ.get("TAVILY_API_KEY") or "").strip()
        if env_val:
            return env_val
        from fxradar.ask import config as ask_config  # noqa: PLC0415

        ask_val = ask_config.tavily_key()
        return ask_val.strip() if ask_val and ask_val.strip() else None

    @property
    def is_configured(self) -> bool:
        """True iff a non-empty `TAVILY_API_KEY` (or explicit `api_key`) is available."""
        return self._resolve_api_key() is not None

    def _cache_file(self, key: str) -> Path:
        assert self.cache_dir is not None
        return self.cache_dir / f"tavily_{key[:28]}.json"

    def _read_cache(self, key: str) -> dict[str, Any] | None:
        if self.cache_dir is None or self.cache_ttl_s <= 0:
            return None
        path = self._cache_file(key)
        if not path.exists():
            return None
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            cached_epoch = float(stored.get("cached_at_epoch", 0.0))
            now_epoch = self._now_fn().timestamp()
            if (now_epoch - cached_epoch) > self.cache_ttl_s:
                return None
            data = stored.get("data")
            return data if isinstance(data, dict) else None
        except Exception as exc:
            log.debug("ignoring unreadable Tavily cache %s: %s", path, exc)
            return None

    def _write_cache(self, key: str, data: dict[str, Any]) -> None:
        if self.cache_dir is None or self.cache_ttl_s <= 0:
            return
        now = self._now_fn()
        envelope = {
            "cached_at_epoch": now.timestamp(),
            "cached_at_utc": now.astimezone(UTC).replace(microsecond=0).isoformat(),
            "data": data,
        }
        atomic_write_json(self._cache_file(key), envelope, indent=1, sort_keys=True)

    def _post_with_retries(self, url: str, payload: dict[str, Any]) -> tuple[dict[str, Any], float]:
        key = self._resolve_api_key()
        if not key:
            raise TavilyAuthError("TAVILY_API_KEY is not configured")

        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        transport = self._transport or _default_requests_transport
        last_err: Exception | None = None

        for attempt in range(self.max_retries):
            t0 = time.perf_counter()
            try:
                status, body = transport(url, payload, headers, self.timeout_s)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            except (requests.RequestException, TimeoutError, OSError) as exc:
                last_err = TavilyError(f"Tavily transport error on {url}: {exc}")
                if attempt < self.max_retries - 1:
                    wait = min(self.backoff_cap_s, self.backoff_base_s * (2**attempt))
                    self._sleep(wait)
                    continue
                raise last_err from exc

            if 200 <= status < 300:
                return body, elapsed_ms

            if status in {401, 403}:
                raise TavilyAuthError(f"Tavily authentication rejected with HTTP {status}")

            if status in RETRYABLE_STATUS_CODES:
                last_err = TavilyError(f"Tavily returned retryable HTTP {status}")
                if attempt < self.max_retries - 1:
                    wait = min(self.backoff_cap_s, self.backoff_base_s * (2**attempt))
                    self._sleep(wait)
                    continue
                raise last_err

            raise TavilyError(f"Tavily request failed with HTTP {status}")

        assert last_err is not None
        raise last_err

    def search(
        self,
        request: TavilySearchRequest,
        *,
        use_cache: bool = True,
    ) -> TavilySearchResponse:
        """Execute an allow-listed Tavily `/search` request and verify every returned URL."""
        ckey = request.cache_key()
        if use_cache:
            cached = self._read_cache(ckey)
            if cached is not None:
                items = tuple(TavilyResultItem.from_dict(r) for r in cached.get("results", []))
                return TavilySearchResponse(
                    query=request.query,
                    results=items,
                    request_id=str(cached.get("request_id") or ""),
                    credits=0.0,
                    latency_ms=0.0,
                    cache_hit=True,
                    dropped_urls=int(cached.get("dropped_urls") or 0),
                )

        body, elapsed_ms = self._post_with_retries(TAVILY_SEARCH_URL, request.to_payload())
        usage = body.get("usage") or {}
        credits = float(usage.get("credits", 0.0) or 0.0)
        self.total_credits += credits
        now_iso = self._now_fn().astimezone(UTC).replace(microsecond=0).isoformat()

        verified: list[TavilyResultItem] = []
        seen_urls: set[str] = set()
        dropped = 0
        for raw_item in body.get("results") or []:
            if not isinstance(raw_item, dict):
                continue
            raw_url = str(raw_item.get("url") or "").strip()
            matched_dom = match_allowed_domain(raw_url, request.include_domains)
            if matched_dom is None:
                dropped += 1
                continue
            if request.exclude_domains and match_allowed_domain(raw_url, request.exclude_domains):
                dropped += 1
                continue
            canon_url = canonicalize_url(raw_url)
            dedup_k = canonical_url_key(canon_url)
            if dedup_k in seen_urls:
                continue

            content = str(raw_item.get("content") or "").strip()
            raw_content = str(raw_item.get("raw_content") or "").strip()
            best = raw_content or content
            if not best:
                dropped += 1
                continue

            seen_urls.add(dedup_k)
            pub_raw = raw_item.get("published_date") or raw_item.get("published_at")
            pub_iso = normalize_published_at(
                str(pub_raw) if pub_raw else None, fallback_utc=now_iso
            )
            pub_code, inferred_tier = infer_publisher_code(matched_dom)
            tier = (
                "financial_news"
                if request.topic == "news" and inferred_tier == "financial_news"
                else inferred_tier
            )

            verified.append(
                TavilyResultItem(
                    title=str(raw_item.get("title") or "").strip(),
                    url=canon_url,
                    domain=matched_dom,
                    content=content,
                    raw_content=raw_content,
                    score=float(raw_item.get("score") or 0.0),
                    published_at=pub_iso,
                    fetched_at=now_iso,
                    source_tier=tier,
                    institution=pub_code,
                    content_sha256=sha256_text(best),
                )
            )

        resp = TavilySearchResponse(
            query=request.query,
            results=tuple(verified),
            request_id=str(body.get("request_id") or ""),
            credits=credits,
            latency_ms=elapsed_ms,
            cache_hit=False,
            dropped_urls=dropped,
        )
        if use_cache:
            self._write_cache(ckey, resp.to_dict())
        return resp

    def search_official(
        self,
        query: str,
        *,
        institutions: Sequence[str] | str | None = None,
        domains: Sequence[str] | None = None,
        max_results: int = 5,
        time_range: str | None = None,
        search_depth: str = "basic",
        include_raw_content: bool = False,
        use_cache: bool = True,
    ) -> TavilySearchResponse:
        """Search strictly over official central-bank, multilateral, and statistical agency domains."""
        if domains is not None:
            inc_domains = tuple(domains)
        elif institutions is not None:
            inst_list = [institutions] if isinstance(institutions, str) else list(institutions)
            gathered: list[str] = []
            for raw_inst in inst_list:
                code = raw_inst.strip().upper()
                for dom in _INSTITUTION_DOMAINS.get(code, ()):
                    if dom in self.official_domains and dom not in gathered:
                        gathered.append(dom)
            inc_domains = tuple(gathered) if gathered else self.official_domains
        else:
            inc_domains = self.official_domains

        req = TavilySearchRequest(
            query=query,
            topic="general",
            search_depth=search_depth,
            max_results=max_results,
            include_domains=inc_domains,
            time_range=time_range,
            include_raw_content=include_raw_content,
        )
        return self.search(req, use_cache=use_cache)

    def search_news(
        self,
        query: str,
        *,
        domains: Sequence[str] | None = None,
        days: int = 7,
        max_results: int = 5,
        search_depth: str = "basic",
        include_raw_content: bool = False,
        use_cache: bool = True,
    ) -> TavilySearchResponse:
        """Search strictly over the allow-listed financial & macro news tier."""
        inc_domains = tuple(domains) if domains is not None else self.news_domains
        req = TavilySearchRequest(
            query=query,
            topic="news",
            search_depth=search_depth,
            max_results=max_results,
            include_domains=inc_domains,
            days=days,
            include_raw_content=include_raw_content,
        )
        return self.search(req, use_cache=use_cache)

    def extract(
        self,
        urls: Sequence[str],
        *,
        allowed_domains: Sequence[str] | None = None,
        extract_depth: str = "basic",
        use_cache: bool = True,
    ) -> TavilyExtractResponse:
        """Extract clean page content for allow-listed HTTPS URLs via Tavily `/extract`."""
        if not urls:
            return TavilyExtractResponse(results={})
        if extract_depth not in {"basic", "advanced"}:
            raise ValueError(f"invalid extract_depth {extract_depth!r}")

        active_allowlist = (
            tuple(allowed_domains)
            if allowed_domains is not None
            else (*self.official_domains, *self.news_domains)
        )
        clean_urls: list[str] = []
        for u in urls:
            if match_allowed_domain(u, active_allowlist) is None:
                raise DisallowedSourceError(
                    f"refusing Tavily extract on unapproved or non-HTTPS URL {u!r}"
                )
            cu = canonicalize_url(u)
            if cu not in clean_urls:
                clean_urls.append(cu)

        payload = {"urls": clean_urls, "extract_depth": extract_depth}
        ckey = hashlib.sha256(
            json.dumps({"endpoint": "extract", "payload": payload}, sort_keys=True).encode()
        ).hexdigest()

        if use_cache:
            cached = self._read_cache(ckey)
            if cached is not None:
                return TavilyExtractResponse(
                    results=dict(cached.get("results") or {}),
                    failed_urls=tuple(cached.get("failed_urls") or ()),
                    request_id=str(cached.get("request_id") or ""),
                    credits=0.0,
                    latency_ms=0.0,
                    cache_hit=True,
                )

        body, elapsed_ms = self._post_with_retries(TAVILY_EXTRACT_URL, payload)
        usage = body.get("usage") or {}
        credits = float(usage.get("credits", 0.0) or 0.0)
        self.total_credits += credits

        extracted_map: dict[str, str] = {}
        failed_list: list[str] = []
        for item in body.get("results") or []:
            if not isinstance(item, dict):
                continue
            item_url = str(item.get("url") or "").strip()
            if match_allowed_domain(item_url, active_allowlist) is None:
                failed_list.append(item_url)
                continue
            raw_txt = str(item.get("raw_content") or item.get("content") or "").strip()
            if raw_txt:
                extracted_map[canonicalize_url(item_url)] = raw_txt
                extracted_map[item_url] = raw_txt
        for f_item in body.get("failed_results") or []:
            if isinstance(f_item, dict) and f_item.get("url"):
                failed_list.append(str(f_item["url"]))
            elif isinstance(f_item, str):
                failed_list.append(f_item)

        resp = TavilyExtractResponse(
            results=extracted_map,
            failed_urls=tuple(dict.fromkeys(failed_list)),
            request_id=str(body.get("request_id") or ""),
            credits=credits,
            latency_ms=elapsed_ms,
            cache_hit=False,
        )
        if use_cache:
            self._write_cache(ckey, resp.to_dict())
        return resp
