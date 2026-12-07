"""
Sheetly Mobile — Chunked Batch LLM Normalizer (Gemini API + Deterministic Offline Mode)
Combines Step 1 pre-matched hints (Alias DB, Job Title DB, libphonenumber, Email Classifier,
2-Pass Clusterer) with chunked parallel LLM normalization and 1:1 ID post-validation.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from candidate_collector import CandidateCollector
from org_resolver import build_google_organizations_payload, build_org_notes_block
from place_classifier import classify_place_or_service
from reference_matcher import ReferenceMatcher, norm_key
from safety_guard import (
    assign_review_groups,
    classify_protected_contact,
    detect_multi_person_contact,
    detect_surname_only_title,
    extract_sort_prefix,
    find_safe_merge_candidates,
    is_it_hangul_nickname,
    is_stale_contact,
)

WESTERN_PREFIXES = {"mr.", "mr", "ms.", "ms", "mrs.", "mrs", "dr.", "dr", "prof.", "prof"}
WESTERN_SUFFIXES = {"jr.", "jr", "sr.", "sr", "ii", "iii", "phd", "ph.d.", "md", "m.d.", "cpa", "mba"}
BUSINESS_KEYWORDS = ("치과", "병원", "의원", "약국", "식당", "카페", "호텔", "센터", "예약", "고객센터", "대리운전", "택배", "부동산")
DEPARTMENT_SUFFIXES = ("사업부", "본부", "팀", "실", "부서", "파트", "그룹", "연구소", "지점", "센터", "부문", "Division", "Dept", "Team")
KO_TWO_CHAR_SURNAMES = {"남궁", "선우", "제갈", "황보", "사공", "독고", "서문"}
HANGUL_ONLY_RE = re.compile(r"^[가-힣]{2,4}$")


SYSTEM_INSTRUCTION = """You are Sheetly Mobile's Global Contact Normalization Engine.
Your job is to normalize messy contact records into clean, structured JSON.

STRICT RULES:
1. NEVER hallucinate a company name or job title that is not supported by the raw contact or the provided Step-1 prematched hints.
2. Preserve 1:1 `id` matching: every input `id` MUST appear exactly once in `results`.
3. Use `prematched_hints` (Alias DB, Email Domain DB, Job Title DB, libphonenumber, 2-Pass batch clusters) as authoritative grounding when present.
4. For ambiguous abbreviations (e.g. 'ㅅㅅ' with a free personal email), set `company` to null, keep the token in `notes` and `meta.unparsed_tokens`, and set `meta.confidence = "low"`, `meta.needs_review = true`.
5. For non-person entries (clinics, restaurants, services like '대리운전'), set `contact_type` to `"business_or_place"` or `"service"`, leave `family_name`/`given_name` null, and DO NOT parse '대리' inside '대리운전' as a job title.
6. Respect locale name order: East Asian (KR/JP/CN) is Family + Given; Western (US/EU) is Given + Family (extract honorific_prefix like 'Dr.' and name_suffix like 'Jr.'/'PhD').
7. Keep all unparsed contextual notes (e.g. '대학동기', '강남', '예약') in `notes` so zero user data is ever lost.

