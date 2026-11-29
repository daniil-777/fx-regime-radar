"""Polite conditional ingestion, feed/HTML/PDF extraction, and corpus loading (`fxradar.docs.ingest`).

Capabilities:
* Crash-safe atomic persistence re-exported from `fxradar.external.atomic` (single source of truth).
* Polite HTTP fetching with `ETag` / `If-None-Match` and `Last-Modified` / `If-Modified-Since`
  conditional caching (`304 Not Modified` short-circuiting) and strict allowlist enforcement.
* RSS 2.0, RDF/RSS 1.0 (BIS/ECB), and Atom XML feed parsing + batch `ingest_feeds` runner.
* HTML boilerplate stripping + `extract_html_metadata` (OpenGraph, Dublin Core, `<time datetime>`,
  and JSON-LD `datePublished` / `headline` / `author`) + optional `pypdf` PDF extraction.
* Two-tier document builders: `build_document_record` (`official_institution`) and
  `build_news_document_record` (`financial_news`), plus seamless `data/cb/*.json` loading.
"""

from __future__ import annotations

import email.utils
import json
import logging
import re
import xml.etree.ElementTree as ET
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import pandas as pd

from fxradar import cb_text, config
from fxradar.docs.schema import (
    DocumentRecord,
    effective_date,
    extract_domain,
    parse_aware_datetime,
    sha256_bytes,
    sha256_text,
)
from fxradar.docs.sources import (
    INSTITUTIONS,
    DisallowedSourceError,
    normalize_doc_type,
    resolve_institution,
    stamp_published_at,
    validate_news_url,
    validate_official_url,
    validate_source_url,
)
from fxradar.external.atomic import (
    atomic_write_bytes as atomic_write_bytes,
)
from fxradar.external.atomic import (
    atomic_write_json as atomic_write_json,
)
from fxradar.external.atomic import (
    atomic_write_text as atomic_write_text,
)

log = logging.getLogger(__name__)

DOCS_DIR = config.DATA_DIR / "docs"
HTTP_CACHE_DIR = DOCS_DIR / ".http_cache"
USER_AGENT = cb_text.USER_AGENT
DEFAULT_TIMEOUT_S = 30.0

# Transport callable signature: (url, request_headers) -> (status_code, response_headers, body_bytes)
HttpTransport = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


# --------------------------------------------------------------------------------------
# Polite HTTP conditional cache (ETag + If-Modified-Since)
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FetchResult:
    """Outcome of a conditional HTTP GET against an allow-listed endpoint."""

    url: str
    status_code: int
    from_cache: bool
    body: bytes
    etag: str | None
    last_modified: str | None
    fetched_at: str


def _validate_hop_url(
    hop_url: str,
    *,
    institution: str | None = None,
    allow_news: bool = False,
) -> None:
    """Validate a single request/redirect URL hop against the active allowlist tier."""
    if institution is not None or not allow_news:
        validate_official_url(hop_url, institution=institution)
    else:
        validate_source_url(hop_url, allow_news=True)


