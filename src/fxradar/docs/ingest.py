"""Polite conditional ingestion, feed/HTML/PDF extraction, and corpus loading (`fxradar.docs.ingest`).

Capabilities:
* Atomic temp-file + `os.replace` writes so concurrent readers never observe partial JSON files.
* Polite HTTP fetching with `ETag` / `If-None-Match` and `Last-Modified` / `If-Modified-Since`
  conditional caching (`304 Not Modified` short-circuiting) and strict allowlist enforcement.
* RSS 2.0, RDF/RSS 1.0 (BIS/ECB), and Atom XML feed parsing using stdlib `xml.etree.ElementTree`
  with DTD/entity-expansion rejection.
* HTML boilerplate stripping (`nav`/`header`/`footer`/`aside`/cookie/media-inquiry noise removed)
  plus optional `pypdf` PDF extraction.
* Seamless loading of all `data/cb/*.json` official statements via `cb_text.load_docs` alongside
  extended documents under `data/docs/*.json`.
"""

from __future__ import annotations

import email.utils
import json
import logging
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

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
    DisallowedSourceError,
    normalize_doc_type,
    resolve_institution,
    stamp_published_at,
    validate_official_url,
)

log = logging.getLogger(__name__)

DOCS_DIR = config.DATA_DIR / "docs"
HTTP_CACHE_DIR = DOCS_DIR / ".http_cache"
USER_AGENT = cb_text.USER_AGENT
DEFAULT_TIMEOUT_S = 30.0

# Transport callable signature: (url, request_headers) -> (status_code, response_headers, body_bytes)
HttpTransport = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


