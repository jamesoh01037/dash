"""
Sheetly Mobile — On-Demand Domain Enrichment Cache (v2.0)

Resolves unknown corporate email domains (e.g. 'linear.app', 'acme-robotics.ai')
by fetching homepage metadata ONCE, extracting Organization name (JSON-LD -> og:site_name -> <title>),
and caching the result in SQLite for 180 days (zero PII stored).

Security:
  - Strict SSRF guard: blocks localhost, private/link-local/reserved IPs via DNS resolution check
  - 3s HTTP timeout and 64KB max body read
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import sqlite3
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

DEFAULT_TTL_DAYS = 180
MAX_BODY_BYTES = 65_536
HTTP_TIMEOUT_SEC = 3.0

DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?(?:\.[a-z0-9\-]{1,63})+$")
PARKED_PATTERNS = re.compile(
    r"(domain\s+for\s+sale|buy\s+this\s+domain|parked\s+free|sedo|hugedomains|godaddy\s+parked|coming\s+soon|under\s+construction|404\s+not\s+found|403\s+forbidden)",
    re.IGNORECASE,
)
GENERIC_TITLES = {"home", "homepage", "welcome", "index", "main", "login", "sign in", "untitled"}
TITLE_SPLIT_RE = re.compile(r"\s*(?:\||—|–|·|•|\s-\s|:\s)\s*")


class _HeadMetadataParser(HTMLParser):
    """Lightweight HTML parser extracting <title>, og:site_name, application-name, and JSON-LD."""

    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.in_jsonld = False
        self._buf: list[str] = []
        self.title: str | None = None
        self.og_site_name: str | None = None
        self.app_name: str | None = None
        self.json_ld_blocks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        if t == "title":
            self.in_title = True
            self._buf = []
        elif t == "meta":
            prop = attr_map.get("property", "").lower()
            name = attr_map.get("name", "").lower()
            content = attr_map.get("content", "").strip()
            if content:
                if prop == "og:site_name" and not self.og_site_name:
                    self.og_site_name = content
                elif name == "application-name" and not self.app_name:
                    self.app_name = content
        elif t == "script" and attr_map.get("type", "").lower() == "application/ld+json":
            self.in_jsonld = True
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self.in_title or self.in_jsonld:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title" and self.in_title:
            self.in_title = False
            text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if text and not self.title:
                self.title = text
        elif t == "script" and self.in_jsonld:
            self.in_jsonld = False
            block = "".join(self._buf).strip()
            if block:
                self.json_ld_blocks.append(block)


def _format_postal_address(addr: Any) -> str | None:
    if isinstance(addr, str):
        s = re.sub(r"\s+", " ", addr).strip()
        return s if 4 <= len(s) <= 200 else None
    if isinstance(addr, list) and addr:
        return _format_postal_address(addr[0])
    if isinstance(addr, dict):
        parts = []
        for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry"):
            v = addr.get(k)
            if isinstance(v, dict):
                v = v.get("name")
            if isinstance(v, str) and v.strip():
                parts.append(v.strip())
        joined = ", ".join(parts)
        return joined if 4 <= len(joined) <= 200 else None
    return None


def _extract_org_info_from_jsonld(blocks: list[str]) -> tuple[str | None, str | None]:
    target_types = {"organization", "corporation", "localbusiness", "educationalorganization", "governmentorganization"}

    def _walk(node: Any) -> tuple[str | None, str | None]:
        if isinstance(node, list):
            for item in node:
                name, addr = _walk(item)
                if name or addr:
                    return name, addr
        elif isinstance(node, dict):
            ntype = node.get("@type", "")
            types = [t.lower() for t in (ntype if isinstance(ntype, list) else [ntype]) if isinstance(t, str)]
            if any(t in target_types for t in types):
                raw_name = node.get("name")
                name = raw_name.strip() if isinstance(raw_name, str) and 1 < len(raw_name.strip()) <= 80 else None
                addr = _format_postal_address(node.get("address"))
                if name or addr:
                    return name, addr
            if "@graph" in node:
                return _walk(node["@graph"])
            if "publisher" in node:
                return _walk(node["publisher"])
        return None, None

    for raw in blocks:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        name, addr = _walk(data)
        if name or addr:
            return name, addr
    return None, None


def _clean_brand_from_title(title: str | None) -> str | None:
    if not title:
        return None
    parts = [p.strip() for p in TITLE_SPLIT_RE.split(title) if p.strip()]
    for part in parts:
        if part.lower() in GENERIC_TITLES:
            continue
        if 2 <= len(part) <= 50:
            return part
    return parts[0][:50] if parts else None


def parse_html_metadata(html: str) -> dict[str, Any]:
    """Extract structured company signals from raw HTML string."""
    parser = _HeadMetadataParser()
    try:
        parser.feed(html)
    except Exception:
        pass

    json_ld_name, hq_address = _extract_org_info_from_jsonld(parser.json_ld_blocks)
    og_name = parser.og_site_name or parser.app_name
    http_title = parser.title

    # Detect parked / dead / error pages
    if http_title and PARKED_PATTERNS.search(http_title):
        return {
            "resolved_name": None,
            "hq_address": None,
            "classification": "parked_or_dead",
            "http_title": http_title,
            "og_site_name": og_name,
            "json_ld_org_name": json_ld_name,
            "confidence": 0.90,
        }

    # Priority: JSON-LD Organization.name > og:site_name > cleaned <title>
    if json_ld_name:
        resolved, conf = json_ld_name, 0.93
    elif og_name and og_name.lower() not in GENERIC_TITLES:
        resolved, conf = og_name, 0.89
    else:
        resolved = _clean_brand_from_title(http_title)
        conf = 0.78 if resolved else 0.0

    return {
        "resolved_name": resolved,
        "hq_address": hq_address,
        "classification": "corporate" if resolved else "unknown",
        "http_title": http_title,
        "og_site_name": og_name,
        "json_ld_org_name": json_ld_name,
        "confidence": conf,
    }


def is_safe_public_domain(domain: str) -> bool:
    """SSRF protection: verify domain syntax and ensure DNS resolves only to global public IPs."""
    d = domain.strip().lower()
    if not DOMAIN_RE.match(d) or d in ("localhost", "localhost.localdomain"):
        return False
    # Reject raw IP addresses
    try:
        ipaddress.ip_address(d)
        return False
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(d, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if not ip_obj.is_global:
                return False
        except ValueError:
            return False
    return True


def default_http_fetcher(domain: str) -> str | None:
    """Safely fetch up to 64KB of https://<domain> HTML head."""
    if not is_safe_public_domain(domain):
        return None
    url = f"https://{domain}/"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SheetlyMobileBot/2.0 (+https://sheetly.app/bot; contact-normalization)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "html" not in ctype and "xml" not in ctype:
                return None
            raw_bytes = resp.read(MAX_BODY_BYTES)
            return raw_bytes.decode("utf-8", errors="ignore")
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


class DomainEnrichmentCache:
    """SQLite-backed On-Demand Domain Enrichment Cache (mirrors PostgreSQL schema v2.0)."""

    def __init__(
        self,
        db_path: Path,
        ttl_days: int = DEFAULT_TTL_DAYS,
        fetcher: Any = None,
    ) -> None:
        self.db_path = db_path
        self.ttl_days = ttl_days
        self.fetcher = fetcher or default_http_fetcher
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS domain_enrichment_cache (
                    domain              TEXT PRIMARY KEY,
                    resolved_name       TEXT,
                    hq_address          TEXT,
                    classification      TEXT NOT NULL DEFAULT 'unknown',
                    http_title          TEXT,
                    og_site_name        TEXT,
                    json_ld_org_name    TEXT,
                    enrichment_source   TEXT NOT NULL DEFAULT 'homepage_meta',
                    confidence          REAL NOT NULL DEFAULT 0.0,
                    hit_count           INTEGER NOT NULL DEFAULT 1,
                    last_checked_at     TEXT NOT NULL,
                    ttl_expires_at      TEXT NOT NULL
                )
                """
            )
            # Safe migration for existing SQLite caches created before hq_address was added
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(domain_enrichment_cache)").fetchall()}
            if "hq_address" not in cols:
                conn.execute("ALTER TABLE domain_enrichment_cache ADD COLUMN hq_address TEXT")

    def get(self, domain: str) -> dict[str, Any] | None:
        d = domain.strip().lower()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM domain_enrichment_cache WHERE domain = ? AND ttl_expires_at > ?",
                (d, now_iso),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE domain_enrichment_cache SET hit_count = hit_count + 1 WHERE domain = ?",
                (d,),
            )
            result = dict(row)
            result["hit_count"] = int(result["hit_count"]) + 1
            return result

    def upsert(self, domain: str, record: dict[str, Any], ttl_days: int | None = None) -> dict[str, Any]:
        d = domain.strip().lower()
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=ttl_days or self.ttl_days)
        now_iso = now.isoformat()
        exp_iso = expires.isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO domain_enrichment_cache (
                    domain, resolved_name, hq_address, classification, http_title, og_site_name,
                    json_ld_org_name, enrichment_source, confidence, hit_count,
                    last_checked_at, ttl_expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(domain) DO UPDATE SET
                    resolved_name = excluded.resolved_name,
                    hq_address = COALESCE(excluded.hq_address, domain_enrichment_cache.hq_address),
                    classification = excluded.classification,
                    http_title = excluded.http_title,
                    og_site_name = excluded.og_site_name,
                    json_ld_org_name = excluded.json_ld_org_name,
                    enrichment_source = excluded.enrichment_source,
                    confidence = excluded.confidence,
                    hit_count = domain_enrichment_cache.hit_count + 1,
                    last_checked_at = excluded.last_checked_at,
                    ttl_expires_at = excluded.ttl_expires_at
                """,
                (
                    d,
                    record.get("resolved_name"),
                    record.get("hq_address"),
                    record.get("classification", "unknown"),
                    record.get("http_title"),
                    record.get("og_site_name"),
                    record.get("json_ld_org_name"),
                    record.get("enrichment_source", "homepage_meta"),
                    float(record.get("confidence", 0.0)),
                    now_iso,
                    exp_iso,
                ),
            )
            row = conn.execute("SELECT * FROM domain_enrichment_cache WHERE domain = ?", (d,)).fetchone()
            return dict(row)

    def resolve_one(self, domain: str, allow_network: bool = True) -> dict[str, Any] | None:
        d = domain.strip().lower()
        if not d or not DOMAIN_RE.match(d):
            return None

        cached = self.get(d)
        if cached is not None:
            return cached

        if not allow_network:
            return None

        html = self.fetcher(d)
        if not html:
            # Short 7-day negative cache so we don't hammer unreachable domains
            return self.upsert(
                d,
                {
                    "resolved_name": None,
                    "classification": "unknown",
                    "enrichment_source": "homepage_meta",
                    "confidence": 0.0,
                },
                ttl_days=7,
            )

        parsed = parse_html_metadata(html)
        parsed["enrichment_source"] = "homepage_meta"
        return self.upsert(d, parsed)

    def resolve_batch(
        self,
        domains: list[str],
        allow_network: bool = True,
        max_workers: int = 6,
    ) -> dict[str, dict[str, Any]]:
        """Deduplicate and resolve a batch of unknown corporate domains concurrently."""
        unique_domains = list(dict.fromkeys(d.strip().lower() for d in domains if d and DOMAIN_RE.match(d.strip().lower())))
        results: dict[str, dict[str, Any]] = {}
        misses: list[str] = []

        # 1. Fast SQLite cache lookup first
        for d in unique_domains:
            hit = self.get(d)
            if hit is not None:
                results[d] = hit
            else:
                misses.append(d)

        if not misses or not allow_network:
            return results

        # 2. Fetch uncached domains in parallel
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {pool.submit(self.resolve_one, d, True): d for d in misses}
            for fut in as_completed(futs):
                d = futs[fut]
                try:
                    rec = fut.result()
                    if rec:
                        results[d] = rec
                except Exception:
                    continue

        return results

    def get_promotion_candidates(self, min_hits: int = 5, min_confidence: float = 0.88) -> list[dict[str, Any]]:
        """Return high-hit, high-confidence cached domains ready to promote to core companies DB."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM domain_enrichment_cache
                WHERE classification = 'corporate'
                  AND resolved_name IS NOT NULL
                  AND hit_count >= ?
                  AND confidence >= ?
                ORDER BY hit_count DESC, confidence DESC
                """,
                (min_hits, min_confidence),
            ).fetchall()
            return [dict(r) for r in rows]
