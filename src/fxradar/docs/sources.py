"""Two-tier allow-listed publishers (`fxradar.docs.sources`): official institutions & financial news.

Tier 1 — Official Institutions (`source_tier="official_institution"`, `ALLOWLIST_DOMAINS`):
* Core 4 FX majors central banks (`CENTRAL_BANKS` — preserved for `PANEL_COLUMNS` compatibility):
  FOMC / Federal Reserve, ECB, SNB, Bank of England (BoE)
* Extended G10 central banks (`EXTENDED_CENTRAL_BANKS`):
  Bank of Japan (BOJ), Bank of Canada (BOC), Reserve Bank of Australia (RBA),
  Reserve Bank of New Zealand (RBNZ), Sveriges Riksbank (RIKSBANK)
* Multilateral monetary & macro statistical agencies:
  BIS, IMF, Eurostat, U.S. BLS, U.S. BEA

Tier 2 — Curated Financial & Macro News (`source_tier="financial_news"`, `NEWS_ALLOWLIST_DOMAINS`):
* Strictly isolated from `ALLOWLIST_DOMAINS`: `validate_official_url` ALWAYS rejects commercial news
  URLs; callers must opt in explicitly via `validate_news_url` or `validate_source_url(..., allow_news=True)`.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

from fxradar.docs.schema import (
    InstitutionSpec,
    NewsSourceSpec,
    extract_domain,
    parse_aware_datetime,
)

TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "mod",
        "msclkid",
        "ocid",
        "ref",
        "taid",
        "utm_campaign",
        "utm_content",
        "utm_medium",
        "utm_source",
        "utm_term",
    }
)


class DisallowedSourceError(ValueError):
    """Raised when a URL or publisher falls outside the requested allowlist tier."""


INSTITUTIONS: dict[str, InstitutionSpec] = {
    "FOMC": InstitutionSpec(
        code="FOMC",
        name="Federal Reserve (FOMC)",
        primary_domain="federalreserve.gov",
        allowed_domains=("federalreserve.gov",),
        default_pub_time="14:00",
        timezone="America/New_York",
        currencies=("USD",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech", "minutes"),
        feed_urls=(
            "https://www.federalreserve.gov/feeds/press_monetary.xml",
            "https://www.federalreserve.gov/feeds/speeches.xml",
        ),
        is_central_bank=True,
    ),
    "ECB": InstitutionSpec(
        code="ECB",
        name="European Central Bank",
        primary_domain="ecb.europa.eu",
        allowed_domains=("ecb.europa.eu",),
        default_pub_time="14:15",
        timezone="Europe/Berlin",
        currencies=("EUR",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech", "minutes"),
        feed_urls=(
            "https://www.ecb.europa.eu/rss/press.html",
            "https://www.ecb.europa.eu/rss/speeches.html",
        ),
        is_central_bank=True,
    ),
    "SNB": InstitutionSpec(
        code="SNB",
        name="Swiss National Bank",
        primary_domain="snb.ch",
        allowed_domains=("snb.ch",),
        default_pub_time="09:30",
        timezone="Europe/Zurich",
        currencies=("CHF",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech"),
        feed_urls=("https://www.snb.ch/public/en/rss/pressrel",),
        is_central_bank=True,
    ),
    "BOE": InstitutionSpec(
        code="BOE",
        name="Bank of England",
        primary_domain="bankofengland.co.uk",
        allowed_domains=("bankofengland.co.uk",),
        default_pub_time="12:00",
        timezone="Europe/London",
        currencies=("GBP",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech", "minutes"),
        feed_urls=(
            "https://www.bankofengland.co.uk/rss/news",
            "https://www.bankofengland.co.uk/rss/speeches",
        ),
        is_central_bank=True,
    ),
    "BOJ": InstitutionSpec(
        code="BOJ",
        name="Bank of Japan",
        primary_domain="boj.or.jp",
        allowed_domains=("boj.or.jp",),
        default_pub_time="12:00",
        timezone="Asia/Tokyo",
        currencies=("JPY",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech", "minutes"),
        feed_urls=("https://www.boj.or.jp/en/rss/whatsnew.xml",),
        is_central_bank=True,
    ),
    "BOC": InstitutionSpec(
        code="BOC",
        name="Bank of Canada",
        primary_domain="bankofcanada.ca",
        allowed_domains=("bankofcanada.ca",),
        default_pub_time="09:45",
        timezone="America/Toronto",
        currencies=("CAD",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech"),
        feed_urls=("https://www.bankofcanada.ca/content_type/press-releases/feed/",),
        is_central_bank=True,
    ),
    "RBA": InstitutionSpec(
        code="RBA",
        name="Reserve Bank of Australia",
        primary_domain="rba.gov.au",
        allowed_domains=("rba.gov.au",),
        default_pub_time="14:30",
        timezone="Australia/Sydney",
        currencies=("AUD",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech", "minutes"),
        feed_urls=("https://www.rba.gov.au/rss/rss-cb-media-releases.xml",),
        is_central_bank=True,
    ),
    "RBNZ": InstitutionSpec(
        code="RBNZ",
        name="Reserve Bank of New Zealand",
        primary_domain="rbnz.govt.nz",
        allowed_domains=("rbnz.govt.nz",),
        default_pub_time="14:00",
        timezone="Pacific/Auckland",
        currencies=("NZD",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech"),
        feed_urls=("https://www.rbnz.govt.nz/feeds/news",),
        is_central_bank=True,
    ),
    "RIKSBANK": InstitutionSpec(
        code="RIKSBANK",
        name="Sveriges Riksbank",
        primary_domain="riksbank.se",
        allowed_domains=("riksbank.se",),
        default_pub_time="09:30",
        timezone="Europe/Stockholm",
        currencies=("SEK",),
        supported_doc_types=("monetary_policy_statement", "press_release", "speech", "minutes"),
        feed_urls=("https://www.riksbank.se/en-gb/rss/press-releases/",),
        is_central_bank=True,
    ),
    "BIS": InstitutionSpec(
        code="BIS",
        name="Bank for International Settlements",
        primary_domain="bis.org",
        allowed_domains=("bis.org",),
        default_pub_time="12:00",
        timezone="Europe/Zurich",
        currencies=("USD", "EUR", "CHF", "GBP", "JPY"),
        supported_doc_types=("press_release", "speech", "research_bulletin"),
        feed_urls=(
            "https://www.bis.org/doclist/cbspeeches.rss",
            "https://www.bis.org/doclist/all_pressrels.rss",
        ),
        is_central_bank=False,
    ),
    "IMF": InstitutionSpec(
        code="IMF",
        name="International Monetary Fund",
        primary_domain="imf.org",
        allowed_domains=("imf.org",),
        default_pub_time="10:00",
        timezone="America/New_York",
        currencies=("USD", "EUR", "JPY", "GBP"),
        supported_doc_types=("press_release", "speech", "research_bulletin"),
        feed_urls=("https://www.imf.org/en/News/RSS",),
        is_central_bank=False,
    ),
    "EUROSTAT": InstitutionSpec(
        code="EUROSTAT",
        name="Eurostat (Statistical Office of the European Union)",
        primary_domain="ec.europa.eu",
        allowed_domains=("ec.europa.eu", "europa.eu"),
        default_pub_time="11:00",
        timezone="Europe/Brussels",
        currencies=("EUR",),
        supported_doc_types=("statistical_release", "press_release"),
        feed_urls=("https://ec.europa.eu/eurostat/en/web/main/news/euro-indicators",),
        is_central_bank=False,
    ),
    "BLS": InstitutionSpec(
        code="BLS",
        name="U.S. Bureau of Labor Statistics",
        primary_domain="bls.gov",
        allowed_domains=("bls.gov",),
        default_pub_time="08:30",
        timezone="America/New_York",
        currencies=("USD",),
        supported_doc_types=("statistical_release", "press_release"),
        feed_urls=("https://www.bls.gov/feed/bls_latest.rss",),
        is_central_bank=False,
    ),
    "BEA": InstitutionSpec(
        code="BEA",
        name="U.S. Bureau of Economic Analysis",
        primary_domain="bea.gov",
        allowed_domains=("bea.gov", "apps.bea.gov"),
        default_pub_time="08:30",
        timezone="America/New_York",
        currencies=("USD",),
        supported_doc_types=("statistical_release", "press_release"),
        feed_urls=("https://apps.bea.gov/rss/rss.xml",),
        is_central_bank=False,
    ),
}

# Core 4 FX majors central banks — MUST remain unchanged for `mood.PANEL_COLUMNS` compatibility!
CENTRAL_BANKS: tuple[str, ...] = ("FOMC", "ECB", "SNB", "BOE")
EXTENDED_CENTRAL_BANKS: tuple[str, ...] = ("BOJ", "BOC", "RBA", "RBNZ", "RIKSBANK")
ALL_CENTRAL_BANKS: tuple[str, ...] = CENTRAL_BANKS + EXTENDED_CENTRAL_BANKS

ALLOWLIST_DOMAINS: frozenset[str] = frozenset(
    dom for spec in INSTITUTIONS.values() for dom in spec.allowed_domains
)

# Tier 2 — Financial & Macro News Allowlist (strictly disjoint from `ALLOWLIST_DOMAINS`)
NEWS_SOURCES: dict[str, NewsSourceSpec] = {
    "REUTERS": NewsSourceSpec(
        code="REUTERS",
        name="Reuters",
        primary_domain="reuters.com",
        allowed_domains=("reuters.com",),
    ),
    "FT": NewsSourceSpec(
        code="FT",
        name="Financial Times",
        primary_domain="ft.com",
        allowed_domains=("ft.com",),
        region="UK",
    ),
    "BLOOMBERG": NewsSourceSpec(
        code="BLOOMBERG",
        name="Bloomberg",
        primary_domain="bloomberg.com",
        allowed_domains=("bloomberg.com",),
        region="US",
    ),
    "WSJ": NewsSourceSpec(
        code="WSJ",
        name="The Wall Street Journal",
        primary_domain="wsj.com",
        allowed_domains=("wsj.com",),
        region="US",
    ),
    "CNBC": NewsSourceSpec(
        code="CNBC",
        name="CNBC",
        primary_domain="cnbc.com",
        allowed_domains=("cnbc.com",),
        region="US",
    ),
    "MARKETWATCH": NewsSourceSpec(
        code="MARKETWATCH",
        name="MarketWatch",
        primary_domain="marketwatch.com",
        allowed_domains=("marketwatch.com",),
        region="US",
    ),
    "SWISSINFO": NewsSourceSpec(
        code="SWISSINFO",
        name="SWI swissinfo.ch",
        primary_domain="swissinfo.ch",
        allowed_domains=("swissinfo.ch",),
        region="CH",
    ),
    "FXSTREET": NewsSourceSpec(
        code="FXSTREET",
        name="FXStreet",
        primary_domain="fxstreet.com",
        allowed_domains=("fxstreet.com",),
    ),
    "FOREXLIVE": NewsSourceSpec(
        code="FOREXLIVE",
        name="ForexLive",
        primary_domain="forexlive.com",
        allowed_domains=("forexlive.com",),
    ),
    "INVESTING": NewsSourceSpec(
        code="INVESTING",
        name="Investing.com",
        primary_domain="investing.com",
        allowed_domains=("investing.com",),
    ),
    "AP": NewsSourceSpec(
        code="AP",
        name="Associated Press",
        primary_domain="apnews.com",
        allowed_domains=("apnews.com",),
        region="US",
    ),
    "BBC": NewsSourceSpec(
        code="BBC",
        name="BBC News",
        primary_domain="bbc.com",
        allowed_domains=("bbc.com", "bbc.co.uk"),
        region="UK",
    ),
    "ECONOMIST": NewsSourceSpec(
        code="ECONOMIST",
        name="The Economist",
        primary_domain="economist.com",
        allowed_domains=("economist.com",),
        region="UK",
    ),
}

NEWS_ALLOWLIST_DOMAINS: frozenset[str] = frozenset(
    dom for spec in NEWS_SOURCES.values() for dom in spec.allowed_domains
)

_INSTITUTION_ALIASES: dict[str, str] = {
    "fomc": "FOMC",
    "fed": "FOMC",
    "federal reserve": "FOMC",
    "frb": "FOMC",
    "ecb": "ECB",
    "european central bank": "ECB",
    "snb": "SNB",
    "swiss national bank": "SNB",
    "boe": "BOE",
    "bank of england": "BOE",
    "mpc": "BOE",
    "boj": "BOJ",
    "bank of japan": "BOJ",
    "boc": "BOC",
    "bank of canada": "BOC",
    "rba": "RBA",
    "reserve bank of australia": "RBA",
    "rbnz": "RBNZ",
    "reserve bank of new zealand": "RBNZ",
    "riksbank": "RIKSBANK",
    "sveriges riksbank": "RIKSBANK",
    "swedish central bank": "RIKSBANK",
    "bis": "BIS",
    "bank for international settlements": "BIS",
    "imf": "IMF",
    "international monetary fund": "IMF",
    "eurostat": "EUROSTAT",
    "estat": "EUROSTAT",
    "bls": "BLS",
    "bureau of labor statistics": "BLS",
    "bea": "BEA",
    "bureau of economic analysis": "BEA",
}

_NEWS_SOURCE_ALIASES: dict[str, str] = {
    "reuters": "REUTERS",
    "reuters.com": "REUTERS",
    "ft": "FT",
    "financial times": "FT",
    "ft.com": "FT",
    "bloomberg": "BLOOMBERG",
    "bloomberg.com": "BLOOMBERG",
    "wsj": "WSJ",
    "wall street journal": "WSJ",
    "wsj.com": "WSJ",
    "cnbc": "CNBC",
    "cnbc.com": "CNBC",
    "marketwatch": "MARKETWATCH",
    "marketwatch.com": "MARKETWATCH",
    "swissinfo": "SWISSINFO",
    "swissinfo.ch": "SWISSINFO",
    "fxstreet": "FXSTREET",
    "fxstreet.com": "FXSTREET",
    "forexlive": "FOREXLIVE",
    "forexlive.com": "FOREXLIVE",
    "investing": "INVESTING",
    "investing.com": "INVESTING",
    "ap": "AP",
    "ap news": "AP",
    "associated press": "AP",
    "apnews.com": "AP",
    "bbc": "BBC",
    "bbc news": "BBC",
    "bbc.com": "BBC",
    "economist": "ECONOMIST",
    "the economist": "ECONOMIST",
    "economist.com": "ECONOMIST",
}

_DOC_TYPE_ALIASES: dict[str, str] = {
    "monetary_policy_statement": "monetary_policy_statement",
    "fomc_statement": "monetary_policy_statement",
    "monetary_policy_decisions": "monetary_policy_statement",
    "monetary_policy_assessment": "monetary_policy_statement",
    "monetary_policy_summary": "monetary_policy_statement",
    "decision": "monetary_policy_statement",
    "decisions": "monetary_policy_statement",
    "statement": "monetary_policy_statement",
    "policy_statement": "monetary_policy_statement",
    "press_release": "press_release",
    "press": "press_release",
    "release": "press_release",
    "speech": "speech",
    "speeches": "speech",
    "remarks": "speech",
    "minutes": "minutes",
    "statistical_release": "statistical_release",
    "macro_release": "statistical_release",
    "statistics": "statistical_release",
    "research_bulletin": "research_bulletin",
    "bulletin": "research_bulletin",
    "financial_news": "financial_news",
    "news": "financial_news",
}


def normalize_institution(value: str | None) -> str | None:
    """Resolve an institution code or common alias (`'Fed'` -> `'FOMC'`, `'BoJ'` -> `'BOJ'`)."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() in {"all", "none", "*"}:
        return None
    upper = cleaned.upper()
    if upper in INSTITUTIONS:
        return upper
    return _INSTITUTION_ALIASES.get(cleaned.lower())


