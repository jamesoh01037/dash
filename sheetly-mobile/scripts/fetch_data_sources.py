#!/usr/bin/env python3
"""
Sheetly Mobile — Unified Global & Regional Data Source Fetcher & Importer (v2.4)

Zero external dependencies (Python 3.9+ stdlib only).

1) Direct Online Fetchers (run on a machine with internet access):
   - wikidata            : Wikidata SPARQL (global public companies, multilingual labels, aliases, domains, LEI)
   - free-email-domains  : Open-source free personal & disposable email domains (~4,500+)
   - sec-edgar           : US SEC EDGAR listed companies (company_tickers.json)
   - onet                : US Dept. of Labor O*NET Occupation Data + 56,000+ Alternate Titles
   - kr-dart             : Korea FSS DART corpCode.xml (requires DART_API_KEY env var)

2) Streaming Bulk CSV Importers (for large free portal downloads):
   - --kr-nps-csv        : Korea NPS Workplaces CSV (data.go.kr; filters active + >=5 employees)
   - --gleif-csv         : GLEIF Global LEI Golden Copy CSV (2.5M+ active global legal entities)
   - --uk-ch-csv         : UK Companies House BasicCompanyData CSV (active companies)
   - --jp-nta-csv        : Japan NTA Corporate Number CSV (houjin-bangou.nta.go.jp)
   - --sg-acra-csv       : Singapore ACRA Registered Entities CSV (data.gov.sg)
   - --fr-sirene-csv     : France INSEE SIRENE StockUniteLegale CSV (data.gouv.fr)
   - --esco-csv          : EU ESCO occupations_<lang>.csv (28-language job titles)
   - --kr-mois-csv       : Korea MOIS Public Position/Rank Code CSV (code.go.kr)
   - --kr-keis-csv       : Korea KEIS Occupation/Job Title CSV (keis.or.kr)

Examples:
  # Fetch all zero-key online sources at once
  python3 sheetly-mobile/scripts/fetch_data_sources.py --fetch wikidata free-email-domains sec-edgar onet

  # Import downloaded Korea NPS CSV (filters active & >= 5 employees)
  python3 sheetly-mobile/scripts/fetch_data_sources.py --kr-nps-csv sheetly-mobile/data/raw/nps_workplaces.csv --min-employees 5
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
RAW_DIR = ROOT / "data" / "raw"
GEN_DIR = ROOT / "data" / "generated"

sys.path.insert(0, str(SCRIPTS_DIR))
from ingest_global_sources import (
    clean_company_name,
    ingest_free_email_domains,
    ingest_onet,
    ingest_wikidata,
    slugify_id,
)

USER_AGENT = "SheetlyMobileDataBot/2.4 (https://sheetly.app; contact@sheetly.app)"

WIKIDATA_SPARQL_TEMPLATE = """
SELECT ?item ?itemLabelEn ?itemLabelKo ?itemLabelJa ?website ?countryCode ?lei
       (GROUP_CONCAT(DISTINCT ?altEn; separator="|") AS ?aliasesEn)
       (GROUP_CONCAT(DISTINCT ?altKo; separator="|") AS ?aliasesKo)
