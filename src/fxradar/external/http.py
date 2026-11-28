"""Polite HTTP client with bounded retries, exponential backoff, and ETag/Last-Modified caching.

Designed for external macro/reference/central-bank feeds:
* Always sends an identifying `User-Agent` and explicit request timeout.
* Sends conditional `If-None-Match` / `If-Modified-Since` headers when a cached entry exists and
  serves the cached payload transparently on HTTP 304 Not Modified.
* Retries transient transport failures and HTTP 408/429/5xx responses with exponential backoff
  (honouring numeric `Retry-After` headers when present).
* Accepts an injectable `transport` callable so offline unit tests verify retry, cache, and timeout
  semantics deterministically with zero socket usage.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from fxradar.external.atomic import atomic_write_bytes, atomic_write_json

log = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "fx-regime-radar/2.42.0 (educational research; polite conditional caching)"
RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class HttpCacheEntry:
    """Metadata stored alongside a cached HTTP response body."""

    url: str
    etag: str | None
    last_modified: str | None
    cached_at_utc: str
    sha256: str
    headers: dict[str, str]


@dataclass(frozen=True)
class HttpResponse:
    """Normalized HTTP response returned by `PoliteHttpClient`."""

    url: str
    status_code: int
    content: bytes
    headers: dict[str, str]
    from_cache: bool = False
    etag: str | None = None
    last_modified: str | None = None
    elapsed_ms: float = 0.0

    def text(self, encoding: str = "utf-8") -> str:
        return self.content.decode(encoding, errors="replace")

    def json(self) -> Any:
        return json.loads(self.text())


def _ci_get(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for k, v in headers.items():
        if k.lower() == target:
            return str(v)
    return None


class PoliteHttpClient:
    """HTTP GET client with exponential backoff, rate spacing, and conditional disk caching."""

    def __init__(
        self,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        backoff_cap: float = 30.0,
        min_interval_s: float = 0.0,
        cache_dir: Path | str | None = None,
        transport: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be > 0")
        if max_retries < 1:
            raise ValueError("max_retries must be >= 1")
        self.user_agent = user_agent
        self.timeout = float(timeout)
        self.max_retries = int(max_retries)
        self.backoff_base = float(backoff_base)
        self.backoff_cap = float(backoff_cap)
        self.min_interval_s = float(min_interval_s)
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._transport = transport
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._last_request_ts: float | None = None

    def _cache_paths(self, key: str) -> tuple[Path, Path]:
        assert self.cache_dir is not None
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        return self.cache_dir / f"{digest}.meta.json", self.cache_dir / f"{digest}.body"

    def _load_cache(self, cache_key: str) -> tuple[HttpCacheEntry, bytes] | None:
        if self.cache_dir is None:
            return None
        meta_path, body_path = self._cache_paths(cache_key)
        if not meta_path.exists() or not body_path.exists():
            return None
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            body = body_path.read_bytes()
            entry = HttpCacheEntry(
                url=str(raw["url"]),
                etag=raw.get("etag"),
                last_modified=raw.get("last_modified"),
                cached_at_utc=str(raw.get("cached_at_utc", "")),
                sha256=str(raw.get("sha256", "")),
                headers=dict(raw.get("headers") or {}),
            )
            return entry, body
        except Exception as exc:  # corrupt cache entry: ignore and re-fetch
            log.warning("ignoring unreadable HTTP cache entry %s: %s", meta_path.name, exc)
            return None

    def _save_cache(
        self,
        cache_key: str,
        url: str,
        content: bytes,
        headers: dict[str, str],
        etag: str | None,
        last_modified: str | None,
    ) -> None:
        if self.cache_dir is None:
            return
        meta_path, body_path = self._cache_paths(cache_key)
        atomic_write_bytes(body_path, content)
        meta = {
            "url": url,
            "etag": etag,
            "last_modified": last_modified,
            "cached_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sha256": hashlib.sha256(content).hexdigest(),
            "headers": headers,
        }
        atomic_write_json(meta_path, meta, indent=1, sort_keys=True)

    def _respect_rate_limit(self) -> None:
        if self.min_interval_s <= 0 or self._last_request_ts is None:
            return
        elapsed = self._clock() - self._last_request_ts
        if elapsed < self.min_interval_s:
            self._sleep(self.min_interval_s - elapsed)

    def _backoff_seconds(self, attempt: int, headers: Mapping[str, str] | None = None) -> float:
        if headers is not None:
            retry_after = _ci_get(headers, "Retry-After")
            if retry_after is not None:
                try:
                    parsed = float(retry_after.strip())
                    if parsed >= 0:
                        return min(self.backoff_cap, parsed)
                except ValueError:
                    pass
        return min(self.backoff_cap, self.backoff_base * (2**attempt))

    def _perform_request(
        self, url: str, headers: dict[str, str], params: Mapping[str, Any] | None, timeout: float
    ) -> tuple[int, bytes, dict[str, str]]:
        if self._transport is not None:
            resp = self._transport(url, headers=headers, params=params, timeout=timeout)
        else:  # pragma: no cover - live network path
            resp = requests.get(url, headers=headers, params=params, timeout=timeout)
        status = int(resp.status_code)
        raw_headers = {str(k): str(v) for k, v in dict(getattr(resp, "headers", {}) or {}).items()}
        content = getattr(resp, "content", b"")
        if isinstance(content, str):
            content = content.encode("utf-8")
        return status, bytes(content), raw_headers

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        use_cache: bool = True,
        fallback_to_cache_on_error: bool = False,
    ) -> HttpResponse:
        """Fetch `url` with conditional caching, bounded retries, and exponential backoff."""
        eff_timeout = float(timeout) if timeout is not None else self.timeout
        cache_key = f"{url}?{json.dumps(dict(params), sort_keys=True)}" if params else url
        cached = self._load_cache(cache_key) if use_cache else None

        req_headers: dict[str, str] = {"User-Agent": self.user_agent}
        if headers:
            req_headers.update({str(k): str(v) for k, v in headers.items()})
        if cached is not None:
            entry, _ = cached
            if entry.etag and "If-None-Match" not in req_headers:
                req_headers["If-None-Match"] = entry.etag
            if entry.last_modified and "If-Modified-Since" not in req_headers:
                req_headers["If-Modified-Since"] = entry.last_modified

        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            self._respect_rate_limit()
            t0 = self._clock()
            self._last_request_ts = t0
            try:
                status, content, resp_headers = self._perform_request(
                    url, req_headers, params, eff_timeout
                )
                elapsed_ms = round((self._clock() - t0) * 1000.0, 2)
            except (requests.RequestException, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt < self.max_retries - 1:
                    wait = self._backoff_seconds(attempt)
                    log.warning(
                        "HTTP GET %s failed (attempt %d/%d): %s — retry in %.2fs",
                        url,
                        attempt + 1,
                        self.max_retries,
                        type(exc).__name__,
                        wait,
                    )
                    self._sleep(wait)
                    continue
                break

            if status == 304 and cached is not None:
                entry, cached_body = cached
                etag = _ci_get(resp_headers, "ETag") or entry.etag
                last_mod = _ci_get(resp_headers, "Last-Modified") or entry.last_modified
                self._save_cache(cache_key, url, cached_body, entry.headers, etag, last_mod)
                return HttpResponse(
                    url=url,
                    status_code=200,
                    content=cached_body,
                    headers=entry.headers,
                    from_cache=True,
                    etag=etag,
                    last_modified=last_mod,
                    elapsed_ms=elapsed_ms,
                )

            if 200 <= status < 300:
                etag = _ci_get(resp_headers, "ETag")
                last_mod = _ci_get(resp_headers, "Last-Modified")
                if use_cache:
                    self._save_cache(cache_key, url, content, resp_headers, etag, last_mod)
                return HttpResponse(
                    url=url,
                    status_code=status,
                    content=content,
                    headers=resp_headers,
                    from_cache=False,
                    etag=etag,
                    last_modified=last_mod,
                    elapsed_ms=elapsed_ms,
                )

            if status in RETRYABLE_STATUS_CODES:
                last_exc = requests.HTTPError(f"HTTP {status} for {url}")
                if attempt < self.max_retries - 1:
                    wait = self._backoff_seconds(attempt, resp_headers)
                    log.warning(
                        "HTTP GET %s returned %d (attempt %d/%d) — retry in %.2fs",
                        url,
                        status,
                        attempt + 1,
                        self.max_retries,
                        wait,
                    )
                    self._sleep(wait)
                    continue
                break

            # Non-retryable 4xx / unexpected status: fail immediately unless fallback requested.
            last_exc = requests.HTTPError(f"HTTP {status} for {url}")
            break

        if fallback_to_cache_on_error and cached is not None:
            entry, cached_body = cached
            log.warning("HTTP GET %s degraded to cached copy (%s)", url, last_exc)
            return HttpResponse(
                url=url,
                status_code=200,
                content=cached_body,
                headers=entry.headers,
                from_cache=True,
                etag=entry.etag,
                last_modified=entry.last_modified,
                elapsed_ms=0.0,
            )

        assert last_exc is not None
        raise last_exc