def resolve_institution(value: str) -> InstitutionSpec:
    """Return the `InstitutionSpec` for a code/alias or raise `DisallowedSourceError`."""
    code = normalize_institution(value)
    if code is None or code not in INSTITUTIONS:
        raise DisallowedSourceError(
            f"unknown or unapproved institution {value!r}; allowed: {sorted(INSTITUTIONS)}"
        )
    return INSTITUTIONS[code]


def normalize_news_source(value: str | None) -> str | None:
    """Resolve a curated financial news publisher code or alias (`'ft.com'` -> `'FT'`)."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() in {"all", "none", "*"}:
        return None
    upper = cleaned.upper()
    if upper in NEWS_SOURCES:
        return upper
    return _NEWS_SOURCE_ALIASES.get(cleaned.lower())


def resolve_news_source(value: str) -> NewsSourceSpec:
    """Return the `NewsSourceSpec` for a code/alias or raise `DisallowedSourceError`."""
    code = normalize_news_source(value)
    if code is None or code not in NEWS_SOURCES:
        raise DisallowedSourceError(
            f"unknown or unapproved news source {value!r}; allowed: {sorted(NEWS_SOURCES)}"
        )
    return NEWS_SOURCES[code]


def normalize_doc_type(value: str | None) -> str | None:
    """Canonicalize document-type names; returns `None` for `'none'`/`'all'`/`None`."""
    if value is None:
        return None
    cleaned = value.strip().lower().replace("-", "_").replace(" ", "_")
    if not cleaned or cleaned in {"none", "all", "*"}:
        return None
    return _DOC_TYPE_ALIASES.get(cleaned, cleaned)


def domain_matches(host: str, allowed: str) -> bool:
    """Return True iff `host` equals `allowed` or is a strict subdomain of `allowed`."""
    clean_host = host.strip().lower().removeprefix("www.").rstrip(".")
    clean_allowed = allowed.strip().lower().removeprefix("www.").rstrip(".")
    if not clean_host or not clean_allowed:
        return False
    return clean_host == clean_allowed or clean_host.endswith("." + clean_allowed)


_domain_matches = domain_matches


def canonicalize_url(url: str, *, strip_www: bool = False) -> str:
    """Normalize an HTTP(S) URL by collapsing path slashes, sorting query params, and stripping tracking keys/fragments."""
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower()
    if strip_www:
        host = host.removeprefix("www.")
    port_suffix = f":{parsed.port}" if parsed.port and parsed.port not in (80, 443) else ""
    path = re.sub(r"/+", "/", parsed.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS and not k.lower().startswith("utm_")
    ]
    kept_params.sort()
    query = urlencode(kept_params)
    return urlunparse((scheme, f"{host}{port_suffix}", path, "", query, ""))


def canonical_url_key(url: str) -> str:
    """Deduplication key folding `www.` prefixes, trailing slashes, fragments, and tracking params."""
    canon = canonicalize_url(url, strip_www=True)
    parsed = urlparse(canon)
    host = (parsed.hostname or "").lower()
    path = parsed.path or "/"
    return f"{host}{path}?{parsed.query}" if parsed.query else f"{host}{path}"


def infer_institution_from_url(url: str) -> InstitutionSpec | None:
    """Identify the allow-listed `InstitutionSpec` owning `url`, or `None` if unapproved."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return None
    host = extract_domain(url)
    for spec in INSTITUTIONS.values():
        if any(_domain_matches(host, dom) for dom in spec.allowed_domains):
            return spec
    return None