# --------------------------------------------------------------------------------------
# Atomic file persistence (temp file in target directory + fsync + os.replace)
# --------------------------------------------------------------------------------------
def atomic_write_bytes(path: Path, data: bytes) -> Path:
    """Write `data` to `path` atomically via a same-directory temporary file and `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> Path:
    """Atomically write UTF-8 text to `path`."""
    return atomic_write_bytes(path, text.encode(encoding))


def atomic_write_json(path: Path, payload: Any, *, indent: int = 1, sort_keys: bool = True) -> Path:
    """Atomically serialize JSON to `path`."""
    rendered = json.dumps(payload, indent=indent, sort_keys=sort_keys, ensure_ascii=False) + "\n"
    return atomic_write_text(path, rendered)


# --------------------------------------------------------------------------------------
# Polite HTTP conditional cache (ETag + If-Modified-Since)
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FetchResult:
    """Outcome of a conditional HTTP GET against an allow-listed official endpoint."""

    url: str
    status_code: int
    from_cache: bool
    body: bytes
    etag: str | None
    last_modified: str | None
    fetched_at: str


def _default_requests_transport(
    url: str, headers: dict[str, str], timeout_s: float = DEFAULT_TIMEOUT_S
) -> tuple[int, dict[str, str], bytes]:
    import requests  # noqa: PLC0415

    resp = requests.get(url, headers=headers, timeout=timeout_s, allow_redirects=True)
    # Re-verify final URL after any HTTPS redirect so an allowlisted URL cannot redirect off-domain.
    validate_official_url(resp.url)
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
        self._transport = transport or _default_requests_transport
        self.user_agent = user_agent

    def _meta_path(self, url: str) -> Path:
        key = sha256_text(url)[:24]
        return self.cache_dir / f"{key}.meta.json"

    def _body_path(self, url: str) -> Path:
        key = sha256_text(url)[:24]
        return self.cache_dir / f"{key}.body"

    def fetch(self, url: str, *, institution: str | None = None) -> FetchResult:
        """GET `url` politely, reusing cached body on HTTP 304 Not Modified."""
        validate_official_url(url, institution=institution)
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
# HTML boilerplate stripping & PDF extraction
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


def strip_html_boilerplate(html: str, *, institution: str | None = None) -> tuple[str, str]:
    """Extract `(title, clean_body)` from raw HTML without external dependencies.

    Uses bank-specific windowing from `cb_text.extract_statement` first when applicable,
    falling back to `_CleanArticleParser` for speeches, statistical releases, BIS, and IMF pages.
    """
    inst = resolve_institution(institution).code if institution else None
    parser = _CleanArticleParser()
    parser.feed(html)
    parser.close()
    title = cb_text.page_title(html) or parser.title

    if inst in cb_text.BANKS:
        windowed = cb_text.extract_statement(inst, html)
        if windowed:
            return title, windowed

    # Deduplicate consecutive identical blocks and strip trailing press/contact boilerplate.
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
# RSS 2.0 / RDF 1.0 / Atom XML feed parsing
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
    # Date-only (`YYYY-MM-DD`) fallback stamped at the institution's documented release time.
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
            elif cname in {"description", "summary", "content", "encoded"} and ctext:
                if len(ctext) > len(summary):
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
# Document ingestion & corpus loading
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
    """Validate source allowlist and construct a content-hashed `DocumentRecord`."""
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


def save_document(record: DocumentRecord, docs_dir: Path = DOCS_DIR) -> Path:
    """Persist a `DocumentRecord` atomically under `docs_dir / <doc_id>.json`."""
    out_path = docs_dir / f"{record.doc_id}.json"
    rel_artifact = f"data/docs/{out_path.name}"
    payload = record.to_dict()
    payload["artifact_path"] = rel_artifact
    return atomic_write_json(out_path, payload)


def ingest_url(
    url: str,
    *,
    institution: str | None = None,
    doc_type: str = "press_release",
    published_at: date | datetime | str,
    title: str = "",
    fetcher: PoliteDocumentFetcher | None = None,
    docs_dir: Path | None = None,
) -> DocumentRecord:
    """Fetch an official HTML or PDF document conditionally, strip boilerplate, and build a record."""
    spec = validate_official_url(url, institution=institution)
    client = fetcher or PoliteDocumentFetcher()
    res = client.fetch(url, institution=spec.code)
    is_pdf = url.lower().endswith(".pdf") or res.body.startswith(b"%PDF")
    if is_pdf:
        body_text = extract_pdf_bytes(res.body)
        extracted_title = title
    else:
        html = res.body.decode("utf-8", errors="replace")
        extracted_title, body_text = strip_html_boilerplate(html, institution=spec.code)
    final_title = title.strip() or extracted_title
    rec = build_document_record(
        institution=spec.code,
        doc_type=doc_type,
        title=final_title,
        url=url,
        published_at=published_at,
        text=body_text,
        fetched_at=res.fetched_at,
        etag=res.etag,
        last_modified=res.last_modified,
    )
    if docs_dir is not None:
        save_document(rec, docs_dir=docs_dir)
    return rec


_CB_RECORDS_CACHE: dict[tuple[str, int, int], tuple[DocumentRecord, ...]] = {}


def load_cb_records(cb_dir: Path = cb_text.CB_DIR) -> list[DocumentRecord]:
    """Load all official `data/cb/*.json` statements via `cb_text.load_docs` as `DocumentRecord`s."""
    idx_path = cb_dir / "index.json"
    cache_key: tuple[str, int, int] | None = None
    if idx_path.exists():
        st = idx_path.stat()
        cache_key = (str(cb_dir.resolve()), st.st_mtime_ns, st.st_size)
        cached = _CB_RECORDS_CACHE.get(cache_key)
        if cached is not None:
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
    """Parse `as_of` into `(exact_instant_or_None, effective_day_timestamp)`.

    * Date-only inputs (`"YYYY-MM-DD"`, `date`, or midnight-normalized naive `pd.Timestamp`)
      return `(None, pd.Timestamp(day))`, enforcing the `17:00 America/New_York` close rule
      (`doc.effective_timestamp <= effective_day`).
    * Timestamp inputs (timezone-aware `datetime` / `pd.Timestamp` or ISO string with time `"T"`/`" "`)
      return `(aware_dt, effective_date(aware_dt))`, enforcing exact publication-instant causality
      (`doc.pub_datetime <= aware_dt`) while anchoring recency/mood panels at `effective_date(aware_dt)`.
    """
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