Return ONLY valid JSON with shape: {"results": [NormalizedContactOutput, ...]}.
"""


def _split_korean_name(token: str) -> tuple[str | None, str | None]:
    if not HANGUL_ONLY_RE.match(token):
        return None, None
    if len(token) >= 3 and token[:2] in KO_TWO_CHAR_SURNAMES:
        return token[:2], token[2:]
    return token[0], token[1:]


def _split_western_name(tokens: list[str]) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    prefix = None
    suffix = None
    core = list(tokens)
    if core and core[0].lower() in WESTERN_PREFIXES:
        prefix = core.pop(0)
    if core and core[-1].lower().rstrip(",") in WESTERN_SUFFIXES:
        suffix = core.pop(-1).rstrip(",")
    if not core:
        return prefix, None, None, None, suffix
    if len(core) == 1:
        return prefix, None, core[0], None, suffix
    if len(core) == 2:
        return prefix, core[1], core[0], None, suffix
    return prefix, core[-1], core[0], " ".join(core[1:-1]), suffix


def deterministic_normalize_one(
    item: dict[str, Any],
    options: dict[str, Any],
    title_alias_map: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Offline deterministic normalizer using Step-1 ReferenceMatcher hints + Do No Harm safety guardrails."""
    raw = item["raw"]
    signals: list[str] = []
    safety_flags: list[str] = []
    if item["phones"]:
        signals.append("libphonenumber")

    # === Safety Guardrail 1 & 2: Sort prefix + Protected contacts (Personal relation / Spam) ===
    display_raw = (raw.get("display_name") or "").strip()
    strip_sort = bool(options.get("strip_sort_prefixes", False))
    sort_prefix, display_after_sort = extract_sort_prefix(display_raw, strip_sort_prefixes=strip_sort)
    suggest_star = bool(sort_prefix)
    if sort_prefix:
        safety_flags.append("has_sort_prefix")

    if is_stale_contact(item.get("inferred_added_date"), raw.get("metadata_update_time")):
        safety_flags.append("stale_contact_5y_plus")

    protected = classify_protected_contact(raw)
    if protected:
        safety_flags.append(protected["safety_flag"])
        final_display = display_after_sort if strip_sort else display_raw
        return {
            "id": raw["id"],
            "contact_type": protected["contact_type"],
            "ios_contact_type": "person",
            "place_category": None,
            "detected_locale": "ko-KR",
            "honorific_prefix": None,
            "family_name": None,
            "given_name": None,
            "middle_name": None,
            "name_suffix": None,
            "nickname": raw.get("nickname") or None,
            "display_name": final_display,
            "company": None,
            "department": None,
            "job_title": None,
            "additional_organizations": [],
            "google_organizations_payload": [],
            "website": None,
            "company_hq_address": None,
            "phones": [{k: v for k, v in p.items() if k != "needs_country_hint"} for p in item["phones"]],
            "emails": [
                {
                    "label": e["label"],
                    "value": e["value"],
                    "domain": e["domain"],
                    "classification": e["classification"],
                }
                for e in item["emails"]
            ],
            "notes": raw.get("notes") or None,
            "inferred_added_date": item.get("inferred_added_date"),
            "meta": {
                "confidence": "high",
                "confidence_score": 0.96,
                "needs_review": False,
                "review_reason": None,
                "matched_company_id": None,
                "matched_title_id": None,
                "signals_used": list(dict.fromkeys(signals)),
                "unparsed_tokens": [],
                "safety_flags": safety_flags,
                "suggest_star": suggest_star,
            },
        }

    resolved_company = item["resolved_company"]
    resolved_title = item["resolved_title"]
    signals.extend(item["company_signals"])
    if resolved_title:
        signals.append("job_title_db")

    # Determine company name & job title (multi-org primary takes precedence when 2+ orgs exist)
    company_name = None
    matched_company_id = None
    job_title = resolved_title["canonical_title"] if resolved_title else (raw.get("job_title") or None)
    matched_title_id = resolved_title["id"] if resolved_title else None
    department = raw.get("department") or None

    multi_primary = item.get("multi_primary_org")
    additional_orgs = item.get("additional_organizations") or []
    domain_enrichment = item.get("domain_enrichment")

    if multi_primary:
        company_name = multi_primary["company"]
        matched_company_id = multi_primary.get("matched_company_id")
        if multi_primary.get("department"):
            department = multi_primary["department"]
        if multi_primary.get("job_title"):
            job_title = multi_primary["job_title"]
            matched_title_id = multi_primary.get("matched_title_id")
    elif resolved_company:
        company_name = resolved_company["canonical_name"]
        matched_company_id = resolved_company["id"]
    elif domain_enrichment and domain_enrichment.get("resolved_name"):
        company_name = domain_enrichment["resolved_name"]
    elif raw.get("company"):
        company_name = raw["company"].strip()
    elif item["batch_cluster_hint"]:
        company_name = item["batch_cluster_hint"]["shared_token"]
        signals.append("batch_cluster_pattern")

    # Check if ad-hoc business / shop / place / service contact
    place_info = classify_place_or_service(raw, item["phones"], item["emails"], resolved_title)
    place_category = place_info["place_category"] if place_info else None

    # Remaining tokens after removing matched company/title tokens
    consumed = set()
    if item["matched_company_token"]:
        consumed.add(norm_key(item["matched_company_token"]))
    if item["matched_title_token"]:
        consumed.add(norm_key(item["matched_title_token"]))

    remaining = [t for t in item["tokens"] if norm_key(t) not in consumed]

    # Extract inferred website, subdomain department hint, and local-part hints from corporate emails
    inferred_website = raw.get("website") or None
    email_subdomain_hint = None
    email_role_hint = None
    email_name_hint = None
    for e in item["emails"]:
        if not inferred_website and e.get("inferred_website"):
            inferred_website = e["inferred_website"]
        if not email_subdomain_hint and e.get("subdomain_hint"):
            email_subdomain_hint = e["subdomain_hint"]
        if not email_role_hint and e.get("role_hint"):
            email_role_hint = e["role_hint"]
        if not email_name_hint and e.get("inferred_name_hint"):
            email_name_hint = e["inferred_name_hint"]

    # Extract department if present
    still_remaining = []
    for tok in remaining:
        if not department and any(tok.endswith(suf) for suf in DEPARTMENT_SUFFIXES) and len(tok) >= 2:
            department = tok
        else:
            still_remaining.append(tok)
    if not department and email_subdomain_hint and len(email_subdomain_hint) >= 3:
        department = email_subdomain_hint.upper() if len(email_subdomain_hint) <= 3 else email_subdomain_hint.capitalize()

    # Ambiguous tokens not resolved
    ambig_tokens = []
    if not resolved_company and item["ambiguous_company_hits"]:
        ambig_tokens = [h["token"] for h in item["ambiguous_company_hits"]]
        still_remaining = [t for t in still_remaining if t not in ambig_tokens]

    # Classify person vs business/service & split name
    honorific_prefix = raw.get("honorific_prefix")
    family_name = raw.get("family_name")
    given_name = raw.get("given_name")
    middle_name = raw.get("middle_name")
    name_suffix = raw.get("name_suffix")
    nickname = raw.get("nickname") or None
    unparsed: list[str] = []

    # Strip sort prefix token from still_remaining so it doesn't corrupt name parsing
    if sort_prefix:
        clean_prefix = sort_prefix.strip()
        still_remaining = [
            re.sub(r"^" + re.escape(clean_prefix), "", t).strip()
            for t in still_remaining
        ]
        still_remaining = [t for t in still_remaining if t]

    if place_info:
        contact_type = place_info["contact_type"]
        clean_display = place_info["clean_name"]
        company_name = clean_display
        unparsed.extend(place_info["purpose_notes"])
        family_name = given_name = None
    else:
        contact_type = "person"
        # Safety Guardrail 3a: Check surname+title fused token (e.g. '김과장', '이대표')
        surname_title_hit = None
        if not (family_name and given_name) and title_alias_map:
            for idx, tok in enumerate(still_remaining):
                hit = detect_surname_only_title(tok, title_alias_map)
                if hit:
                    surname_title_hit = (idx, hit[0], hit[1])
                    break

        # Safety Guardrail 3b: Check IT Hangul nickname (e.g. '제이슨', '브라이언')
        it_nick_idx = None
        for idx, tok in enumerate(still_remaining):
            if is_it_hangul_nickname(tok):
                it_nick_idx = idx
                break

        # Try to identify Korean name token first
        ko_name_idx = None
        for idx, tok in enumerate(still_remaining):
            if (
                HANGUL_ONLY_RE.match(tok)
                and tok not in ("대학동기", "친구", "동창", "선배", "후배", "부부", "비서")
                and not is_it_hangul_nickname(tok)
            ):
                ko_name_idx = idx
                break

        if surname_title_hit is not None:
            idx, sur, t_obj = surname_title_hit
            still_remaining.pop(idx)
            family_name = sur
            given_name = None
            if not job_title:
                job_title = t_obj["canonical_title"]
                matched_title_id = t_obj["id"]
                signals.append("job_title_db")
            clean_display = f"{sur} {job_title}"
            safety_flags.append("surname_only_partial_name")
            unparsed.extend(still_remaining)
        elif it_nick_idx is not None and not (family_name and given_name):
            nick_tok = still_remaining.pop(it_nick_idx)
            nickname = nick_tok
            given_name = nick_tok
            family_name = None
            clean_display = nick_tok
            safety_flags.append("it_nickname_preserved")
            unparsed.extend(still_remaining)
        elif ko_name_idx is not None and not (family_name and given_name):
            name_tok = still_remaining.pop(ko_name_idx)
            family_name, given_name = _split_korean_name(name_tok)
            clean_display = name_tok
            # Check if any remaining token looks like an unregistered company (e.g. 'ABC')
            corp_domains = [e["domain"] for e in item["emails"] if e["classification"] == "corporate"]
            for tok in still_remaining:
                if not company_name and corp_domains and re.match(r"^[A-Za-z0-9가-힣&]+$", tok) and len(tok) >= 2:
                    company_name = tok
                else:
                    unparsed.append(tok)
        elif not (family_name and given_name) and still_remaining:
            # Western name fallback
            name_tokens = []
            for tok in still_remaining:
                if re.match(r"^[A-Za-z.\-,']+$", tok):
                    name_tokens.append(tok)
                else:
                    unparsed.append(tok)
            if name_tokens:
                honorific_prefix, family_name, given_name, middle_name, name_suffix = _split_western_name(name_tokens)
                clean_display = " ".join(p for p in [given_name, middle_name, family_name] if p)
            else:
                clean_display = display_raw or None
        else:
            clean_display = " ".join(p for p in [family_name, given_name] if p) or display_raw or None
            unparsed.extend(still_remaining)

    # Confidence & review flags
    needs_review = False
    review_reasons: list[str] = []
    confidence = "high"
    score = 0.95

    if ambig_tokens:
        confidence = "low"
        score = 0.45
        needs_review = True
        review_reasons.append(f"모호한 회사 약어({', '.join(ambig_tokens)})가 있어 확인이 필요합니다.")
        unparsed.extend(ambig_tokens)
    elif domain_enrichment and domain_enrichment.get("resolved_name") and not matched_company_id:
        d_conf = float(domain_enrichment.get("confidence", 0.0))
        if d_conf >= 0.88:
            confidence = "high"
            score = d_conf
        else:
            confidence = "medium"
            score = d_conf
            needs_review = True
            review_reasons.append(f"도메인 캐시로 '{company_name}'을 추정했습니다. 정식 상호 확인을 권장합니다.")
    elif company_name and not matched_company_id and contact_type == "person":
        confidence = "medium"
        score = 0.82
        needs_review = True
        review_reasons.append(f"회사명 '{company_name}'은 사전에 미등록된 회사입니다. 정식 상호 확인을 권장합니다.")
    if any(p.get("needs_country_hint") for p in item["phones"]):
        if confidence == "high":
            confidence = "medium"
            score = min(score, 0.78)
        needs_review = True
        review_reasons.append("국가번호가 없는 해외 로컬 전화번호로 추정되어 확인이 필요합니다.")

    # Safety Guardrail 4: Multi-person contact ('김철수 부부', '비서 박대리')
    if detect_multi_person_contact(raw, item["phones"]):
        safety_flags.append("multi_person_contact")
        needs_review = True
        if confidence == "high":
            confidence = "medium"
            score = min(score, 0.75)
        review_reasons.append("2명 이상의 연락처가 함께 저장되어 있을 수 있습니다(부부/비서 등). 분리 여부를 확인해 주세요.")

    # Preserve sort prefix on display_name when strip_sort_prefixes is False
    if sort_prefix and not strip_sort and clean_display and not clean_display.startswith(sort_prefix):
        clean_display = f"{sort_prefix}{clean_display}"

    # Build notes without losing original notes or unparsed context
    note_parts = []
    if raw.get("notes"):
        note_parts.append(str(raw["notes"]).strip())
    if ambig_tokens:
        note_parts.append(f"미확인 회사 약어: {', '.join(ambig_tokens)}")
    extra_unparsed = [u for u in unparsed if u not in ambig_tokens]
    if extra_unparsed and options.get("preserve_unparsed_in_notes", True):
        note_parts.append("보존 메모: " + ", ".join(extra_unparsed))

    # Append structured concurrent/former organizations block so Google Contacts UI / iOS / Android never loses them
    org_notes_block = build_org_notes_block(additional_orgs)
    if org_notes_block:
        note_parts.append(org_notes_block)

    primary_for_google = (
        {
            "company": company_name,
            "department": department,
            "job_title": job_title or (email_role_hint if email_role_hint in ("CEO", "CTO", "CFO", "COO", "CMO") else None),
            "is_current": True,
        }
        if company_name
        else None
    )
    google_orgs_payload = build_google_organizations_payload(primary_for_google, additional_orgs)

    # Detected locale
    detected_locale = "ko-KR"
    if item["hint_countries"]:
        c0 = item["hint_countries"][0]
        detected_locale = {"KR": "ko-KR", "JP": "ja-JP", "US": "en-US", "GB": "en-GB", "CN": "zh-CN"}.get(c0, "en-US")
    elif item["phones"] and item["phones"][0].get("country_code"):
        pc = item["phones"][0]["country_code"]
        detected_locale = {"KR": "ko-KR", "JP": "ja-JP", "US": "en-US", "GB": "en-GB", "CN": "zh-CN"}.get(pc, "en-US")

    return {
        "id": raw["id"],
        "contact_type": contact_type,
        "ios_contact_type": "organization" if contact_type in ("business_or_place", "service") else "person",
        "place_category": place_category,
        "detected_locale": detected_locale,
        "honorific_prefix": honorific_prefix,
        "family_name": family_name,
        "given_name": given_name,
        "middle_name": middle_name,
        "name_suffix": name_suffix,
        "nickname": nickname,
        "display_name": clean_display,
        "company": company_name,
        "department": department,
        "job_title": job_title or (email_role_hint if email_role_hint in ("CEO", "CTO", "CFO", "COO", "CMO") else None),
        "additional_organizations": additional_orgs,
        "google_organizations_payload": google_orgs_payload,
        "website": inferred_website,
        "company_hq_address": (domain_enrichment or {}).get("hq_address"),
        "phones": [
            {k: v for k, v in p.items() if k != "needs_country_hint"}
            for p in item["phones"]
        ],
        "emails": [
            {
                "label": e["label"],
                "value": e["value"],
                "domain": e["domain"],
                "classification": e["classification"],
                "inferred_website": e.get("inferred_website"),
                "subdomain_hint": e.get("subdomain_hint"),
                "role_hint": e.get("role_hint"),
                "inferred_name_hint": e.get("inferred_name_hint"),
            }
            for e in item["emails"]
        ],
        "notes": " | ".join(note_parts) if note_parts else None,
        "inferred_added_date": item.get("inferred_added_date"),
        "meta": {
            "confidence": confidence,
            "confidence_score": score,
            "needs_review": needs_review,
            "review_reason": " ".join(review_reasons) if review_reasons else None,
            "matched_company_id": matched_company_id,
            "matched_title_id": matched_title_id,
            "signals_used": list(dict.fromkeys(signals)),
            "unparsed_tokens": unparsed,
            "safety_flags": safety_flags,
            "suggest_star": suggest_star,
        },
    }