def infer_news_source_from_url(url: str) -> NewsSourceSpec | None:
    """Identify the allow-listed `NewsSourceSpec` owning `url`, or `None` if unapproved."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return None
    host = extract_domain(url)
    for spec in NEWS_SOURCES.values():
        if any(_domain_matches(host, dom) for dom in spec.allowed_domains):
            return spec
    return None


def is_allowed_url(url: str, *, institution: str | None = None) -> bool:
    """Return True iff `url` uses HTTPS and belongs to an allow-listed OFFICIAL domain."""
    spec = infer_institution_from_url(url)
    if spec is None:
        return False
    if institution is not None:
        expected = resolve_institution(institution)
        host = extract_domain(url)
        return any(_domain_matches(host, dom) for dom in expected.allowed_domains)
    return True


def is_allowed_news_url(url: str, *, source: str | None = None) -> bool:
    """Return True iff `url` uses HTTPS and belongs to an allow-listed NEWS domain."""
    spec = infer_news_source_from_url(url)
    if spec is None:
        return False
    if source is not None:
        expected = resolve_news_source(source)
        host = extract_domain(url)
        return any(_domain_matches(host, dom) for dom in expected.allowed_domains)
    return True


def validate_official_url(url: str, *, institution: str | None = None) -> InstitutionSpec:
    """Validate `url` strictly against the Tier-1 official institutional allowlist."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        raise DisallowedSourceError(f"official URLs must use https://, got {url!r}")
    spec = infer_institution_from_url(url)
    if spec is None:
        raise DisallowedSourceError(
            f"domain {extract_domain(url)!r} is not in official allowlist {sorted(ALLOWLIST_DOMAINS)}"
        )
    if institution is not None:
        expected = resolve_institution(institution)
        host = extract_domain(url)
        if not any(_domain_matches(host, dom) for dom in expected.allowed_domains):
            raise DisallowedSourceError(
                f"URL {url!r} (domain {host!r}) does not match institution {expected.code!r}"
            )
        return expected
    return spec