def _default_requests_transport(
    url: str,
    headers: dict[str, str],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    *,
    institution: str | None = None,
    allow_news: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    import requests

    _validate_hop_url(url, institution=institution, allow_news=allow_news)
    resp = requests.get(url, headers=headers, timeout=timeout_s, allow_redirects=True)
    for hop in getattr(resp, "history", ()) or ():
        hop_url = getattr(hop, "url", None)
        if hop_url:
            _validate_hop_url(str(hop_url), institution=institution, allow_news=allow_news)
        hop_headers = getattr(hop, "headers", None) or {}
        loc = hop_headers.get("Location") or hop_headers.get("location")
        if loc and hop_url:
            resolved_loc = urljoin(str(hop_url), str(loc))
            _validate_hop_url(resolved_loc, institution=institution, allow_news=allow_news)
    _validate_hop_url(str(resp.url), institution=institution, allow_news=allow_news)
    norm_headers = {k.lower(): v for k, v in resp.headers.items()}
    return int(resp.status_code), norm_headers, bytes(resp.content)


class PoliteDocumentFetcher:
    """Allow-listed HTTP fetcher with persistent `ETag` and `Last-Modified` conditional caching."""

    def __init__(
        self,
        cache_dir: Path = HTTP_CACHE_DIR,
        *,
        transport: HttpTransport | None = None,
        user_agent: str = USER_AGENT,
    ) -> None:
        self.cache_dir = cache_dir
        self._transport = transport
        self.user_agent = user_agent

    def _meta_path(self, url: str) -> Path:
        key = sha256_text(url)[:24]
        return self.cache_dir / f"{key}.meta.json"

    def _body_path(self, url: str) -> Path:
        key = sha256_text(url)[:24]
        return self.cache_dir / f"{key}.body"

    def fetch(
        self,
        url: str,
        *,
        institution: str | None = None,
        allow_news: bool = False,
    ) -> FetchResult:
        """GET `url` politely, reusing cached body on HTTP 304 Not Modified."""
        if institution is not None:
            validate_official_url(url, institution=institution)
        else:
            validate_source_url(url, allow_news=allow_news)

        meta_path = self._meta_path(url)
        body_path = self._body_path(url)
        cached_meta: dict[str, Any] = {}
        if meta_path.exists() and body_path.exists():
            try:
                cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                cached_meta = {}

        req_headers: dict[str, str] = {"User-Agent": self.user_agent}
        if cached_meta.get("etag"):
            req_headers["If-None-Match"] = str(cached_meta["etag"])
        if cached_meta.get("last_modified"):
            req_headers["If-Modified-Since"] = str(cached_meta["last_modified"])

        if self._transport is None:
            status, resp_headers, body = _default_requests_transport(
                url,
                req_headers,
                institution=institution,
                allow_news=allow_news,
            )
        else:
            status, resp_headers, body = self._transport(url, req_headers)
        lower_headers = {k.lower(): v for k, v in resp_headers.items()}
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()

        if status == 304 and body_path.exists():
            cached_bytes = body_path.read_bytes()
            return FetchResult(
                url=url,
                status_code=304,
                from_cache=True,
                body=cached_bytes,
                etag=cached_meta.get("etag"),
                last_modified=cached_meta.get("last_modified"),
                fetched_at=str(cached_meta.get("fetched_at") or now_iso),
            )

        if status != 200:
            raise RuntimeError(f"GET {url} returned HTTP {status}")

        etag = lower_headers.get("etag")
        last_mod = lower_headers.get("last-modified")
        atomic_write_bytes(body_path, body)
        atomic_write_json(
            meta_path,
            {
                "url": url,
                "etag": etag,
                "last_modified": last_mod,
                "sha256": sha256_bytes(body),
                "fetched_at": now_iso,
            },
            trailing_newline=True,
        )
        return FetchResult(
            url=url,
            status_code=200,
            from_cache=False,
            body=body,
            etag=etag,
            last_modified=last_mod,
            fetched_at=now_iso,
        )


# --------------------------------------------------------------------------------------
# HTML boilerplate stripping, HTML metadata extraction & PDF extraction
# --------------------------------------------------------------------------------------
_SKIP_HTML_TAGS = {
    "script",
    "style",
    "nav",
    "header",
    "footer",
    "aside",
    "noscript",
    "form",
    "svg",
    "button",
    "iframe",
}
_CONTENT_TAGS = {"h1", "h2", "h3", "p", "li", "blockquote"}
_BOILERPLATE_LINE_RE = re.compile(
    r"^(?:"
    r"for media inquiries|media contact|contact us|share this page|cookie settings|"
    r"accept cookies|your settings|related topics|back to top|all rights reserved|"
    r"skip to main content|last update[:\s]|follow us on"
    r")",
    re.IGNORECASE,
)

_PUB_META_KEYS = frozenset(
    {
        "article:published_time",
        "og:published_time",
        "pubdate",
        "publishdate",
        "publication_date",
        "dc.date",
        "dc.date.issued",
        "dcterms.issued",
        "date",
        "datepublished",
    }
)
_TITLE_META_KEYS = frozenset({"og:title", "twitter:title", "dc.title", "dcterms.title"})
_AUTHOR_META_KEYS = frozenset({"author", "article:author", "dc.creator", "dcterms.creator", "byl"})
_DESC_META_KEYS = frozenset({"description", "og:description", "twitter:description"})


class _CleanArticleParser(HTMLParser):
    """Stdlib HTML extractor dropping Chrome/navigation/cookie/footer boilerplate."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str = ""
        self.paragraphs: list[str] = []
        self._in_title = False
        self._title_buf: list[str] = []
        self._skip_depth = 0
        self._active_tag: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "").lower() for k, v in attrs}
        cls_id = f"{attr_map.get('class', '')} {attr_map.get('id', '')} {attr_map.get('role', '')}"
        if tag in _SKIP_HTML_TAGS or any(
            noise in cls_id
            for noise in ("cookie", "breadcrumb", "navbar", "sidebar", "footer", "share", "banner")
        ):
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if tag == "title":
            self._in_title = True
            self._title_buf = []
        elif tag in _CONTENT_TAGS:
            self._active_tag = tag
            self._buf = []
        elif tag == "br" and self._active_tag is not None:
            self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._skip_depth > 0:
            if tag in _SKIP_HTML_TAGS or tag in {"div", "section"}:
                self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "title" and self._in_title:
            self._in_title = False
            if not self.title:
                self.title = re.sub(r"\s+", " ", "".join(self._title_buf)).strip()
        elif tag == self._active_tag:
            text = re.sub(r"[^\S\n]+", " ", "".join(self._buf))
            text = re.sub(r" *\n[ \n]*", "\n", text).strip()
            if text and not _BOILERPLATE_LINE_RE.search(text):
                if tag == "h1" and not self.title:
                    self.title = text
                elif tag in {"p", "li", "blockquote"} or (tag in {"h2", "h3"} and len(text) > 12):
                    self.paragraphs.append(text)
            self._active_tag = None
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self._title_buf.append(data)
        if self._active_tag is not None:
            self._buf.append(data)


class _HtmlMetadataParser(HTMLParser):
    """Stdlib metadata parser for `<meta>`, `<time datetime>`, `<title>`, and JSON-LD scripts."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.time_values: list[str] = []
        self.json_ld_blocks: list[str] = []
        self.page_title: str = ""
        self._in_title = False
        self._title_buf: list[str] = []
        self._in_json_ld = False
        self._ld_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "").strip() for k, v in attrs}
        if tag == "meta":
            content = amap.get("content", "")
            if not content:
                return
            for key_attr in ("property", "name", "itemprop"):
                k = amap.get(key_attr, "").lower()
                if k and k not in self.meta:
                    self.meta[k] = content
        elif tag == "time":
            dt_val = amap.get("datetime", "")
            if dt_val:
                self.time_values.append(dt_val)
        elif tag == "title":
            self._in_title = True
            self._title_buf = []
        elif tag == "script" and "ld+json" in amap.get("type", "").lower():
            self._in_json_ld = True
            self._ld_buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self._in_title:
            self._in_title = False
            if not self.page_title:
                self.page_title = re.sub(r"\s+", " ", "".join(self._title_buf)).strip()
        elif tag == "script" and self._in_json_ld:
            self._in_json_ld = False
            raw = "".join(self._ld_buf).strip()
            if raw:
                self.json_ld_blocks.append(raw)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_buf.append(data)
        elif self._in_json_ld:
            self._ld_buf.append(data)


