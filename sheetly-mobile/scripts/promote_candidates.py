#!/usr/bin/env python3
"""
Sheetly Mobile — Automated Candidate Promoter (Tier 3 -> Tier 1 Master DB)

Reads Quality-Gate-passing companies/domains from:
  1. `data/domain_cache.sqlite` (`domain_enrichment_cache`)
  2. `data/candidates.sqlite` (`alias_candidates`)

Safely merges them into `data/company_aliases.json`:
  - Skips any domain in `public_email_domains`
  - If the company already exists, attaches the newly discovered corporate domain
  - If the domain already belongs to another company, skips to prevent collision
  - Otherwise appends a new `CompanyAliasRecord` (`source_tier: 3`)
  - Marks promoted rows as `status = 'merged'` in `candidates.sqlite`

Usage:
  # Preview without writing
  python3 sheetly-mobile/scripts/promote_candidates.py --dry-run

  # Promote & update company_aliases.json (suitable for daily/weekly cron)
  python3 sheetly-mobile/scripts/promote_candidates.py --min-users 3 --min-hits 5 --min-confidence 0.85
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
DATA_DIR = ROOT / "data"
ENGINE_DIR = ROOT / "engine"

sys.path.insert(0, str(ENGINE_DIR))
from candidate_collector import CandidateCollector
from domain_enricher import DomainEnrichmentCache


def _norm(text: str) -> str:
    return re.sub(r"[\s\-_().·•]", "", text.strip().lower())


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9가-힣]+", "_", text.strip().lower()).strip("_")
    return slug[:40] or "unknown"


def promote_candidates(
    company_db_path: Path,
    domain_cache_path: Path,
    candidates_db_path: Path,
    min_users: int = 3,
    min_hits: int = 5,
    min_confidence: float = 0.85,
    dry_run: bool = False,
) -> dict[str, Any]:
    db = json.loads(company_db_path.read_text(encoding="utf-8"))
    public_domains = {d.lower() for d in db.get("public_email_domains", [])}

    existing_ids = {c["id"] for c in db["companies"]}
    existing_by_name: dict[str, dict[str, Any]] = {}
    existing_domains: set[str] = set()
    for c in db["companies"]:
        existing_by_name[_norm(c["canonical_name"])] = c
        if c.get("canonical_name_en"):
            existing_by_name[_norm(c["canonical_name_en"])] = c
        for d in c.get("email_domains", []):
            existing_domains.add(d.lower())

    incoming: list[dict[str, Any]] = []
    candidate_ids_to_mark: list[int] = []

    # 1. Pull from candidates.sqlite (alias_candidates)
    if candidates_db_path.exists():
        collector = CandidateCollector(candidates_db_path)
        for row in collector.get_promotable_candidates(
            min_distinct_users=min_users,
            min_confidence=min_confidence,
            entity_type="company",
        ):
            incoming.append(
                {
                    "name": row["suggested_canonical"],
                    "domain": (row.get("supporting_domain") or "").lower() or None,
                    "country_code": "KR" if row.get("locale") == "ko" else "US",
                    "source": "alias_candidates",
                    "candidate_row_id": row["id"],
                }
            )

    # 2. Pull from domain_cache.sqlite (domain_enrichment_cache)
    if domain_cache_path.exists():
        cache = DomainEnrichmentCache(domain_cache_path)
        for row in cache.get_promotion_candidates(min_hits=min_hits, min_confidence=min_confidence):
            incoming.append(
                {
                    "name": row["resolved_name"],
                    "domain": (row.get("domain") or "").lower() or None,
                    "country_code": "US",
                    "source": "domain_enrichment_cache",
                    "candidate_row_id": None,
                }
            )

    added_companies: list[str] = []
    attached_domains: list[tuple[str, str]] = []
    skipped: list[str] = []

    for item in incoming:
        name = (item.get("name") or "").strip()
        domain = item.get("domain")
        if not name or not domain:
            continue
        if domain in public_domains:
            skipped.append(f"{name} ({domain}: public domain)")
            continue
        if domain in existing_domains:
            # Already mapped in master DB
            if item["candidate_row_id"] is not None:
                candidate_ids_to_mark.append(item["candidate_row_id"])
            skipped.append(f"{name} ({domain}: domain already mapped)")
            continue

        norm_name = _norm(name)
        if norm_name in existing_by_name:
            # Attach newly discovered corporate domain to existing company!
            target = existing_by_name[norm_name]
            target.setdefault("email_domains", []).append(domain)
            existing_domains.add(domain)
            attached_domains.append((target["canonical_name"], domain))
            if item["candidate_row_id"] is not None:
                candidate_ids_to_mark.append(item["candidate_row_id"])
        else:
            # Create new Tier-3 promoted company record
            base_id = f"cmp_auto_{_slugify(name)}"
            cid = base_id
            suffix = 2
            while cid in existing_ids:
                cid = f"{base_id}_{suffix}"
                suffix += 1
            new_rec = {
                "id": cid,
                "canonical_name": name,
                "category": "tech_startup",
                "country_code": item["country_code"],
                "source_tier": 3,
                "aliases": [],
                "email_domains": [domain],
            }
            db["companies"].append(new_rec)
            existing_ids.add(cid)
            existing_by_name[norm_name] = new_rec
            existing_domains.add(domain)
            added_companies.append(f"{name} ({domain})")
            if item["candidate_row_id"] is not None:
                candidate_ids_to_mark.append(item["candidate_row_id"])

    if not dry_run and (added_companies or attached_domains):
        db["updated_at"] = datetime.now(timezone.utc).date().isoformat()
        company_db_path.write_text(json.dumps(db, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not dry_run and candidate_ids_to_mark and candidates_db_path.exists():
        with sqlite3.connect(str(candidates_db_path), timeout=10) as conn:
            conn.executemany(
                "UPDATE alias_candidates SET status = 'merged' WHERE id = ?",
                [(cid,) for cid in set(candidate_ids_to_mark)],
            )

    return {
        "dry_run": dry_run,
        "added_companies": added_companies,
        "attached_domains": attached_domains,
        "skipped": skipped,
        "total_companies_after": len(db["companies"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Promote validated Tier-3 company/domain candidates into company_aliases.json")
    parser.add_argument("--company-db", type=Path, default=DATA_DIR / "company_aliases.json")
    parser.add_argument("--domain-cache", type=Path, default=DATA_DIR / "domain_cache.sqlite")
    parser.add_argument("--candidates-db", type=Path, default=DATA_DIR / "candidates.sqlite")
    parser.add_argument("--min-users", type=int, default=3, help="Min distinct users in alias_candidates")
    parser.add_argument("--min-hits", type=int, default=5, help="Min cache hits in domain_enrichment_cache")
    parser.add_argument("--min-confidence", type=float, default=0.85)
    parser.add_argument("--dry-run", action="store_true", help="Preview promotions without modifying files")
    args = parser.parse_args()

    summary = promote_candidates(
        company_db_path=args.company_db,
        domain_cache_path=args.domain_cache,
        candidates_db_path=args.candidates_db,
        min_users=args.min_users,
        min_hits=args.min_hits,
        min_confidence=args.min_confidence,
        dry_run=args.dry_run,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
