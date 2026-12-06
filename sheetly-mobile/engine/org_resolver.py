"""
Sheetly Mobile — Multi-Organization (Concurrent & Former Roles) Resolver (v2.2)

Handles business cards / contacts belonging to 2-3 organizations simultaneously
(e.g. Company A CEO + University B Adjunct Professor + Association C Director)
or career transitions (current vs former company).

Strategy for Google Contacts:
  1. Select Primary organization (`organizations[0]`) by priority:
     email-domain match > is_current > title seniority > appearance order
  2. Emit full `google_organizations_payload` for Google People API `Person.organizations[]`
  3. Generate structured notes backup blocks (`[추가 소속 / 겸직]`, `[이전 경력]`)
     so secondary roles remain visible & searchable across Google Contacts web, iOS, and Android.
"""

from __future__ import annotations

import re
from typing import Any

MULTI_ORG_SPLIT_RE = re.compile(r"(?:\s*(?:/|\||;|\n)\s*|\s+겸\s+)")


def _format_org_line(org: dict[str, Any]) -> str:
    parts = [org["company"]]
    if org.get("department"):
        parts.append(org["department"])
    if org.get("job_title"):
        parts.append(org["job_title"])
    return "- " + " | ".join(parts)


def build_google_organizations_payload(
    primary: dict[str, Any] | None,
    additional: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build ready-to-write Google People API `organizations[]` array."""
    payload: list[dict[str, Any]] = []
    ordered = ([primary] if primary else []) + list(additional)
    for org in ordered:
        if not org or not org.get("company"):
            continue
        entry: dict[str, Any] = {
            "name": org["company"],
            "current": bool(org.get("is_current", True)),
            "type": "work",
        }
        if org.get("department"):
            entry["department"] = org["department"]
        if org.get("job_title"):
            entry["title"] = org["job_title"]
        payload.append(entry)
    return payload


def build_org_notes_block(additional: list[dict[str, Any]]) -> str | None:
    """Format `[추가 소속 / 겸직]` and `[이전 경력]` blocks for Google Contacts `biographies`."""
    concurrent = [o for o in additional if o.get("relation") == "concurrent" and o.get("company")]
    former = [o for o in additional if o.get("relation") == "former" and o.get("company")]
    blocks: list[str] = []
    if concurrent:
        lines = ["[추가 소속 / 겸직]"] + [_format_org_line(o) for o in concurrent]
        blocks.append("\n".join(lines))
    if former:
        lines = ["[이전 경력]"] + [_format_org_line(o) for o in former]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) if blocks else None


def resolve_multi_organizations(
    raw: dict[str, Any],
    domain_company_ids: set[str],
    matcher: Any,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """
    Resolve primary + additional organizations from:
      - explicit `raw.organizations[]` (e.g. Google People API input), OR
      - slash/pipe/newline-separated multi-org strings in `display_name` / `company`
    Returns (primary_org, additional_orgs).
    """
    candidates: list[dict[str, Any]] = []

    # Case A: Explicit structured `organizations` array on input
    raw_orgs = raw.get("organizations") or []
    if isinstance(raw_orgs, list) and len(raw_orgs) >= 1:
        for idx, ro in enumerate(raw_orgs):
            raw_co = (ro.get("company") or ro.get("name") or "").strip()
            if not raw_co:
                continue
            matched_co = matcher.lookup_company_name(raw_co)
            raw_title = (ro.get("job_title") or ro.get("title") or "").strip()
            matched_title = matcher.lookup_title_name(raw_title) if raw_title else None
            is_current = bool(ro.get("current", True))
            candidates.append(
                {
                    "company": matched_co["canonical_name"] if matched_co else raw_co,
                    "department": (ro.get("department") or "").strip() or None,
                    "job_title": matched_title["canonical_title"] if matched_title else (raw_title or None),
                    "is_current": is_current,
                    "matched_company_id": matched_co["id"] if matched_co else None,
                    "matched_title_id": matched_title["id"] if matched_title else None,
                    "_seniority": matched_title.get("seniority_level", 0) if matched_title else 0,
                    "_order": idx,
                }
            )
    else:
        # Case B: Detect multi-org delimiter ('/', '|', '겸') in display_name or company
        source_str = (raw.get("display_name") or "") + " " + (raw.get("company") or "")
        if any(sep in source_str for sep in ("/", "|", "겸")):
            segments = [s.strip() for s in MULTI_ORG_SPLIT_RE.split(source_str) if s.strip()]
            if len(segments) >= 2:
                seen_cids = set()
                for idx, seg in enumerate(segments):
                    co_hit = matcher.find_first_company_in_text(seg)
                    title_hit = matcher.find_first_title_in_text(seg)
                    if co_hit and co_hit["id"] not in seen_cids:
                        seen_cids.add(co_hit["id"])
                        candidates.append(
                            {
                                "company": co_hit["canonical_name"],
                                "department": None,
                                "job_title": title_hit["canonical_title"] if title_hit else None,
                                "is_current": True,
                                "matched_company_id": co_hit["id"],
                                "matched_title_id": title_hit["id"] if title_hit else None,
                                "_seniority": title_hit.get("seniority_level", 0) if title_hit else 0,
                                "_order": idx,
                            }
                        )

    if len(candidates) <= 1:
        return (None, [])

    # Score & sort candidates to pick the best Primary organization
    def _score(c: dict[str, Any]) -> tuple[int, int, int, int]:
        domain_match = 1 if (c["matched_company_id"] and c["matched_company_id"] in domain_company_ids) else 0
        current_flag = 1 if c["is_current"] else 0
        return (domain_match, current_flag, c["_seniority"], -c["_order"])

    candidates.sort(key=_score, reverse=True)

    primary_raw = candidates[0]
    primary = {
        "company": primary_raw["company"],
        "department": primary_raw["department"],
        "job_title": primary_raw["job_title"],
        "relation": "primary",
        "is_current": primary_raw["is_current"],
        "matched_company_id": primary_raw["matched_company_id"],
        "matched_title_id": primary_raw["matched_title_id"],
    }

    additional: list[dict[str, Any]] = []
    for sec in candidates[1:]:
        additional.append(
            {
                "company": sec["company"],
                "department": sec["department"],
                "job_title": sec["job_title"],
                "relation": "concurrent" if sec["is_current"] else "former",
                "is_current": sec["is_current"],
                "matched_company_id": sec["matched_company_id"],
                "matched_title_id": sec["matched_title_id"],
            }
        )

    return primary, additional