def validate_news_url(url: str, *, source: str | None = None) -> NewsSourceSpec:
    """Validate `url` strictly against the Tier-2 curated financial news allowlist."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        raise DisallowedSourceError(f"news URLs must use https://, got {url!r}")
    spec = infer_news_source_from_url(url)
    if spec is None:
        raise DisallowedSourceError(
            f"domain {extract_domain(url)!r} is not in news allowlist {sorted(NEWS_ALLOWLIST_DOMAINS)}"
        )
    if source is not None:
        expected = resolve_news_source(source)
        host = extract_domain(url)
        if not any(_domain_matches(host, dom) for dom in expected.allowed_domains):
            raise DisallowedSourceError(
                f"URL {url!r} (domain {host!r}) does not match news source {expected.code!r}"
            )
        return expected
    return spec


def validate_source_url(url: str, *, allow_news: bool = False) -> InstitutionSpec | NewsSourceSpec:
    """Validate `url` against official domains, and optionally Tier-2 news domains."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        raise DisallowedSourceError(f"source URLs must use https://, got {url!r}")
    inst_spec = infer_institution_from_url(url)
    if inst_spec is not None:
        return inst_spec
    if allow_news:
        news_spec = infer_news_source_from_url(url)
        if news_spec is not None:
            return news_spec
    raise DisallowedSourceError(
        f"domain {extract_domain(url)!r} is not in allowed domains (allow_news={allow_news})"
    )


def stamp_published_at(institution: str, published: date | datetime | str) -> str:
    """Return a timezone-aware ISO-8601 publication timestamp using institution rules."""
    spec = resolve_institution(institution)
    if isinstance(published, datetime):
        if published.tzinfo is None:
            dt = published.replace(tzinfo=ZoneInfo(spec.timezone))
        else:
            dt = published
        return dt.replace(microsecond=0).isoformat()
    if isinstance(published, date):
        hour, minute = (int(x) for x in spec.default_pub_time.split(":"))
        dt = datetime(
            published.year,
            published.month,
            published.day,
            hour,
            minute,
            tzinfo=ZoneInfo(spec.timezone),
        )
        return dt.isoformat()
    if isinstance(published, str):
        text = published.strip()
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            return stamp_published_at(spec.code, date.fromisoformat(text))
        return parse_aware_datetime(text).replace(microsecond=0).isoformat()
    raise TypeError(f"unsupported published value: {published!r}")
