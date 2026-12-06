#!/usr/bin/env python3
"""
Sheetly Mobile — Global Reference Data Ingestion Script (v2.0)

Zero external dependencies (Python 3.9+ stdlib only).
Converts downloaded open datasets into Sheetly Global v2.0 normalized JSON files:
  1. Wikidata SPARQL JSON -> global_companies_wikidata.json
  2. O*NET TSV (Occupation Data.txt + Alternate Titles.txt) -> global_titles_onet.json
  3. Free Email Domains TXT -> free_email_domains.json

Usage examples:
  python3 scripts/ingest_global_sources.py --wikidata data/raw/wikidata_companies.json
  python3 scripts/ingest_global_sources.py --onet-occ "data/raw/Occupation Data.txt" --onet-alt "data/raw/Alternate Titles.txt"
  python3 scripts/ingest_global_sources.py --free-domains data/raw/free_email_domains.txt
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "generated"

LEGAL_SUFFIX_RE = re.compile(
    r"\b(inc\.?|llc|corp\.?|corporation|ltd\.?|limited|plc|gmbh|ag|s\.a\.?|s\.r\.l\.?|b\.v\.?|pty\.?\s*ltd\.?|co\.?,?\s*ltd\.?|k\.k\.?)\s*$",
    re.IGNORECASE,
)

# High-value O*NET SOC 2-digit major groups for business/contact normalization:
# 11 Management, 13 Business/Finance, 15 Computer/Math, 17 Architecture/Eng,
# 19 Science, 21 Community/Social, 23 Legal, 25 Education, 27 Arts/Media,
# 29 Healthcare, 41 Sales, 43 Office/Admin
DEFAULT_ONET_SOC_PREFIXES = ("11-", "13-", "15-", "17-", "19-", "21-", "23-", "25-", "27-", "29-", "41-", "43-")


def extract_root_domain(url: str) -> str | None:
    if not url:
        return None
    u = url.strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        host = (urlparse(u).hostname or "").lower()
    except ValueError:
        return None
    if host.startswith("www."):
        host = host[4:]
    return host if "." in host else None


def slugify_id(prefix: str, text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return f"{prefix}_{slug[:48]}" if slug else f"{prefix}_unknown"


def clean_company_name(name: str) -> str:
    cleaned = re.sub(r"^\s*(\(주\)|㈜|주식회사)\s*", "", name.strip())
    cleaned = re.sub(r"\s*(\(주\)|㈜|주식회사)\s*$", "", cleaned)
    cleaned = LEGAL_SUFFIX_RE.sub("", cleaned).strip(" ,.-")
    return cleaned or name.strip()


def ingest_wikidata(input_path: Path, out_dir: Path) -> Path:
    """Parse Wikidata SPARQL JSON output into Sheetly Global v2.0 company records."""
    raw = json.loads(input_path.read_text(encoding="utf-8"))
    bindings = raw.get("results", {}).get("bindings", [])

    companies = []
    seen_qids = set()

    for row in bindings:
        item_uri = row.get("item", {}).get("value", "")
        qid = item_uri.rsplit("/", 1)[-1] if "/" in item_uri else item_uri
        if not qid or qid in seen_qids:
            continue
        seen_qids.add(qid)

        name_en = row.get("itemLabelEn", {}).get("value", "").strip()
        if not name_en:
            continue

        domain = extract_root_domain(row.get("website", {}).get("value", ""))
        country = row.get("countryCode", {}).get("value", "US").upper()[:2]
        lei = row.get("lei", {}).get("value", "").strip() or None

        localizations = {"en": clean_company_name(name_en)}
        for lang_key, col in (("ko", "itemLabelKo"), ("ja", "itemLabelJa")):
            val = row.get(col, {}).get("value", "").strip()
            if val:
                localizations[lang_key] = clean_company_name(val)

        aliases = set()
        ambiguous_aliases = set()
        for col in ("aliasesEn", "aliasesKo"):
            raw_alt = row.get(col, {}).get("value", "")
            for tok in (t.strip() for t in raw_alt.split("|") if t.strip()):
                if tok.lower() == localizations["en"].lower():
                    continue
                if len(tok) <= 2:
                    ambiguous_aliases.add(tok)
                else:
                    aliases.add(tok)

        record = {
            "id": slugify_id("cmp_wd", f"{qid}_{localizations['en']}"),
            "canonical_name": localizations["en"],
            "canonical_name_en": localizations["en"],
            "localizations": localizations,
            "wikidata_qid": qid,
            "lei_code": lei,
            "category": "tech_global",
            "country_code": country,
            "source_tier": 2,
            "aliases": sorted(aliases),
            "ambiguous_aliases": sorted(ambiguous_aliases),
            "email_domains": [domain] if domain else [],
        }
        companies.append(record)

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "global_companies_wikidata.json"
    payload = {
        "schema_version": "2.0.0",
        "pack_id": "global_wikidata",
        "count": len(companies),
        "companies": companies,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[Wikidata] Wrote {len(companies)} companies -> {out_path}")
    return out_path


def ingest_onet(occ_path: Path, alt_path: Path | None, out_dir: Path, include_all: bool = False) -> Path:
    """Parse O*NET Occupation Data.txt + Alternate Titles.txt into Sheetly Global v2.0 job titles."""
    titles_by_soc: dict[str, dict] = {}

    with occ_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            soc = (row.get("O*NET-SOC Code") or "").strip()
            title = (row.get("Title") or "").strip()
            if not soc or not title:
                continue
            if not include_all and not soc.startswith(DEFAULT_ONET_SOC_PREFIXES):
                continue
            titles_by_soc[soc] = {
                "id": slugify_id("ttl_onet", f"{soc}_{title}"),
                "canonical_title": title,
                "canonical_title_en": title,
                "onet_soc_code": soc,
                "category": "role",
                "seniority_level": 4,
                "aliases": set(),
                "ambiguous_aliases": set(),
            }

    if alt_path and alt_path.exists():
        with alt_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, delimiter="\t")
            for row in reader:
                soc = (row.get("O*NET-SOC Code") or "").strip()
                if soc not in titles_by_soc:
                    continue
                for col in ("Alternate Title", "Short Title"):
                    val = (row.get(col) or "").strip()
                    if not val or val.lower() in ("n/a", titles_by_soc[soc]["canonical_title"].lower()):
                        continue
                    if len(val) <= 2:
                        titles_by_soc[soc]["ambiguous_aliases"].add(val)
                    else:
                        titles_by_soc[soc]["aliases"].add(val)

    output_titles = []
    total_aliases = 0
    for rec in titles_by_soc.values():
        rec["aliases"] = sorted(rec["aliases"])
        rec["ambiguous_aliases"] = sorted(rec["ambiguous_aliases"])
        total_aliases += len(rec["aliases"])
        output_titles.append(rec)

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "global_titles_onet.json"
    payload = {
        "schema_version": "2.0.0",
        "pack_id": "global_onet_en",
        "count": len(output_titles),
        "total_aliases": total_aliases,
        "job_titles": output_titles,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[O*NET] Wrote {len(output_titles)} titles ({total_aliases} aliases) -> {out_path}")
    return out_path


def ingest_free_email_domains(input_path: Path, out_dir: Path) -> Path:
    """Parse newline-delimited free email domains list into normalized JSON."""
    domains = sorted(
        {
            line.strip().lower()
            for line in input_path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#") and "." in line
        }
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "free_email_domains.json"
    payload = {
        "schema_version": "2.0.0",
        "count": len(domains),
        "domains": domains,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[Free Email Domains] Wrote {len(domains)} domains -> {out_path}")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Sheetly Mobile Global Open Data Ingester (v2.0)")
    parser.add_argument("--wikidata", type=Path, help="Path to Wikidata SPARQL JSON result")
    parser.add_argument("--onet-occ", type=Path, help="Path to O*NET 'Occupation Data.txt'")
    parser.add_argument("--onet-alt", type=Path, help="Path to O*NET 'Alternate Titles.txt'")
    parser.add_argument("--onet-all", action="store_true", help="Include all O*NET SOC groups (not just business/professional)")
    parser.add_argument("--free-domains", type=Path, help="Path to newline-delimited free email domains list")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR, help="Output directory for generated JSON")
    args = parser.parse_args()

    ran = False
    if args.wikidata:
        ingest_wikidata(args.wikidata, args.out_dir)
        ran = True
    if args.onet_occ:
        ingest_onet(args.onet_occ, args.onet_alt, args.out_dir, include_all=args.onet_all)
        ran = True
    if args.free_domains:
        ingest_free_email_domains(args.free_domains, args.out_dir)
        ran = True

    if not ran:
        parser.print_help()


if __name__ == "__main__":
    main()
