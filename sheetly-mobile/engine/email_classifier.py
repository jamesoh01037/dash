"""
Sheetly Mobile — Email Classifier & Domain Company Resolver
Classifies email addresses into corporate / free_personal / academic / government / nonprofit / disposable
and resolves known corporate domains via the Alias DB.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROLE_LOCAL_PARTS = {
    "info",
    "contact",
    "sales",
    "support",
    "help",
    "hello",
    "admin",
    "hr",
    "recruit",
    "recruiting",
    "careers",
    "pr",
    "press",
    "ir",
    "billing",
    "legal",
    "office",
    "cs",
    "helpdesk",
    "service",
    "team",
    "master",
}

ACADEMIC_SUFFIXES = (".ac.kr", ".edu", ".ac.jp", ".ac.uk", ".edu.au", ".edu.sg", ".edu.cn")
GOV_SUFFIXES = (".go.kr", ".gov", ".gov.uk", ".go.jp", ".mil")
NONPROFIT_SUFFIXES = (".or.kr", ".org", ".or.jp")


class EmailClassifier:
    def __init__(
        self,
        public_domains: set[str],
        domain_to_companies: dict[str, list[dict[str, Any]]],
        shared_group_domains: set[str],
        extra_free_domains_path: Path | None = None,
    ) -> None:
        self.public_domains = {d.lower() for d in public_domains}
        if extra_free_domains_path and extra_free_domains_path.exists():
            extra = json.loads(extra_free_domains_path.read_text(encoding="utf-8"))
            self.public_domains.update(d.lower() for d in extra.get("domains", []))
        self.domain_to_companies = domain_to_companies
        self.shared_group_domains = {d.lower() for d in shared_group_domains}

    def classify(self, raw_email: str, raw_label: str | None = None) -> dict[str, Any]:
        email = raw_email.strip().lower()
        if "@" not in email:
            return {
                "label": raw_label or "other",
                "value": email,
                "domain": "",
                "classification": "unknown",
                "is_role_address": False,
                "matched_companies": [],
                "is_shared_group_domain": False,
            }

        local_part, domain = email.rsplit("@", 1)
        is_role = local_part in ROLE_LOCAL_PARTS
        matched_companies = self.domain_to_companies.get(domain, [])
        is_shared = domain in self.shared_group_domains

        if domain in self.public_domains:
            classification = "free_personal"
        elif domain.endswith(ACADEMIC_SUFFIXES):
            classification = "academic"
        elif domain.endswith(GOV_SUFFIXES):
            classification = "government"
        elif domain.endswith(NONPROFIT_SUFFIXES):
            classification = "nonprofit"
        else:
            classification = "corporate"

        label = (raw_label or "").strip().lower()
        if not label:
            label = "personal" if classification == "free_personal" else "work"

        return {
            "label": label,
            "value": email,
            "domain": domain,
            "classification": classification,
            "is_role_address": is_role,
            "matched_companies": matched_companies,
            "is_shared_group_domain": is_shared,
        }