WHERE {{
  ?item wdt:P31/wdt:P279* wd:Q891723 .
  ?item wdt:P856 ?website .
  OPTIONAL {{ ?item wdt:P17 ?country . ?country wdt:P297 ?countryCode . }}
  OPTIONAL {{ ?item wdt:P1278 ?lei . }}
  OPTIONAL {{ ?item rdfs:label ?itemLabelEn . FILTER(LANG(?itemLabelEn) = "en") }}
  OPTIONAL {{ ?item rdfs:label ?itemLabelKo . FILTER(LANG(?itemLabelKo) = "ko") }}
  OPTIONAL {{ ?item rdfs:label ?itemLabelJa . FILTER(LANG(?itemLabelJa) = "ja") }}
  OPTIONAL {{ ?item skos:altLabel ?altEn . FILTER(LANG(?altEn) = "en") }}
  OPTIONAL {{ ?item skos:altLabel ?altKo . FILTER(LANG(?altKo) = "ko") }}
}}
GROUP BY ?item ?itemLabelEn ?itemLabelKo ?itemLabelJa ?website ?countryCode ?lei
LIMIT {limit}
"""

FREE_EMAIL_DOMAIN_URLS = [
    "https://gist.githubusercontent.com/tbrianjones/5992856/raw/free_email_provider_domains.txt",
    "https://raw.githubusercontent.com/disposable-email-domains/disposable-email-domains/main/disposable_email_blocklist.conf",
]

DEFAULT_ONET_ZIP_URL = "https://www.onetcenter.org/dl_files/database/db_29_1_text.zip"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
DART_CORPCODE_URL = "https://opendart.fss.or.kr/api/corpCode.xml?crtfc_key={api_key}"

JP_CORP_AFFIX_RE = re.compile(r"(株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|公益財団法人)")
SG_CORP_AFFIX_RE = re.compile(r"\b(pte\.?\s*ltd\.?|private\s+limited|limited|ltd\.?|llp)\s*$", re.IGNORECASE)
FR_CORP_AFFIX_RE = re.compile(r"\b(s\.a\.s\.u\.?|sasu|s\.a\.s\.?|sas|s\.a\.r\.l\.?|sarl|eurl|s\.a\.?|snc|sci)\s*$", re.IGNORECASE)


def _http_get(url: str, accept: str = "*/*", timeout: int = 60) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# ============================================================================
# 1. DIRECT ONLINE FETCHERS
# ============================================================================


def fetch_wikidata(raw_dir: Path, gen_dir: Path, limit: int = 2000) -> Path:
    print(f"[Wikidata] Querying SPARQL endpoint (limit={limit})...")
    sparql = WIKIDATA_SPARQL_TEMPLATE.format(limit=limit)
    url = "https://query.wikidata.org/sparql?query=" + urllib.parse.quote(sparql)
    data = _http_get(url, accept="application/sparql-results+json", timeout=120)
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_path = raw_dir / "wikidata_companies.json"
    raw_path.write_bytes(data)
    print(f"[Wikidata] Saved raw SPARQL JSON -> {raw_path}")
    return ingest_wikidata(raw_path, gen_dir)


def fetch_free_email_domains(raw_dir: Path, gen_dir: Path) -> Path:
    print("[Free Email Domains] Downloading open-source free & disposable domain lists...")
    merged_lines: list[str] = []
    for url in FREE_EMAIL_DOMAIN_URLS:
        try:
            body = _http_get(url, timeout=30).decode("utf-8", errors="ignore")
            merged_lines.extend(body.splitlines())
            print(f"  + fetched {url}")
        except urllib.error.URLError as exc:
            print(f"  ! skipped {url}: {exc}")

    if not merged_lines:
        raise RuntimeError("Failed to download any free email domain list.")

    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_path = raw_dir / "free_email_domains.txt"
    raw_path.write_text("\n".join(merged_lines) + "\n", encoding="utf-8")
    return ingest_free_email_domains(raw_path, gen_dir)


def parse_sec_edgar_json(raw_bytes: bytes, gen_dir: Path) -> Path:
    raw = json.loads(raw_bytes.decode("utf-8"))
    companies = []
    seen = set()
    for entry in raw.values():
        title = (entry.get("title") or "").strip()
        ticker = (entry.get("ticker") or "").strip()
        cik = str(entry.get("cik_str") or "").zfill(10)
        if not title or cik in seen:
            continue
        seen.add(cik)
        cleaned = clean_company_name(title)
        companies.append(
            {
                "id": slugify_id("cmp_sec", f"{cik}_{cleaned}"),
                "canonical_name": cleaned,
                "canonical_name_en": cleaned,
                "legal_name": title,
                "category": "tech_global",
                "country_code": "US",
                "source_tier": 2,
                "aliases": [ticker] if len(ticker) >= 3 else [],
                "ambiguous_aliases": [ticker] if 1 <= len(ticker) <= 2 else [],
                "email_domains": [],
            }
        )
    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "us_companies_sec.json"
    out_path.write_text(
        json.dumps({"schema_version": "2.0.0", "pack_id": "us_sec_edgar", "count": len(companies), "companies": companies}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[SEC EDGAR] Wrote {len(companies)} US public companies -> {out_path}")
    return out_path


def fetch_sec_edgar(raw_dir: Path, gen_dir: Path) -> Path:
    print("[SEC EDGAR] Downloading US public companies list...")
    data = _http_get(SEC_TICKERS_URL, accept="application/json", timeout=60)
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "sec_company_tickers.json").write_bytes(data)
    return parse_sec_edgar_json(data, gen_dir)


def fetch_onet(raw_dir: Path, gen_dir: Path, zip_url: str = DEFAULT_ONET_ZIP_URL) -> Path:
    print(f"[O*NET] Downloading database zip from {zip_url}...")
    data = _http_get(zip_url, timeout=120)
    onet_dir = raw_dir / "onet"
    onet_dir.mkdir(parents=True, exist_ok=True)

    occ_path = None
    alt_path = None
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            base = Path(name).name
            if base in ("Occupation Data.txt", "Alternate Titles.txt"):
                target = onet_dir / base
                target.write_bytes(zf.read(name))
                if base == "Occupation Data.txt":
                    occ_path = target
                else:
                    alt_path = target

    if not occ_path:
        raise RuntimeError("Occupation Data.txt not found inside O*NET zip archive.")
    return ingest_onet(occ_path, alt_path, gen_dir)


def parse_dart_corpcode_xml(xml_bytes: bytes, gen_dir: Path) -> Path:
    root = ET.fromstring(xml_bytes)
    companies = []
    for item in root.findall("list"):
        corp_code = (item.findtext("corp_code") or "").strip()
        corp_name = (item.findtext("corp_name") or "").strip()
        stock_code = (item.findtext("stock_code") or "").strip()
        if not corp_name:
            continue
        cleaned = clean_company_name(corp_name)
        companies.append(
            {
                "id": f"cmp_dart_{corp_code}",
                "canonical_name": cleaned,
                "legal_name": corp_name,
                "category": "conglomerate_general",
                "country_code": "KR",
                "source_tier": 2,
                "is_listed": bool(stock_code),
                "aliases": [],
                "email_domains": [],
            }
        )
    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "kr_companies_dart.json"
    out_path.write_text(
        json.dumps({"schema_version": "2.0.0", "pack_id": "kr_dart", "count": len(companies), "companies": companies}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[KR DART] Wrote {len(companies)} corporations -> {out_path}")
    return out_path


def fetch_kr_dart(raw_dir: Path, gen_dir: Path) -> Path:
    api_key = os.environ.get("DART_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("DART_API_KEY environment variable is required (free key at https://opendart.fss.or.kr).")
    print("[KR DART] Downloading corpCode.xml archive...")
    zip_bytes = _http_get(DART_CORPCODE_URL.format(api_key=api_key), timeout=60)
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        xml_name = next((n for n in zf.namelist() if n.lower().endswith(".xml")), None)
        if not xml_name:
            raise RuntimeError("No XML found inside DART corpCode zip.")
        xml_bytes = zf.read(xml_name)
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "dart_corpCode.xml").write_bytes(xml_bytes)
    return parse_dart_corpcode_xml(xml_bytes, gen_dir)


# ============================================================================
# 2. STREAMING BULK CSV IMPORTERS (KR NPS, GLEIF, UK CH, JP NTA, EU ESCO)
# ============================================================================


def _open_csv_auto_encoding(csv_path: Path, encodings: tuple[str, ...] = ("utf-8-sig", "cp949", "euc-kr", "shift_jis", "latin-1")):
    for enc in encodings:
        try:
            with csv_path.open("r", encoding=enc) as f:
                f.read(4096)
            return csv_path.open("r", encoding=enc, newline="")
        except UnicodeDecodeError:
            continue
    return csv_path.open("r", encoding="utf-8", errors="ignore", newline="")


def import_kr_nps_csv(csv_path: Path, gen_dir: Path, min_employees: int = 5, max_rows: int = 0) -> Path:
    """Import Korea National Pension Service (국민연금 가입 사업장 내역) CSV with noise filtering."""
    companies = []
    seen_names: set[str] = set()

    with _open_csv_auto_encoding(csv_path, ("cp949", "euc-kr", "utf-8-sig")) as f:
        reader = csv.DictReader(f)
        for row in reader:
            # Support slight column name variations across monthly releases
            status = (row.get("사업장가입상태코드") or row.get("가입상태") or "1").strip()
            if status not in ("1", "등록", "정상"):
                continue
            emp_raw = (row.get("가입자수") or "0").replace(",", "").strip()
            try:
                emp_cnt = int(float(emp_raw))
            except ValueError:
                emp_cnt = 0
            if emp_cnt < min_employees:
                continue

            raw_name = (row.get("사업장명") or "").strip()
            if not raw_name:
                continue
            cleaned = clean_company_name(raw_name)
            norm_k = cleaned.lower().replace(" ", "")
            if len(norm_k) < 2 or norm_k in seen_names:
                continue
            seen_names.add(norm_k)

            companies.append(
                {
                    "id": slugify_id("cmp_nps", cleaned),
                    "canonical_name": cleaned,
                    "legal_name": raw_name,
                    "category": "conglomerate_general",
                    "country_code": "KR",
                    "source_tier": 2,
                    "employee_count": emp_cnt,
                    "is_ambiguous": len(cleaned) <= 2,
                    "aliases": [],
                    "email_domains": [],
                }
            )
            if max_rows and len(companies) >= max_rows:
                break

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "kr_companies_nps.json"
    out_path.write_text(
        json.dumps(
            {
                "schema_version": "2.0.0",
                "pack_id": "kr_nps_workplaces",
                "min_employees": min_employees,
                "count": len(companies),
                "companies": companies,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"[KR NPS] Imported {len(companies)} active workplaces (>={min_employees} employees) -> {out_path}")
    return out_path


def import_gleif_csv(csv_path: Path, gen_dir: Path, max_rows: int = 0) -> Path:
    """Import GLEIF Global LEI Golden Copy CSV (active legal entities)."""
    companies = []
    with _open_csv_auto_encoding(csv_path, ("utf-8-sig", "utf-8")) as f:
        reader = csv.DictReader(f)
        for row in reader:
            status = (row.get("Entity.EntityStatus") or "").strip().upper()
            if status and status != "ACTIVE":
                continue
            lei = (row.get("LEI") or "").strip()
            legal_name = (row.get("Entity.LegalName") or "").strip()
            country = (row.get("Entity.LegalAddress.Country") or "US").strip().upper()[:2]
            if not lei or not legal_name:
                continue
            cleaned = clean_company_name(legal_name)
            companies.append(
                {
                    "id": f"cmp_lei_{lei}",
                    "canonical_name": cleaned,
                    "canonical_name_en": cleaned,
                    "legal_name": legal_name,
                    "lei_code": lei,
                    "category": "tech_global",
                    "country_code": country,
                    "source_tier": 2,
                    "aliases": [],
                    "email_domains": [],
                }
            )
            if max_rows and len(companies) >= max_rows:
                break

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "global_companies_gleif.json"
    out_path.write_text(
        json.dumps({"schema_version": "2.0.0", "pack_id": "global_gleif", "count": len(companies), "companies": companies}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[GLEIF] Imported {len(companies)} active global legal entities -> {out_path}")
    return out_path


def import_uk_companies_house_csv(csv_path: Path, gen_dir: Path, max_rows: int = 0) -> Path:
    """Import UK Companies House BasicCompanyData CSV (active companies)."""
    companies = []
    with _open_csv_auto_encoding(csv_path, ("utf-8-sig", "utf-8", "latin-1")) as f:
        reader = csv.DictReader(f)
        for row in reader:
            status = (row.get("CompanyStatus") or "").strip().lower()
            if status and status != "active":
                continue
            raw_name = (row.get("CompanyName") or row.get(" CompanyName") or "").strip()
            comp_num = (row.get("CompanyNumber") or row.get(" CompanyNumber") or "").strip()
            if not raw_name:
                continue
            cleaned = clean_company_name(raw_name.title() if raw_name.isupper() else raw_name)
            companies.append(
                {
                    "id": f"cmp_uk_{comp_num or slugify_id('uk', cleaned)}",
                    "canonical_name": cleaned,
                    "canonical_name_en": cleaned,
                    "legal_name": raw_name,
                    "category": "conglomerate_general",
                    "country_code": "GB",
                    "source_tier": 2,
                    "aliases": [],
                    "email_domains": [],
                }
            )
            if max_rows and len(companies) >= max_rows:
                break

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "uk_companies_house.json"
    out_path.write_text(
        json.dumps({"schema_version": "2.0.0", "pack_id": "uk_companies_house", "count": len(companies), "companies": companies}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[UK Companies House] Imported {len(companies)} active UK companies -> {out_path}")
    return out_path


def import_jp_nta_csv(csv_path: Path, gen_dir: Path, max_rows: int = 0) -> Path:
    """Import Japan NTA Corporate Number CSV (headerless standard NTA format or DictReader)."""
    companies = []
    with _open_csv_auto_encoding(csv_path, ("utf-8-sig", "shift_jis", "cp932")) as f:
        reader = csv.reader(f)
        for row in reader:
            if len(row) < 7:
                continue
            # Standard NTA CSV columns: col[1]=corporateNumber (13 digits), col[6]=name, col[24]=enName (optional)
            corp_num = row[1].strip()
            if not corp_num.isdigit():
                continue
            raw_name = row[6].strip()
            if not raw_name:
                continue
            en_name = row[24].strip() if len(row) > 24 and row[24].strip() else None
            cleaned = JP_CORP_AFFIX_RE.sub("", raw_name).strip() or raw_name
            companies.append(
                {
                    "id": f"cmp_jp_{corp_num}",
                    "canonical_name": cleaned,
                    "canonical_name_en": clean_company_name(en_name) if en_name else None,
                    "legal_name": raw_name,
                    "category": "conglomerate_general",
                    "country_code": "JP",
                    "source_tier": 2,
                    "aliases": [],
                    "email_domains": [],
                }
            )
            if max_rows and len(companies) >= max_rows:
                break

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "jp_companies_nta.json"
    out_path.write_text(
        json.dumps({"schema_version": "2.0.0", "pack_id": "jp_nta", "count": len(companies), "companies": companies}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[JP NTA] Imported {len(companies)} Japanese corporations -> {out_path}")
    return out_path


def import_esco_csv(csv_path: Path, gen_dir: Path, lang: str = "en") -> Path:
    """Import EU ESCO occupations_<lang>.csv into Sheetly Global v2.0 job titles."""
    titles = []
    total_aliases = 0
    with _open_csv_auto_encoding(csv_path, ("utf-8-sig", "utf-8")) as f:
        reader = csv.DictReader(f)
        for row in reader:
            uri = (row.get("conceptUri") or "").strip()
            pref = (row.get("preferredLabel") or "").strip()
            alt_raw = (row.get("altLabels") or "").strip()
            if not uri or not pref:
                continue
            aliases = sorted({a.strip() for a in alt_raw.splitlines() if a.strip() and a.strip().lower() != pref.lower()})
            total_aliases += len(aliases)
            titles.append(
                {
                    "id": slugify_id(f"ttl_esco_{lang}", pref),
                    "canonical_title": pref,
                    "localizations": {lang: pref},
                    "esco_uri": uri,
                    "category": "role",
                    "seniority_level": 4,
                    "aliases": aliases,
                }
            )

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / f"global_titles_esco_{lang}.json"
    out_path.write_text(
        json.dumps(
            {
                "schema_version": "2.0.0",
                "pack_id": f"esco_{lang}",
                "count": len(titles),
                "total_aliases": total_aliases,
                "job_titles": titles,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"[EU ESCO ({lang})] Imported {len(titles)} titles ({total_aliases} aliases) -> {out_path}")
    return out_path


def import_sg_acra_csv(csv_path: Path, gen_dir: Path, max_rows: int = 0) -> Path:
    """Import Singapore ACRA Entities Registered with ACRA CSV (data.gov.sg)."""
    companies = []
    with _open_csv_auto_encoding(csv_path, ("utf-8-sig", "utf-8", "latin-1")) as f:
        reader = csv.DictReader(f)
        for row in reader:
            status = (row.get("entity_status_description") or row.get("entity_status") or "").strip().lower()
            if status and not any(ok in status for ok in ("live", "registered", "active")):
                continue
            uen = (row.get("uen") or "").strip()
            raw_name = (row.get("entity_name") or "").strip()
            if not raw_name:
                continue
            display = raw_name.title() if raw_name.isupper() else raw_name
            cleaned = SG_CORP_AFFIX_RE.sub("", display).strip(" ,.-") or display
            companies.append(
                {
                    "id": f"cmp_sg_{uen or slugify_id('sg', cleaned)}",
                    "canonical_name": cleaned,
                    "canonical_name_en": cleaned,
                    "legal_name": raw_name,
                    "category": "conglomerate_general",
                    "country_code": "SG",
                    "source_tier": 2,
                    "aliases": [],
                    "email_domains": [],
                }
            )
            if max_rows and len(companies) >= max_rows:
                break

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "sg_companies_acra.json"
    out_path.write_text(
        json.dumps({"schema_version": "2.0.0", "pack_id": "sg_acra", "count": len(companies), "companies": companies}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[SG ACRA] Imported {len(companies)} live Singapore entities -> {out_path}")
    return out_path


def import_fr_sirene_csv(csv_path: Path, gen_dir: Path, max_rows: int = 0) -> Path:
    """Import France INSEE SIRENE StockUniteLegale CSV (data.gouv.fr)."""
    companies = []
    with _open_csv_auto_encoding(csv_path, ("utf-8-sig", "utf-8", "latin-1")) as f:
        reader = csv.DictReader(f)
        for row in reader:
            etat = (row.get("etatAdministratifUniteLegale") or "A").strip().upper()
            if etat != "A":  # 'A' = Active, 'C' = Cessée
                continue
            siren = (row.get("siren") or "").strip()
            raw_name = (row.get("denominationUniteLegale") or "").strip()
            if not raw_name or raw_name == "[ND]":
                continue
            display = raw_name.title() if raw_name.isupper() else raw_name
            cleaned = FR_CORP_AFFIX_RE.sub("", display).strip(" ,.-") or display

            aliases = []
            ambiguous_aliases = []
            for extra_col in ("sigleUniteLegale", "denominationUsuelle1UniteLegale"):
                val = (row.get(extra_col) or "").strip()
                if val and val != "[ND]" and val.lower() != cleaned.lower():
                    if len(val) <= 2:
                        ambiguous_aliases.append(val)
                    else:
                        aliases.append(val)

            companies.append(
                {
                    "id": f"cmp_fr_{siren or slugify_id('fr', cleaned)}",
                    "canonical_name": cleaned,
                    "canonical_name_en": cleaned,
                    "legal_name": raw_name,
                    "category": "conglomerate_general",
                    "country_code": "FR",
                    "source_tier": 2,
                    "aliases": sorted(set(aliases)),
                    "ambiguous_aliases": sorted(set(ambiguous_aliases)),
                    "email_domains": [],
                }
            )
            if max_rows and len(companies) >= max_rows:
                break

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "fr_companies_sirene.json"
    out_path.write_text(
        json.dumps({"schema_version": "2.0.0", "pack_id": "fr_insee_sirene", "count": len(companies), "companies": companies}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[FR INSEE SIRENE] Imported {len(companies)} active French entities -> {out_path}")
    return out_path


def import_kr_mois_csv(csv_path: Path, gen_dir: Path) -> Path:
    """Import Korea MOIS (행정안전부 행정표준코드 code.go.kr) public position/rank CSV."""
    titles = []
    seen = set()
    with _open_csv_auto_encoding(csv_path, ("cp949", "euc-kr", "utf-8-sig", "utf-8")) as f:
        reader = csv.DictReader(f)
        for row in reader:
            abolished = (row.get("폐지여부") or row.get("사용여부") or "").strip()
            if abolished in ("폐지", "N", "n", "미사용"):
                continue
            code = (row.get("직위코드") or row.get("직급코드") or row.get("코드") or "").strip()
            name = (row.get("직위명") or row.get("직급명") or row.get("코드명") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            titles.append(
                {
                    "id": f"ttl_mois_{code or slugify_id('mois', name)}",
                    "canonical_title": name,
                    "localizations": {"ko": name},
                    "category": "public",
                    "seniority_level": 5,
                    "aliases": [f"{name}님"],
                }
            )

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "kr_titles_mois.json"
    out_path.write_text(
        json.dumps({"schema_version": "2.0.0", "pack_id": "kr_mois_public", "count": len(titles), "job_titles": titles}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[KR MOIS] Imported {len(titles)} public positions/ranks -> {out_path}")
    return out_path


def import_kr_keis_csv(csv_path: Path, gen_dir: Path) -> Path:
    """Import Korea KEIS (한국고용정보원 keis.or.kr) occupation/job title CSV."""
    titles = []
    total_aliases = 0
    seen = set()
    with _open_csv_auto_encoding(csv_path, ("cp949", "euc-kr", "utf-8-sig", "utf-8")) as f:
        reader = csv.DictReader(f)
        for row in reader:
            code = (row.get("직업코드") or row.get("직무코드") or row.get("코드") or "").strip()
            name = (row.get("직업명") or row.get("직무명") or row.get("세분류명") or row.get("명칭") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            raw_syn = (row.get("유사직업명") or row.get("관련직업명") or row.get("동의어") or "").strip()
            aliases = sorted(
                {
                    a.strip()
                    for a in re.split(r"[,/|;\n]+", raw_syn)
                    if a.strip() and a.strip() != name
                }
            )
            total_aliases += len(aliases)
            titles.append(
                {
                    "id": f"ttl_keis_{code or slugify_id('keis', name)}",
                    "canonical_title": name,
                    "localizations": {"ko": name},
                    "category": "role",
                    "seniority_level": 4,
                    "aliases": aliases,
                }
            )

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_path = gen_dir / "kr_titles_keis.json"
    out_path.write_text(
        json.dumps(
            {
                "schema_version": "2.0.0",
                "pack_id": "kr_keis_occupations",
                "count": len(titles),
                "total_aliases": total_aliases,
                "job_titles": titles,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"[KR KEIS] Imported {len(titles)} occupations ({total_aliases} aliases) -> {out_path}")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Sheetly Mobile Unified Global & Regional Data Source Fetcher")
    parser.add_argument(
        "--fetch",
        nargs="+",
        choices=("wikidata", "free-email-domains", "sec-edgar", "onet", "kr-dart"),
        help="Online sources to fetch directly",
    )
    parser.add_argument("--wikidata-limit", type=int, default=2000, help="Row limit for Wikidata SPARQL query")
    parser.add_argument("--onet-url", default=DEFAULT_ONET_ZIP_URL, help="Override O*NET zip download URL")
    parser.add_argument("--kr-nps-csv", type=Path, help="Local Korea NPS workplaces CSV path")
    parser.add_argument("--min-employees", type=int, default=5, help="Minimum employee count filter for Korea NPS CSV")
    parser.add_argument("--gleif-csv", type=Path, help="Local GLEIF Global LEI Golden Copy CSV path")
    parser.add_argument("--uk-ch-csv", type=Path, help="Local UK Companies House BasicCompanyData CSV path")
    parser.add_argument("--jp-nta-csv", type=Path, help="Local Japan NTA Corporate Number CSV path")
    parser.add_argument("--sg-acra-csv", type=Path, help="Local Singapore ACRA Registered Entities CSV path")
    parser.add_argument("--fr-sirene-csv", type=Path, help="Local France INSEE SIRENE StockUniteLegale CSV path")
    parser.add_argument("--esco-csv", type=Path, help="Local EU ESCO occupations_<lang>.csv path")
    parser.add_argument("--esco-lang", default="en", help="Language code for --esco-csv (e.g. en, de, fr, es)")
    parser.add_argument("--kr-mois-csv", type=Path, help="Local Korea MOIS (행정안전부) position/rank code CSV path")
    parser.add_argument("--kr-keis-csv", type=Path, help="Local Korea KEIS (한국고용정보원) occupation CSV path")
    parser.add_argument("--max-rows", type=int, default=0, help="Optional cap on imported CSV rows (0 = unlimited)")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--gen-dir", type=Path, default=GEN_DIR)
    args = parser.parse_args()

    ran = False
    for src in args.fetch or []:
        ran = True
        if src == "wikidata":
            fetch_wikidata(args.raw_dir, args.gen_dir, limit=args.wikidata_limit)
        elif src == "free-email-domains":
            fetch_free_email_domains(args.raw_dir, args.gen_dir)
        elif src == "sec-edgar":
            fetch_sec_edgar(args.raw_dir, args.gen_dir)
        elif src == "onet":
            fetch_onet(args.raw_dir, args.gen_dir, zip_url=args.onet_url)
        elif src == "kr-dart":
            fetch_kr_dart(args.raw_dir, args.gen_dir)

    if args.kr_nps_csv:
        import_kr_nps_csv(args.kr_nps_csv, args.gen_dir, min_employees=args.min_employees, max_rows=args.max_rows)
        ran = True
    if args.gleif_csv:
        import_gleif_csv(args.gleif_csv, args.gen_dir, max_rows=args.max_rows)
        ran = True
    if args.uk_ch_csv:
        import_uk_companies_house_csv(args.uk_ch_csv, args.gen_dir, max_rows=args.max_rows)
        ran = True
    if args.jp_nta_csv:
        import_jp_nta_csv(args.jp_nta_csv, args.gen_dir, max_rows=args.max_rows)
        ran = True
    if args.sg_acra_csv:
        import_sg_acra_csv(args.sg_acra_csv, args.gen_dir, max_rows=args.max_rows)
        ran = True
    if args.fr_sirene_csv:
        import_fr_sirene_csv(args.fr_sirene_csv, args.gen_dir, max_rows=args.max_rows)
        ran = True
    if args.esco_csv:
        import_esco_csv(args.esco_csv, args.gen_dir, lang=args.esco_lang)
        ran = True
    if args.kr_mois_csv:
        import_kr_mois_csv(args.kr_mois_csv, args.gen_dir)
        ran = True
    if args.kr_keis_csv:
        import_kr_keis_csv(args.kr_keis_csv, args.gen_dir)
        ran = True

    if not ran:
        parser.print_help()


if __name__ == "__main__":
    main()