def _normalize_meta_timestamp(raw: str) -> str:
    """Normalize an extracted HTML timestamp into ISO-8601 when parseable."""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    try:
        return parse_aware_datetime(cleaned).replace(microsecond=0).isoformat()
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(cleaned)
        if dt.tzinfo is not None and dt.utcoffset() is not None:
            return dt.replace(microsecond=0).isoformat()
    except (TypeError, ValueError):
        pass
    return cleaned


def _iter_json_ld_dicts(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(node, dict):
        out.append(node)
        if isinstance(node.get("@graph"), list):
            for item in node["@graph"]:
                out.extend(_iter_json_ld_dicts(item))
    elif isinstance(node, list):
        for item in node:
            out.extend(_iter_json_ld_dicts(item))
    return out


def _extract_ld_author(author_val: Any) -> str:
    if isinstance(author_val, str):
        return author_val.strip()
    if isinstance(author_val, dict):
        return str(author_val.get("name") or "").strip()
    if isinstance(author_val, list):
        names = [_extract_ld_author(x) for x in author_val]
        return ", ".join(n for n in names if n)
    return ""


def extract_html_metadata(html: str) -> dict[str, str]:
    """Extract `published_at`, `title`, `author`, and `description` from HTML meta/time/JSON-LD."""
    parser = _HtmlMetadataParser()
    parser.feed(html)
    parser.close()

    published_at = ""
    title = ""
    author = ""
    description = ""

    # 1. Meta tags (`article:published_time`, `pubdate`, `DC.date.issued`, OpenGraph, etc.)
    for k, val in parser.meta.items():
        if not published_at and k in _PUB_META_KEYS:
            published_at = _normalize_meta_timestamp(val)
        elif not title and k in _TITLE_META_KEYS:
            title = re.sub(r"\s+", " ", val).strip()
        elif not author and k in _AUTHOR_META_KEYS:
            author = re.sub(r"\s+", " ", val).strip()
        elif not description and k in _DESC_META_KEYS:
            description = re.sub(r"\s+", " ", val).strip()

    # 2. JSON-LD (`datePublished`, `headline`, `author`)
    for raw_ld in parser.json_ld_blocks:
        try:
            parsed_ld = json.loads(raw_ld)
        except json.JSONDecodeError:
            continue
        for obj in _iter_json_ld_dicts(parsed_ld):
            if not published_at:
                dp = str(obj.get("datePublished") or obj.get("dateCreated") or "").strip()
                if dp:
                    published_at = _normalize_meta_timestamp(dp)
            if not title:
                hl = str(obj.get("headline") or obj.get("name") or "").strip()
                if hl:
                    title = re.sub(r"\s+", " ", hl)
            if not author and "author" in obj:
                au = _extract_ld_author(obj["author"])
                if au:
                    author = au
            if not description:
                desc = str(obj.get("description") or "").strip()
                if desc:
                    description = re.sub(r"\s+", " ", desc)

    # 3. `<time datetime="...">` and `<title>` fallbacks
    if not published_at and parser.time_values:
        published_at = _normalize_meta_timestamp(parser.time_values[0])
    if not title and parser.page_title:
        title = parser.page_title

    out: dict[str, str] = {}
    if published_at:
        out["published_at"] = published_at
    if title:
        out["title"] = title
    if author:
        out["author"] = author
    if description:
        out["description"] = description
    return out


def strip_html_boilerplate(html: str, *, institution: str | None = None) -> tuple[str, str]:
    """Extract `(title, clean_body)` from raw HTML without external dependencies."""
    inst = resolve_institution(institution).code if institution else None
    parser = _CleanArticleParser()
    parser.feed(html)
    parser.close()
    title = cb_text.page_title(html) or parser.title

    if inst in cb_text.BANKS:
        windowed = cb_text.extract_statement(inst, html)
        if windowed:
            return title, windowed

    deduped: list[str] = []
    for para in parser.paragraphs:
        if _BOILERPLATE_LINE_RE.search(para):
            continue
        if not deduped or deduped[-1] != para:
            deduped.append(para)
    return title, "\n\n".join(deduped).strip()


def extract_pdf_bytes(data: bytes) -> str:
    """Extract clean paragraph text from PDF bytes via optional `pypdf` (`""` if unavailable)."""
    raw = cb_text.pdf_to_text(data)
    if not raw:
        return ""
    joined = re.sub(r"-\n(?=[a-z])", "", raw)
    blocks = re.split(r"\n\s*\n", joined)
    cleaned: list[str] = []
    for block in blocks:
        para = re.sub(r"\s+", " ", block).strip()
        if not para or len(para) < 20:
            continue
        if re.match(r"^page \d+(\s+of\s+\d+)?$", para, re.IGNORECASE):
            continue
        if _BOILERPLATE_LINE_RE.search(para):
            continue
        cleaned.append(para)
    return "\n\n".join(cleaned).strip()


# --------------------------------------------------------------------------------------
# RSS 2.0 / RDF 1.0 / Atom XML feed parsing & batch feed runner
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FeedItem:
    """Normalized entry parsed from an official RSS or Atom feed."""

    title: str
    url: str
    published_at: str
    summary: str
    institution: str
    doc_type: str


def _parse_feed_timestamp(raw_ts: str, institution: str) -> str:
    """Parse RFC-2822 or ISO-8601 feed timestamps into timezone-aware ISO-8601 strings."""
    cleaned = raw_ts.strip()
    if not cleaned:
        raise ValueError("empty feed timestamp")
    try:
        return parse_aware_datetime(cleaned).replace(microsecond=0).isoformat()
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(cleaned)
        return stamp_published_at(institution, dt)
    except (TypeError, ValueError):
        pass
    if len(cleaned) >= 10 and cleaned[4] == "-" and cleaned[7] == "-":
        return stamp_published_at(institution, date.fromisoformat(cleaned[:10]))
    raise ValueError(f"unparseable feed timestamp {raw_ts!r}")


def _infer_feed_doc_type(title: str, url: str, default_doc_type: str) -> str:
    low = f"{title} {url}".lower()
    if "speech" in low or "remarks by" in low or "/speeches/" in low or "cbspeeches" in low:
        return "speech"
    if "minutes" in low:
        return "minutes"
    if any(
        cue in low
        for cue in (
            "fomc statement",
            "monetary policy decision",
            "monetary policy assessment",
            "monetary policy summary",
            "interest rate decision",
        )
    ):
        return "monetary_policy_statement"
    if any(cue in low for cue in ("euro-indicators", "cpi", "employment situation", "gdp")):
        return "statistical_release"
    return normalize_doc_type(default_doc_type) or "press_release"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_feed_xml(
    xml_text: str,
    *,
    institution: str,
    default_doc_type: str = "press_release",
) -> list[FeedItem]:
    """Parse RSS 2.0, RDF RSS 1.0, or Atom XML safely into allow-listed `FeedItem` records."""
    if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        raise ValueError("refusing XML feed containing DOCTYPE or ENTITY declarations")
    spec = resolve_institution(institution)
    root = ET.fromstring(xml_text.strip())
    items: list[FeedItem] = []

    for elem in root.iter():
        lname = _local_name(elem.tag)
        if lname not in {"item", "entry"}:
            continue
        title = ""
        link = ""
        pub_raw = ""
        summary = ""
        for child in elem:
            cname = _local_name(child.tag)
            ctext = (child.text or "").strip()
            if cname == "title" and ctext:
                title = re.sub(r"\s+", " ", ctext)
            elif cname == "link":
                href = (child.attrib.get("href") or "").strip()
                rel = (child.attrib.get("rel") or "alternate").strip().lower()
                candidate = href or ctext
                if candidate and (not link or rel == "alternate"):
                    link = candidate
            elif cname in {"pubdate", "published", "updated", "date"} and ctext and not pub_raw:
                pub_raw = ctext
            elif (
                cname in {"description", "summary", "content", "encoded"}
                and ctext
                and len(ctext) > len(summary)
            ):
                _, stripped = strip_html_boilerplate(f"<p>{ctext}</p>")
                summary = stripped or re.sub(r"<[^>]+>", " ", ctext).strip()

        if not link or not pub_raw:
            continue
        try:
            validate_official_url(link)
            pub_iso = _parse_feed_timestamp(pub_raw, spec.code)
        except (DisallowedSourceError, ValueError) as exc:
            log.debug("skipping feed entry %r: %s", link, exc)
            continue

        dtype = _infer_feed_doc_type(title, link, default_doc_type)
        items.append(
            FeedItem(
                title=title or f"{spec.code} {dtype.replace('_', ' ')}",
                url=link,
                published_at=pub_iso,
                summary=re.sub(r"\s+", " ", summary).strip(),
                institution=spec.code,
                doc_type=dtype,
            )
        )
    items.sort(key=lambda x: (x.published_at, x.url))
    return items


# --------------------------------------------------------------------------------------
# Document construction, batch feed runner & corpus loading
# --------------------------------------------------------------------------------------
def build_document_record(
    *,
    institution: str,
    doc_type: str,
    title: str,
    url: str,
    published_at: date | datetime | str,
    text: str,
    fetched_at: str | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
    artifact_path: str = "data/docs",
) -> DocumentRecord:
    """Validate Tier-1 official allowlist and construct a content-hashed `DocumentRecord`."""
    spec = validate_official_url(url, institution=institution)
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("document text must be non-empty")
    pub_iso = stamp_published_at(spec.code, published_at)
    pub_day = parse_aware_datetime(pub_iso).date().isoformat()
    canon_type = normalize_doc_type(doc_type) or "press_release"
    sha = sha256_text(clean_text)
    doc_id = f"{spec.code}_{pub_day}_{sha[:8]}"
    now_iso = fetched_at or datetime.now(UTC).replace(microsecond=0).isoformat()
    return DocumentRecord(
        doc_id=doc_id,
        institution=spec.code,
        doc_type=canon_type,
        raw_doc_type=doc_type,
        title=title.strip() or f"{spec.code} {canon_type.replace('_', ' ')} ({pub_day})",
        url=url,
        domain=extract_domain(url),
        published_at=pub_iso,
        fetched_at=now_iso,
        text=clean_text,
        sha256=sha,
        source_tier=spec.source_tier,
        etag=etag,
        last_modified=last_modified,
        artifact_path=artifact_path,
    )


def _stamp_news_published_at(published: date | datetime | str) -> str:
    """Normalize a news publication timestamp into a timezone-aware ISO-8601 string."""
    if isinstance(published, datetime):
        return parse_aware_datetime(published).replace(microsecond=0).isoformat()
    if isinstance(published, date):
        return datetime(
            published.year, published.month, published.day, 12, 0, tzinfo=UTC
        ).isoformat()
    if isinstance(published, str):
        text = published.strip()
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            d = date.fromisoformat(text)
            return datetime(d.year, d.month, d.day, 12, 0, tzinfo=UTC).isoformat()
        return parse_aware_datetime(text).replace(microsecond=0).isoformat()
    raise TypeError(f"unsupported news published_at value: {published!r}")


def build_news_document_record(
    *,
    url: str,
    title: str,
    published_at: date | datetime | str,
    text: str,
    source: str | None = None,
    fetched_at: str | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
    artifact_path: str = "data/docs/news",
) -> DocumentRecord:
    """Validate Tier-2 news allowlist and build a `DocumentRecord` with `source_tier='financial_news'`."""
    news_spec = validate_news_url(url, source=source)
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("news document text must be non-empty")
    pub_iso = _stamp_news_published_at(published_at)
    pub_day = parse_aware_datetime(pub_iso).date().isoformat()
    sha = sha256_text(clean_text)
    doc_id = f"{news_spec.code}_{pub_day}_{sha[:8]}"
    now_iso = fetched_at or datetime.now(UTC).replace(microsecond=0).isoformat()
    return DocumentRecord(
        doc_id=doc_id,
        institution=news_spec.code,
        doc_type="financial_news",
        raw_doc_type="financial_news",
        title=title.strip() or f"{news_spec.name} ({pub_day})",
        url=url,
        domain=extract_domain(url),
        published_at=pub_iso,
        fetched_at=now_iso,
        text=clean_text,
        sha256=sha,
        source_tier=news_spec.source_tier,
        etag=etag,
        last_modified=last_modified,
        artifact_path=artifact_path,
    )


def save_document(record: DocumentRecord, docs_dir: Path = DOCS_DIR) -> Path:
    """Persist a `DocumentRecord` atomically under `docs_dir / <doc_id>.json`."""
    out_path = docs_dir / f"{record.doc_id}.json"
    rel_artifact = f"data/docs/{out_path.name}"
    payload = record.to_dict()
    payload["artifact_path"] = rel_artifact
    return atomic_write_json(out_path, payload, trailing_newline=True)


def ingest_url(
    url: str,
    *,
    institution: str | None = None,
    doc_type: str = "press_release",
    published_at: date | datetime | str | None = None,
    title: str = "",
    fetcher: PoliteDocumentFetcher | None = None,
    docs_dir: Path | None = None,
) -> DocumentRecord:
    """Fetch an official HTML or PDF document conditionally, strip boilerplate, and build a record."""
    spec = validate_official_url(url, institution=institution)
    client = fetcher or PoliteDocumentFetcher()
    res = client.fetch(url, institution=spec.code)
    is_pdf = url.lower().endswith(".pdf") or res.body.startswith(b"%PDF")
    meta: dict[str, str] = {}
    if is_pdf:
        body_text = extract_pdf_bytes(res.body)
        extracted_title = title
    else:
        html = res.body.decode("utf-8", errors="replace")
        meta = extract_html_metadata(html)
        extracted_title, body_text = strip_html_boilerplate(html, institution=spec.code)
    final_title = title.strip() or extracted_title or meta.get("title", "")
    final_pub = published_at if published_at is not None else meta.get("published_at")
    if final_pub is None:
        raise ValueError(f"published_at missing and not found in HTML metadata for {url!r}")
    rec = build_document_record(
        institution=spec.code,
        doc_type=doc_type,
        title=final_title,
        url=url,
        published_at=final_pub,
        text=body_text,
        fetched_at=res.fetched_at,
        etag=res.etag,
        last_modified=res.last_modified,
    )
    if docs_dir is not None:
        save_document(rec, docs_dir=docs_dir)
    return rec


def ingest_feeds(
    institutions: Sequence[str] | None = None,
    *,
    fetcher: PoliteDocumentFetcher | None = None,
    docs_dir: Path | None = None,
    max_items_per_feed: int = 10,
    fetch_articles: bool = False,
) -> list[DocumentRecord]:
    """Batch-ingest official RSS/Atom feeds politely with URL & SHA-256 deduplication."""
    if max_items_per_feed <= 0:
        return []

    target_specs = (
        [resolve_institution(code) for code in institutions]
        if institutions is not None
        else [spec for spec in INSTITUTIONS.values() if spec.feed_urls]
    )
    client = fetcher or PoliteDocumentFetcher()
    seen_urls: set[str] = set()
    seen_shas: set[tuple[str, str]] = set()
    ingested: list[DocumentRecord] = []

    for spec in target_specs:
        for feed_url in spec.feed_urls:
            try:
                res = client.fetch(feed_url, institution=spec.code)
                xml_text = res.body.decode("utf-8", errors="replace")
                feed_items = parse_feed_xml(xml_text, institution=spec.code)
            except Exception as exc:
                log.warning("feed fetch/parse failed for %s (%s): %s", spec.code, feed_url, exc)
                continue

            # Take newest `max_items_per_feed` items per feed
            recent_items = sorted(feed_items, key=lambda x: x.published_at, reverse=True)[
                :max_items_per_feed
            ]
            for item in sorted(recent_items, key=lambda x: (x.published_at, x.url)):
                norm_url = item.url.strip()
                if norm_url in seen_urls:
                    continue
                seen_urls.add(norm_url)

                body_text = item.summary.strip()
                pub_at = item.published_at
                title = item.title
                etag: str | None = None
                last_mod: str | None = None
                fetched_at = res.fetched_at

                if fetch_articles:
                    try:
                        art_res = client.fetch(norm_url, institution=spec.code)
                        fetched_at = art_res.fetched_at
                        etag = art_res.etag
                        last_mod = art_res.last_modified
                        if norm_url.lower().endswith(".pdf") or art_res.body.startswith(b"%PDF"):
                            extracted = extract_pdf_bytes(art_res.body)
                        else:
                            html = art_res.body.decode("utf-8", errors="replace")
                            meta = extract_html_metadata(html)
                            ext_title, extracted = strip_html_boilerplate(
                                html, institution=spec.code
                            )
                            if ext_title and not title:
                                title = ext_title
                            if meta.get("published_at"):
                                pub_at = meta["published_at"]
                        if extracted:
                            body_text = extracted
                    except Exception as exc:
                        log.debug(
                            "article fetch fallback to feed summary for %s: %s", norm_url, exc
                        )

                if not body_text:
                    body_text = title.strip()
                if not body_text:
                    continue

                try:
                    rec = build_document_record(
                        institution=spec.code,
                        doc_type=item.doc_type,
                        title=title,
                        url=norm_url,
                        published_at=pub_at,
                        text=body_text,
                        fetched_at=fetched_at,
                        etag=etag,
                        last_modified=last_mod,
                    )
                except (DisallowedSourceError, ValueError) as exc:
                    log.debug("skipping invalid feed record %s: %s", norm_url, exc)
                    continue

                dedup_key = (rec.institution, rec.sha256)
                if dedup_key in seen_shas:
                    continue
                seen_shas.add(dedup_key)
                if docs_dir is not None:
                    save_document(rec, docs_dir=docs_dir)
                ingested.append(rec)

    ingested.sort(key=lambda r: (r.published_at, r.institution, r.doc_id))
    return ingested


MAX_CB_RECORDS_CACHE = 8
_CB_RECORDS_CACHE: OrderedDict[tuple[str, int, int], tuple[DocumentRecord, ...]] = OrderedDict()


def clear_ingest_cache() -> None:
    """Clear the bounded in-process `load_cb_records` LRU cache."""
    _CB_RECORDS_CACHE.clear()


def load_cb_records(cb_dir: Path = cb_text.CB_DIR) -> list[DocumentRecord]:
    """Load all official `data/cb/*.json` statements via `cb_text.load_docs` as `DocumentRecord`s."""
    idx_path = cb_dir / "index.json"
    cache_key: tuple[str, int, int] | None = None
    if idx_path.exists():
        st = idx_path.stat()
        cache_key = (str(cb_dir.resolve()), st.st_mtime_ns, st.st_size)
        cached = _CB_RECORDS_CACHE.get(cache_key)
        if cached is not None:
            _CB_RECORDS_CACHE.move_to_end(cache_key)
            return list(cached)

    raw_docs = cb_text.load_docs(cb_dir)
    records: list[DocumentRecord] = []
    for raw in raw_docs:
        bank = str(raw["bank"]).upper()
        pub_day = parse_aware_datetime(str(raw["published_at"])).date().isoformat()
        art = f"data/cb/{bank}_{pub_day}.json"
        records.append(DocumentRecord.from_cb_doc(raw, artifact_path=art))
    if cache_key is not None:
        _CB_RECORDS_CACHE[cache_key] = tuple(records)
        _CB_RECORDS_CACHE.move_to_end(cache_key)
        while len(_CB_RECORDS_CACHE) > MAX_CB_RECORDS_CACHE:
            _CB_RECORDS_CACHE.popitem(last=False)
    return records


def load_ingested_records(docs_dir: Path = DOCS_DIR) -> list[DocumentRecord]:
    """Load additional ingested `DocumentRecord` files from `data/docs/*.json`."""
    if not docs_dir.exists():
        return []
    out: list[DocumentRecord] = []
    for path in sorted(docs_dir.glob("*.json")):
        if path.name.startswith(".") or path.name == "index.json":
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            out.append(DocumentRecord.from_dict(data))
        except (KeyError, ValueError, json.JSONDecodeError) as exc:
            log.warning("skipping unreadable document %s: %s", path, exc)
    out.sort(key=lambda r: (r.published_at, r.institution, r.doc_id))
    return out


def parse_as_of_cutoff(
    as_of: str | date | datetime | pd.Timestamp,
) -> tuple[datetime | None, pd.Timestamp]:
    """Parse `as_of` into `(exact_instant_or_None, effective_day_timestamp)`."""
    if isinstance(as_of, pd.Timestamp):
        if as_of.tzinfo is not None:
            dt = as_of.to_pydatetime()
            return dt, effective_date(dt)
        if (as_of.hour, as_of.minute, as_of.second, as_of.microsecond, as_of.nanosecond) != (
            0,
            0,
            0,
            0,
            0,
        ):
            raise ValueError(f"timestamp as_of with time-of-day must be timezone-aware: {as_of!r}")
        return None, as_of.normalize()
    if isinstance(as_of, datetime):
        dt = parse_aware_datetime(as_of)
        return dt, effective_date(dt)
    if isinstance(as_of, date):
        return None, pd.Timestamp(as_of)
    if isinstance(as_of, str):
        text = as_of.strip()
        if "T" in text or " " in text:
            dt = parse_aware_datetime(text)
            return dt, effective_date(dt)
        return None, pd.Timestamp(date.fromisoformat(text))
    raise TypeError(f"unsupported as_of value: {as_of!r}")


def coerce_as_of_date(as_of: str | date | datetime | pd.Timestamp) -> pd.Timestamp:
    """Normalize an `as_of` cutoff into its causal FX `effective_date` midnight `pd.Timestamp`."""
    _, eff_day = parse_as_of_cutoff(as_of)
    return eff_day


def is_record_known_as_of(
    rec: DocumentRecord,
    as_of: str | date | datetime | pd.Timestamp,
) -> bool:
    """Return True iff `rec` was published on or before `as_of` under date/instant rules."""
    instant, eff_day = parse_as_of_cutoff(as_of)
    if instant is not None:
        return rec.pub_datetime <= instant
    return rec.effective_timestamp <= eff_day


def load_all_documents(
    *,
    cb_dir: Path = cb_text.CB_DIR,
    docs_dir: Path = DOCS_DIR,
    as_of: str | date | datetime | pd.Timestamp | None = None,
) -> list[DocumentRecord]:
    """Load and deduplicate `data/cb/` + `data/docs/` records with optional `as_of` causal filter."""
    combined = load_cb_records(cb_dir) + load_ingested_records(docs_dir)
    seen: set[tuple[str, str]] = set()
    unique: list[DocumentRecord] = []
    for rec in combined:
        key = (rec.institution, rec.sha256)
        if key in seen:
            continue
        seen.add(key)
        unique.append(rec)

    if as_of is not None:
        instant, eff_day = parse_as_of_cutoff(as_of)
        if instant is not None:
            unique = [rec for rec in unique if rec.pub_datetime <= instant]
        else:
            unique = [rec for rec in unique if rec.effective_timestamp <= eff_day]

    unique.sort(key=lambda r: (r.published_at, r.institution, r.doc_id))
    return unique