def _call_gemini_chunk(
    chunk: list[dict[str, Any]],
    model: str,
    api_key: str,
    options: dict[str, Any],
) -> list[dict[str, Any]]:
    """Call Gemini REST API with JSON response mode for a single chunk."""
    compact_payload = []
    for item in chunk:
        compact_payload.append(
            {
                "id": item["id"],
                "raw": item["raw"],
                "prematched_hints": {
                    "phones": item["phones"],
                    "emails": [
                        {
                            "value": e["value"],
                            "domain": e["domain"],
                            "classification": e["classification"],
                            "is_role_address": e["is_role_address"],
                            "inferred_website": e.get("inferred_website"),
                            "subdomain_hint": e.get("subdomain_hint"),
                            "role_hint": e.get("role_hint"),
                            "inferred_name_hint": e.get("inferred_name_hint"),
                        }
                        for e in item["emails"]
                    ],
                    "resolved_company": (
                        {
                            "id": item["resolved_company"]["id"],
                            "canonical_name": item["resolved_company"]["canonical_name"],
                            "canonical_name_en": item["resolved_company"].get("canonical_name_en"),
                        }
                        if item["resolved_company"]
                        else None
                    ),
                    "ambiguous_company_hits": item["ambiguous_company_hits"],
                    "resolved_title": (
                        {
                            "id": item["resolved_title"]["id"],
                            "canonical_title": item["resolved_title"]["canonical_title"],
                            "canonical_title_en": item["resolved_title"].get("canonical_title_en"),
                        }
                        if item["resolved_title"]
                        else None
                    ),
                    "excluded_non_titles": item["excluded_non_titles"],
                    "multi_primary_org": item.get("multi_primary_org"),
                    "additional_organizations": item.get("additional_organizations"),
                    "inferred_added_date": item.get("inferred_added_date"),
                    "domain_enrichment": item.get("domain_enrichment"),
                    "batch_cluster_hint": item["batch_cluster_hint"],
                },
            }
        )

    body = {
        "system_instruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": "Normalize this contact chunk:\n"
                        + json.dumps({"options": options, "contacts": compact_payload}, ensure_ascii=False)
                    }
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    text = data["candidates"][0]["content"]["parts"][0]["text"]
    parsed = json.loads(text)
    return parsed.get("results", [])


