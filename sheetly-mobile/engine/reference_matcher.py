"""
Sheetly Mobile — Reference Dictionary Matcher & 2-Pass Batch Clusterer
Loads company_aliases.json + job_titles.json into fast in-memory indexes
and produces structured Step 1 hints for each contact before LLM normalization.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from date_inferrer import infer_added_date
from domain_enricher import DomainEnrichmentCache
from email_classifier import EmailClassifier
from org_resolver import resolve_multi_organizations
from phone_normalizer import normalize_phone

TOKEN_SPLIT_RE = re.compile(r"[\s,/()\[\]{}<>|·•:;\-]+")
HANGUL_RE = re.compile(r"[가-힣]")
KANA_RE = re.compile(r"[ぁ-んァ-ン]")


def norm_key(text: str) -> str:
    return re.sub(r"[\s\-_().·•]", "", text.strip().lower())


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_SPLIT_RE.split(text.strip()) if t]


class ReferenceMatcher:
    def __init__(self, data_dir: Path, domain_cache: DomainEnrichmentCache | None = None) -> None:
        self.data_dir = data_dir
        self.domain_cache = domain_cache or DomainEnrichmentCache(data_dir / "domain_cache.sqlite")
        company_db = json.loads((data_dir / "company_aliases.json").read_text(encoding="utf-8"))
        title_db = json.loads((data_dir / "job_titles.json").read_text(encoding="utf-8"))

        self.companies_by_id: dict[str, dict[str, Any]] = {}
        self.company_alias_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.company_ambig_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.domain_to_companies: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.shared_group_domains: set[str] = set()

        for c in company_db["companies"]:
            self.companies_by_id[c["id"]] = c
            # Index canonical names
            for cname in filter(None, [c.get("canonical_name"), c.get("canonical_name_en")]):
                self.company_alias_map[norm_key(cname)].append(c)
            # Index unambiguous aliases
            for a in c.get("aliases", []):
                self.company_alias_map[norm_key(a)].append(c)
            # Index ambiguous aliases separately
            for a in c.get("ambiguous_aliases", []):
                self.company_ambig_map[norm_key(a)].append(c)
            # Index email domains
            for d in c.get("email_domains", []):
                self.domain_to_companies[d.lower()].append(c)
            for sd in c.get("shared_group_domains", []):
                self.shared_group_domains.add(sd.lower())

        self.email_classifier = EmailClassifier(
            public_domains=set(company_db.get("public_email_domains", [])),
            domain_to_companies=self.domain_to_companies,
            shared_group_domains=self.shared_group_domains,
            extra_free_domains_path=data_dir / "generated" / "free_email_domains.json",
        )

        # Index job titles
        self.titles_by_id: dict[str, dict[str, Any]] = {}
        self.title_alias_map: dict[str, dict[str, Any]] = {}
        self.title_ambig_map: dict[str, dict[str, Any]] = {}
        self.non_title_exclusions: set[str] = set()
        self.normalization_rules = title_db.get("normalization_rules", {})

        for pat in self.normalization_rules.get("ambiguous_patterns", []):
            for ex in pat.get("non_title_examples", []):
                self.non_title_exclusions.add(norm_key(ex))

        for t in title_db["job_titles"]:
            self.titles_by_id[t["id"]] = t
            for tname in filter(None, [t.get("canonical_title"), t.get("canonical_title_en")]):
                self.title_alias_map[norm_key(tname)] = t
            for a in t.get("aliases", []):
                self.title_alias_map[norm_key(a)] = t
            for a in t.get("ambiguous_aliases", []):
                self.title_ambig_map[norm_key(a)] = t

    def lookup_company_name(self, name: str) -> dict[str, Any] | None:
        k = norm_key(name)
        if k in self.company_alias_map:
            return self.company_alias_map[k][0]
        if k in self.company_ambig_map:
            return self.company_ambig_map[k][0]
        return None

    def lookup_title_name(self, title: str) -> dict[str, Any] | None:
        k = norm_key(title)
        return self.title_alias_map.get(k) or self.title_ambig_map.get(k)

    def find_first_company_in_text(self, text: str) -> dict[str, Any] | None:
        toks = tokenize(text)
        phrases = list(toks) + [f"{toks[i]} {toks[i+1]}" for i in range(len(toks) - 1)]
        for p in phrases:
            k = norm_key(p)
            if k in self.company_alias_map:
                return self.company_alias_map[k][0]
        return None

    def find_first_title_in_text(self, text: str) -> dict[str, Any] | None:
        toks = tokenize(text)
        phrases = list(toks) + [f"{toks[i]} {toks[i+1]}" for i in range(len(toks) - 1)]
        for p in phrases:
            k = norm_key(p)
            if k in self.title_alias_map:
                return self.title_alias_map[k]
        return None

    def _detect_hint_countries(self, contact: dict[str, Any], classified_emails: list[dict[str, Any]]) -> list[str]:
        hints: list[str] = []
        blob = " ".join(
            str(contact.get(k) or "")
            for k in ("display_name", "family_name", "given_name", "company", "notes")
        )
        if KANA_RE.search(blob) or any(w in blob for w in ("도쿄", "오사카", "일본", "Tokyo", "Japan")):
            hints.append("JP")
        for e in classified_emails:
            dom = e.get("domain", "")
            if dom.endswith((".co.jp", ".jp")):
                hints.append("JP")
            elif dom.endswith((".co.uk", ".uk")):
                hints.append("GB")
            elif dom.endswith(".cn"):
                hints.append("CN")
            elif dom.endswith(".kr"):
                hints.append("KR")
        if HANGUL_RE.search(blob) and "KR" not in hints:
            hints.append("KR")
        return list(dict.fromkeys(hints))

    def _match_contact(
        self,
        contact: dict[str, Any],
        default_country: str = "KR",
        phone_format: str = "national_if_local",
    ) -> dict[str, Any]:
        # 1. Classify emails
        classified_emails = [
            self.email_classifier.classify(e.get("value", ""), e.get("label"))
            for e in (contact.get("emails") or [])
            if e.get("value")
        ]

        # 2. Detect country hints & normalize phones
        hint_countries = self._detect_hint_countries(contact, classified_emails)
        normalized_phones = [
            normalize_phone(
                p.get("value", ""),
                p.get("label"),
                default_country=default_country,
                phone_format=phone_format,
                hint_countries=hint_countries,
            )
            for p in (contact.get("phones") or [])
            if p.get("value")
        ]

        # 3. Tokenize textual fields
        raw_text_parts = [
            contact.get("display_name") or "",
            contact.get("company") or "",
            contact.get("job_title") or "",
            contact.get("department") or "",
        ]
        full_text = " ".join(p for p in raw_text_parts if p).strip()
        full_text_norm = norm_key(full_text)
        tokens = tokenize(full_text)

        # Check non-title exclusions (e.g. '대리운전', '대리점')
        excluded_non_titles = [ex for ex in self.non_title_exclusions if ex in full_text_norm]

        # 4. Match companies via email domain
        domain_companies: list[dict[str, Any]] = []
        domain_is_shared = False
        for e in classified_emails:
            if e["matched_companies"]:
                domain_companies.extend(e["matched_companies"])
                if e["is_shared_group_domain"]:
                    domain_is_shared = True

        # 5. Match companies via tokens (exact & ambiguous)
        exact_company_hits: list[tuple[str, dict[str, Any]]] = []
        ambig_company_hits: list[tuple[str, list[dict[str, Any]]]] = []

        # Also check 2-gram tokens (e.g. 'CJ ENM', 'LG CNS', 'Kim & Chang')
        candidate_phrases = list(tokens) + [f"{tokens[i]} {tokens[i+1]}" for i in range(len(tokens) - 1)]
        seen_cid_hit = set()
        for tok in candidate_phrases:
            k = norm_key(tok)
            if not k:
                continue
            if k in self.company_alias_map:
                for c in self.company_alias_map[k]:
                    if c["id"] not in seen_cid_hit:
                        exact_company_hits.append((tok, c))
                        seen_cid_hit.add(c["id"])
            elif k in self.company_ambig_map:
                ambig_company_hits.append((tok, self.company_ambig_map[k]))

        # Disambiguate ambiguous company alias using email domain!
        # e.g., '세종' (ambiguous) + 'shinkim.com' -> '법무법인 세종'
        domain_cids = {c["id"] for c in domain_companies}
        resolved_company: dict[str, Any] | None = None
        matched_company_token: str | None = None
        company_signals: list[str] = []

        if exact_company_hits:
            # Prefer exact hit that also agrees with email domain
            aligned = [hit for hit in exact_company_hits if hit[1]["id"] in domain_cids]
            chosen = aligned[0] if aligned else exact_company_hits[0]
            matched_company_token, resolved_company = chosen
            company_signals.append("company_alias_db")
            if chosen[1]["id"] in domain_cids:
                company_signals.append("email_domain_db")
        elif ambig_company_hits and domain_cids:
            for tok, cands in ambig_company_hits:
                for c in cands:
                    if c["id"] in domain_cids:
                        matched_company_token = tok
                        resolved_company = c
                        company_signals.extend(["company_alias_db", "email_domain_db"])
                        break
                if resolved_company:
                    break
        elif domain_companies and not domain_is_shared:
            resolved_company = domain_companies[0]
            company_signals.append("email_domain_db")

        # 6. Match job titles (prefer unambiguous matches over ambiguous ones like 'Dr.')
        exact_title_hits: list[tuple[str, dict[str, Any]]] = []
        ambig_title_hits: list[tuple[str, dict[str, Any]]] = []
        seen_tid = set()
        for tok in candidate_phrases:
            k = norm_key(tok)
            if not k:
                continue
            # Skip if token is part of a known non-title compound like '대리운전'
            if any(k in ex for ex in excluded_non_titles):
                continue
            if k in self.title_alias_map:
                t = self.title_alias_map[k]
                if t["id"] not in seen_tid:
                    exact_title_hits.append((tok, t))
                    seen_tid.add(t["id"])
            elif k in self.title_ambig_map:
                t = self.title_ambig_map[k]
                if t["id"] not in seen_tid:
                    ambig_title_hits.append((tok, t))
                    seen_tid.add(t["id"])

        exact_title_hits.sort(key=lambda x: x[1].get("seniority_level", 0), reverse=True)
        chosen_title_hits = exact_title_hits if exact_title_hits else ambig_title_hits
        resolved_title = chosen_title_hits[0][1] if chosen_title_hits else None
        matched_title_token = chosen_title_hits[0][0] if chosen_title_hits else None

        # 7. Multi-organization (concurrent / former) resolution
        multi_primary, additional_orgs = resolve_multi_organizations(contact, domain_cids, self)

        return {
            "id": contact["id"],
            "raw": contact,
            "tokens": tokens,
            "phones": normalized_phones,
            "emails": classified_emails,
            "hint_countries": hint_countries,
            "resolved_company": resolved_company,
            "matched_company_token": matched_company_token,
            "ambiguous_company_hits": [
                {"token": tok, "candidates": [c["canonical_name"] for c in cands]}
                for tok, cands in ambig_company_hits
            ],
            "company_signals": company_signals,
            "resolved_title": resolved_title,
            "matched_title_token": matched_title_token,
            "excluded_non_titles": excluded_non_titles,
            "multi_primary_org": multi_primary,
            "additional_organizations": additional_orgs,
            "inferred_added_date": infer_added_date(contact),
            "domain_enrichment": None,
            "batch_cluster_hint": None,
        }

    def pre_match_batch(
        self,
        contacts: list[dict[str, Any]],
        default_country: str = "KR",
        phone_format: str = "national_if_local",
        enable_domain_enrichment: bool = False,
    ) -> list[dict[str, Any]]:
        """Run Step 1 pre-matching + On-Demand Domain Cache + 2-Pass Batch Cluster Analysis."""
        prematched = [
            self._match_contact(c, default_country=default_country, phone_format=phone_format)
            for c in contacts
        ]

        # === Step 1.5: On-Demand Domain Enrichment Cache ===
        unresolved_corp_domains: list[str] = []
        for item in prematched:
            if item["resolved_company"]:
                continue
            for e in item["emails"]:
                if e["classification"] == "corporate" and e["domain"]:
                    unresolved_corp_domains.append(e["domain"])

        if unresolved_corp_domains:
            enriched_map = self.domain_cache.resolve_batch(
                unresolved_corp_domains,
                allow_network=enable_domain_enrichment,
            )
            for item in prematched:
                if item["resolved_company"]:
                    continue
                for e in item["emails"]:
                    if e["classification"] == "corporate" and e["domain"] in enriched_map:
                        rec = enriched_map[e["domain"]]
                        if rec.get("classification") == "corporate" and rec.get("resolved_name"):
                            item["domain_enrichment"] = rec
                            item["company_signals"].append("domain_enrichment_cache")
                            break

        # === 2-Pass Batch Cluster Analysis ===
        # Find tokens that appear across 2+ unresolved contacts alongside a corporate email domain
        token_to_domains: dict[str, Counter] = defaultdict(Counter)
        token_freq: Counter = Counter()

        for item in prematched:
            if item["resolved_company"]:
                continue
            corp_domains = [
                e["domain"]
                for e in item["emails"]
                if e["classification"] == "corporate" and e["domain"]
            ]
            for tok in set(item["tokens"]):
                if len(tok) < 2:
                    continue
                token_freq[tok] += 1
                for dom in corp_domains:
                    token_to_domains[tok][dom] += 1

        # Attach batch cluster hint when an unknown token appears >= 2 times with a corporate domain
        for item in prematched:
            if item["resolved_company"]:
                continue
            for tok in item["tokens"]:
                if token_freq[tok] >= 2 and token_to_domains[tok]:
                    top_dom, cnt = token_to_domains[tok].most_common(1)[0]
                    item["batch_cluster_hint"] = {
                        "shared_token": tok,
                        "supporting_domain": top_dom,
                        "cluster_size": token_freq[tok],
                    }
                    break

        return prematched
