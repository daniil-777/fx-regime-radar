"""Allow-listed official institutional & statistical publishers (`fxradar.docs.sources`).

Only primary official institutions and statistical agencies may enter the document store:
* Central banks: FOMC / Federal Reserve, ECB, SNB, Bank of England (BoE)
* Multilateral monetary & financial bodies: BIS, IMF
* Official macro statistical agencies: Eurostat, US BLS, US BEA

Third-party mirrors, commercial news aggregators, unencrypted HTTP links, and non-allowlisted
domains are rejected before any network request or persistence step.
"""

from __future__ import annotations

from datetime import date, datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from fxradar.docs.schema import InstitutionSpec, extract_domain, parse_aware_datetime


class DisallowedSourceError(ValueError):
    """Raised when a URL or publisher falls outside the official institutional allowlist."""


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

CENTRAL_BANKS: tuple[str, ...] = ("FOMC", "ECB", "SNB", "BOE")

ALLOWLIST_DOMAINS: frozenset[str] = frozenset(
    dom for spec in INSTITUTIONS.values() for dom in spec.allowed_domains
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
}


def normalize_institution(value: str | None) -> str | None:
    """Resolve an institution code or common alias (`'Fed'` -> `'FOMC'`, `'BoE'` -> `'BOE'`)."""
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


def normalize_doc_type(value: str | None) -> str | None:
    """Canonicalize document-type names; returns `None` for `'none'`/`'all'`/`None`."""
    if value is None:
        return None
    cleaned = value.strip().lower().replace("-", "_").replace(" ", "_")
    if not cleaned or cleaned in {"none", "all", "*"}:
        return None
    return _DOC_TYPE_ALIASES.get(cleaned, cleaned)


def _domain_matches(host: str, allowed: str) -> bool:
    return host == allowed or host.endswith("." + allowed)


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


def is_allowed_url(url: str, *, institution: str | None = None) -> bool:
    """Return True iff `url` uses HTTPS and belongs to an allow-listed official domain."""
    spec = infer_institution_from_url(url)
    if spec is None:
        return False
    if institution is not None:
        expected = resolve_institution(institution)
        host = extract_domain(url)
        return any(_domain_matches(host, dom) for dom in expected.allowed_domains)
    return True


def validate_official_url(url: str, *, institution: str | None = None) -> InstitutionSpec:
    """Validate `url` against the HTTPS official allowlist and return its `InstitutionSpec`."""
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
