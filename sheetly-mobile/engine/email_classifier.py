"""
Sheetly Mobile — Email Classifier & Business Email Intelligence (v2.1)
Extracts:
  1. Domain classification (corporate / free_personal / academic / government / nonprofit)
  2. Auto-inferred company website URL (https://<root_domain>)
  3. Subdomain unit/department hint (e.g. 'cloud.google.com' -> 'cloud', 'labs.acme.io' -> 'labs')
  4. Local-part name & role hints (e.g. 'minsu.kim@' -> 'Minsu Kim', 'ir@' -> 'IR', 'ceo@' -> 'CEO')
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROLE_TO_HINT = {
    "ceo": "CEO",
    "cto": "CTO",
    "cfo": "CFO",
    "coo": "COO",
    "cmo": "CMO",
    "hr": "HR",
    "recruit": "Recruiting",
    "recruiting": "Recruiting",
    "careers": "Recruiting",
    "pr": "PR",
    "press": "PR",
    "ir": "IR",
    "sales": "Sales",
    "bd": "Business Development",
    "legal": "Legal",
    "finance": "Finance",
    "billing": "Finance",
    "support": "Support",
    "help": "Support",
    "helpdesk": "Support",
    "cs": "Customer Support",
    "service": "Customer Support",
    "info": "General Inquiry",
    "contact": "General Inquiry",
    "hello": "General Inquiry",
    "admin": "Admin",
    "office": "Office",
    "team": "Team",
    "master": "Admin",
}

ROLE_LOCAL_PARTS = set(ROLE_TO_HINT.keys())

ACADEMIC_SUFFIXES = (".ac.kr", ".edu", ".ac.jp", ".ac.uk", ".edu.au", ".edu.sg", ".edu.cn")
GOV_SUFFIXES = (".go.kr", ".gov", ".gov.uk", ".go.jp", ".mil")
NONPROFIT_SUFFIXES = (".or.kr", ".org", ".or.jp")
MULTI_PART_TLDS = (
    ".co.kr", ".or.kr", ".go.kr", ".ac.kr", ".ne.kr",
    ".co.jp", ".or.jp", ".go.jp", ".ac.jp", ".ne.jp",
    ".co.uk", ".org.uk", ".ac.uk", ".gov.uk",
    ".com.au", ".edu.au", ".com.sg", ".edu.sg",
    ".com.cn", ".edu.cn", ".com.tw", ".com.hk", ".com.br",
)
IGNORED_SUBDOMAINS = {"www", "mail", "email", "mx", "smtp", "webmail", "m"}
NAME_TOKEN_RE = re.compile(r"^[a-z]{2,20}$")


def split_root_and_subdomain(domain: str) -> tuple[str, str | None]:
    """Split 'cloud.google.com' -> ('google.com', 'cloud'), 'kr.ey.com' -> ('ey.com', 'kr')."""
    d = domain.strip().lower()
    for tld in MULTI_PART_TLDS:
        if d.endswith(tld):
            prefix = d[: -len(tld)]
            parts = [p for p in prefix.split(".") if p]
            if len(parts) >= 2:
                root = f"{parts[-1]}{tld}"
                sub = ".".join(parts[:-1])
                return root, (None if sub in IGNORED_SUBDOMAINS else sub)
            return d, None

    parts = [p for p in d.split(".") if p]
    if len(parts) >= 3:
        root = ".".join(parts[-2:])
        sub = ".".join(parts[:-2])
        return root, (None if sub in IGNORED_SUBDOMAINS else sub)
    return d, None


def extract_local_part_hints(local_part: str) -> tuple[str | None, dict[str, str] | None]:
    """Extract role hint (e.g. 'ceo' -> 'CEO') or name hint (e.g. 'minsu.kim' -> 'Minsu Kim')."""
    lp = local_part.strip().lower()
    # Strip +tag (e.g. john.smith+work)
    if "+" in lp:
        lp = lp.split("+", 1)[0]

    if lp in ROLE_TO_HINT:
        return ROLE_TO_HINT[lp], None

    # Detect clean two-part alphabetic name: first.last or first_last or first-last
    parts = re.split(r"[._\-]+", lp)
    if len(parts) == 2 and all(NAME_TOKEN_RE.match(p) for p in parts):
        # Avoid single-letter initials or obvious non-names like 'no.reply'
        if parts[0] in ("no", "do", "auto", "test", "admin") or parts[1] in ("reply", "bot", "mail", "test"):
            return None, None
        given = parts[0].capitalize()
        family = parts[1].capitalize()
        return None, {"given": given, "family": family, "formatted": f"{given} {family}"}

    return None, None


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
                "root_domain": "",
                "subdomain_hint": None,
                "inferred_website": None,
                "classification": "unknown",
                "is_role_address": False,
                "role_hint": None,
                "inferred_name_hint": None,
                "matched_companies": [],
                "is_shared_group_domain": False,
            }

        local_part, domain = email.rsplit("@", 1)
        root_domain, subdomain_hint = split_root_and_subdomain(domain)
        role_hint, inferred_name_hint = extract_local_part_hints(local_part)
        is_role = local_part in ROLE_LOCAL_PARTS

        # Lookup exact domain first, then root_domain (e.g. cloud.google.com -> google.com)
        matched_companies = self.domain_to_companies.get(domain) or self.domain_to_companies.get(root_domain, [])
        is_shared = (domain in self.shared_group_domains) or (root_domain in self.shared_group_domains)

        if domain in self.public_domains or root_domain in self.public_domains:
            classification = "free_personal"
        elif domain.endswith(ACADEMIC_SUFFIXES):
            classification = "academic"
        elif domain.endswith(GOV_SUFFIXES):
            classification = "government"
        elif domain.endswith(NONPROFIT_SUFFIXES):
            classification = "nonprofit"
        else:
            classification = "corporate"

        # Auto-infer website ONLY for non-personal domains
        inferred_website = None if classification == "free_personal" else f"https://{root_domain}"

        label = (raw_label or "").strip().lower()
        if not label:
            label = "personal" if classification == "free_personal" else "work"

        return {
            "label": label,
            "value": email,
            "domain": domain,
            "root_domain": root_domain,
            "subdomain_hint": subdomain_hint if classification != "free_personal" else None,
            "inferred_website": inferred_website,
            "classification": classification,
            "is_role_address": is_role,
            "role_hint": role_hint,
            "inferred_name_hint": inferred_name_hint,
            "matched_companies": matched_companies,
            "is_shared_group_domain": is_shared,
        }