class BatchNormalizationEngine:
    def __init__(
        self,
        data_dir: Path,
        domain_cache: Any = None,
        candidate_collector: CandidateCollector | None = None,
    ) -> None:
        self.matcher = ReferenceMatcher(data_dir, domain_cache=domain_cache)
        self.candidate_collector = candidate_collector or CandidateCollector(data_dir / "candidates.sqlite")

    def normalize_batch(
        self,
        request: dict[str, Any],
        mode: str = "deterministic",
        model: str = "gemini-2.5-flash",
        chunk_size: int = 30,
        max_workers: int = 4,
    ) -> dict[str, Any]:
        contacts = request.get("contacts", [])
        options = request.get("options", {})
        default_country = request.get("default_country_code") or (
            "KR" if (request.get("default_locale") or request.get("locale") or "ko-KR").endswith("KR") else "US"
        )
        phone_format = options.get("phone_format", "national_if_local")
        enable_domain_enrichment = bool(options.get("enable_domain_enrichment", False))

        # Step 1: Pre-match + On-Demand Domain Cache + 2-Pass Cluster Analysis
        prematched = self.matcher.pre_match_batch(
            contacts,
            default_country=default_country,
            phone_format=phone_format,
            enable_domain_enrichment=enable_domain_enrichment,
        )

        # Step 2: Chunk & Normalize (parallel)
        chunks = [prematched[i : i + chunk_size] for i in range(0, len(prematched), chunk_size)]
        results_by_id: dict[str, dict[str, Any]] = {}

        if mode == "gemini":
            api_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY environment variable is required for --mode gemini")

            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = {
                    pool.submit(_call_gemini_chunk, ch, model, api_key, options): ch
                    for ch in chunks
                }
                for fut in as_completed(futures):
                    ch = futures[fut]
                    try:
                        chunk_results = fut.result()
                        for r in chunk_results:
                            if r.get("id"):
                                results_by_id[r["id"]] = r
                    except (urllib.error.URLError, KeyError, json.JSONDecodeError) as exc:
                        # Partial failure fallback: never drop contacts
                        for item in ch:
                            fb = deterministic_normalize_one(item, options, self.matcher.title_alias_map)
                            fb["meta"]["needs_review"] = True
                            fb["meta"]["review_reason"] = f"LLM 청크 호출 실패로 1차 규칙 결과로 대체됨: {exc}"
                            results_by_id[item["id"]] = fb
        else:
            for item in prematched:
                results_by_id[item["id"]] = deterministic_normalize_one(item, options, self.matcher.title_alias_map)

        # Step 3: Post-validation (strict 1:1 ID order preservation)
        ordered_results: list[dict[str, Any]] = []
        for item in prematched:
            cid = item["id"]
            if cid in results_by_id:
                ordered_results.append(results_by_id[cid])
            else:
                fb = deterministic_normalize_one(item, options, self.matcher.title_alias_map)
                fb["meta"]["needs_review"] = True
                fb["meta"]["review_reason"] = "LLM 응답에서 누락되어 1차 규칙 결과로 복구됨"
                ordered_results.append(fb)

        # Step 4: Safe Duplicate / Career-Change Detection & Review Group Assignment
        merge_candidates = find_safe_merge_candidates(ordered_results)
        req_locale = request.get("default_locale") or request.get("locale") or (
            "ko-KR" if default_country == "KR" else "en-US"
        )
        groups_plan = assign_review_groups(ordered_results, merge_candidates, locale=req_locale)

        # Step 5: Zero-PII Self-Growing Candidate Collection (opt-out via collect_anonymous_candidates=False)
        candidates_collected = 0
        if options.get("collect_anonymous_candidates", True) and self.candidate_collector is not None:
            anon_user = str(request.get("user_id") or request.get("request_id") or "anonymous")
            candidates_collected = self.candidate_collector.ingest_batch_results(
                ordered_results,
                user_id=anon_user,
                locale=req_locale,
            )

        high = sum(1 for r in ordered_results if r["meta"]["confidence"] == "high")
        med = sum(1 for r in ordered_results if r["meta"]["confidence"] == "medium")
        low = sum(1 for r in ordered_results if r["meta"]["confidence"] == "low")
        review = sum(1 for r in ordered_results if r["meta"]["needs_review"])

        return {
            "request_id": request.get("request_id", f"req_{uuid.uuid4().hex[:8]}"),
            "job_id": f"job_{uuid.uuid4().hex[:8]}",
            "status": "completed",
            "engine_mode": mode,
            "summary": {
                "total": len(ordered_results),
                "high_confidence": high,
                "medium_confidence": med,
                "low_confidence": low,
                "needs_review_count": review,
                "duplicate_merge_count": len(merge_candidates),
                "candidates_collected": candidates_collected,
            },
            "duplicate_merge_candidates": merge_candidates,
            "google_contact_groups_plan": groups_plan,
            "results": ordered_results,
        }
