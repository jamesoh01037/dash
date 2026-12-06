"""
Sheetly Mobile — "Do No Harm" Safety Guardrails (v2.3)

Protects edge-case contacts that AI must NOT destructively normalize:
  1. Personal relations / family / neighbors / rooms ('엄마', '민수 엄마', '402호', '집주인')
  2. Spam / blocked numbers ('받지마', '스팸', '광고', 'Do Not Answer')
  3. User-intentional sort prefixes ('★', '001 ', 'AAA ') -> preserve by default, suggest Star
  4. Surname+title only ('김과장') & Korean IT English nicknames ('토스 제이슨', '카카오 브라이언')
  5. Multi-person contacts ('김철수 부부', '비서 박대리') -> flag for review without splitting
  6. Safe duplicate / career-change detection -> ONLY on exact E.164 phone OR email match (never name-only!)
  7. Stale contact flagging (5+ years old)
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any

SPAM_KEYWORDS = (
    "받지마", "받지말것", "스팸", "광고", "차단", "사기", "보이스피싱", "대출광고",
    "spam", "scam", "do not answer", "blocked", "telemarketer",
)

PERSONAL_RELATION_EXACT = {
    "엄마", "어머니", "어머님", "아빠", "아버지", "아버님",
    "큰형", "작은형", "형", "형님", "누나", "큰누나", "언니", "오빠", "동생", "여동생", "남동생",
    "장인", "장인어른", "장모", "장모님", "시어머니", "시어머님", "시아버지", "시아버님",
    "할머니", "할아버지", "외할머니", "외할아버지", "삼촌", "외삼촌", "이모", "고모", "큰아빠", "작은아빠",
    "아내", "와이프", "남편", "신랑", "여보", "자기", "집주인", "경비실", "관리실", "옆집", "윗집", "아랫집",
    "mom", "mommy", "dad", "daddy", "wife", "husband", "landlord", "home",
}
PERSONAL_RELATION_SUFFIX_RE = re.compile(r"(?:엄마|아빠|어머니|아버지|부인|남편|집주인|아주머니|아저씨|할머니|할아버지)$")
ROOM_OR_UNIT_RE = re.compile(r"^(?:\d{1,4}\s*동\s*)?\d{2,4}\s*호(?:\s|$)")

SORT_PREFIX_RE = re.compile(r"^([★☆♥♡●■▲♦!@#$*_]+|\d{2,3}\s+|AAA\s+|AA\s+)", re.IGNORECASE)

MULTI_PERSON_KEYWORDS = ("부부", "비서", "배우자", "couple", "secretary", "assistant")

# Common Korean 1-char surnames (top ~50 covering >97% of Korean population)
KO_COMMON_SURNAMES = set(
    "김이박최정강조윤장임한오서신권황안송전홍유고문양손배백허남심노하곽성차주우구신임전민유류진지엄채원천방공현함변염여추"
)

# Common Western/IT nicknames written in Hangul (never split into Korean family+given!)
HANGUL_IT_NICKNAMES = {
    "제이슨", "브라이언", "찰리", "케빈", "데이비드", "데이빗", "다니엘", "마이클", "마이크", "크리스",
    "알렉스", "앤드류", "앤디", "벤", "벤자민", "에릭", "에단", "라이언", "제이크", "제임스", "존", "조쉬",
    "저스틴", "카일", "레오", "리암", "루카스", "루크", "마크", "매튜", "맥스", "네이선", "닉", "노아",
    "올리버", "오스카", "폴", "피터", "레이", "리차드", "로버트", "샘", "션", "사이먼", "스티브", "스티븐",
    "토마스", "톰", "토니", "빅터", "윌", "윌리엄", "앨리스", "에이미", "안나", "벨라", "클로이", "클레어",
    "엘라", "에밀리", "엠마", "에바", "그레이스", "한나", "헤일리", "아이린", "제인", "제니", "제시카",
    "줄리아", "케이트", "켈리", "로라", "릴리", "루시", "메리", "미아", "올리비아", "레이첼", "사라",
    "소피아", "스텔라", "수잔", "빅토리아", "비비안", "조이", "엘리", "제이", "케이", "로빈", "테드", "해리",
}


def classify_protected_contact(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Detect spam/blocked or personal-relation contacts that must be preserved untouched."""
    display = (raw.get("display_name") or "").strip()
    if not display:
        return None
    low = display.lower()

    # Strip sort prefix temporarily only for classification check
    check_text = SORT_PREFIX_RE.sub("", display).strip()
    check_low = check_text.lower()

    if any(kw in low for kw in SPAM_KEYWORDS):
        return {
            "contact_type": "blocked_or_spam",
            "safety_flag": "protected_spam_or_blocked",
            "display_name": display,
        }

    if (
        check_low in PERSONAL_RELATION_EXACT
        or PERSONAL_RELATION_SUFFIX_RE.search(check_text)
        or ROOM_OR_UNIT_RE.match(check_text)
    ):
        return {
            "contact_type": "personal_relation",
            "safety_flag": "protected_personal_relation",
            "display_name": display,
        }

    return None


def extract_sort_prefix(display_name: str, strip_sort_prefixes: bool = False) -> tuple[str | None, str]:
    """Detect user-intentional sort prefixes ('★', '001 ', 'AAA ')."""
    s = (display_name or "").strip()
    m = SORT_PREFIX_RE.match(s)
    if not m:
        return None, s
    prefix = m.group(1)
    rest = s[m.end() :].strip()
    if strip_sort_prefixes:
        return prefix, rest
    return prefix, s


def detect_surname_only_title(token: str, title_alias_map: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Detect Korean surname + title fused in one token (e.g. '김과장', '이대표', '박변호사')."""
    if len(token) < 3 or token[0] not in KO_COMMON_SURNAMES:
        return None
    rest = token[1:]
    k = re.sub(r"[\s\-_().·•]", "", rest.lower())
    if k in title_alias_map:
        return token[0], title_alias_map[k]
    return None


def is_it_hangul_nickname(token: str) -> bool:
    return token.strip() in HANGUL_IT_NICKNAMES


def detect_multi_person_contact(raw: dict[str, Any], phones: list[dict[str, Any]]) -> bool:
    blob = f"{raw.get('display_name') or ''} {raw.get('notes') or ''}".lower()
    if any(kw in blob for kw in MULTI_PERSON_KEYWORDS):
        return True
    return False


def is_stale_contact(inferred_added_date: dict[str, Any] | None, metadata_update_time: str | None, years: int = 5) -> bool:
    today = datetime.now(timezone.utc).date()
    ref_str = (inferred_added_date or {}).get("date") or metadata_update_time
    if not ref_str or len(ref_str) < 4:
        return False
    try:
        ref_year = int(ref_str[:4])
        ref_month = int(ref_str[5:7]) if len(ref_str) >= 7 else 1
        ref_day = int(ref_str[8:10]) if len(ref_str) >= 10 else 1
        ref_dt = date(ref_year, ref_month, ref_day)
    except ValueError:
        return False
    return (today - ref_dt).days >= years * 365


def find_safe_merge_candidates(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Strictly find duplicate / career-change merge candidates ONLY when normalized E.164 phone
    OR lowercase email matches across 2+ contacts. NEVER merges on name-only similarity!
    """
    phone_to_ids: dict[str, list[str]] = defaultdict(list)
    email_to_ids: dict[str, list[str]] = defaultdict(list)
    by_id = {r["id"]: r for r in results}

    for r in results:
        cid = r["id"]
        for p in r.get("phones") or []:
            if p.get("e164"):
                phone_to_ids[p["e164"]].append(cid)
        for e in r.get("emails") or []:
            if e.get("value"):
                email_to_ids[e["value"].lower()].append(cid)

    # Union pairs sharing phone or email
    seen_groups: set[tuple[str, ...]] = set()
    candidates: list[dict[str, Any]] = []

    def _register(ids: list[str], matched_on: str, matched_value: str) -> None:
        uniq = tuple(dict.fromkeys(ids))
        if len(uniq) < 2 or uniq in seen_groups:
            return
        seen_groups.add(uniq)
        companies = {
            by_id[i].get("company")
            for i in uniq
            if by_id[i].get("company")
        }
        merge_type = "career_change_or_concurrent" if len(companies) >= 2 else "exact_duplicate"
        candidates.append(
            {
                "contact_ids": list(uniq),
                "matched_on": matched_on,
                "matched_value": matched_value,
                "merge_type": merge_type,
                "companies_involved": sorted(companies),
                "recommendation": (
                    "동일인의 이직/겸직으로 보입니다. 최신 회사를 대표 소속으로 두고 기존 회사는 [이전 경력]으로 병합하세요."
                    if merge_type == "career_change_or_concurrent"
                    else "동일한 연락처의 중복 항목입니다. 하나로 병합하는 것을 권장합니다."
                ),
            }
        )

    for e164, ids in phone_to_ids.items():
        if len(ids) >= 2:
            _register(ids, "phone_e164", e164)
    for email, ids in email_to_ids.items():
        if len(ids) >= 2:
            _register(ids, "email", email)

    return candidates


GROUP_LABELS = {
    "ko": {
        "needs_review": "Sheetly / 확인 필요",
        "duplicates": "Sheetly / 중복·이직 확인",
        "stale": "Sheetly / 오래된 연락처",
        "spam": "Sheetly / 스팸·차단",
    },
    "en": {
        "needs_review": "Sheetly / Needs Review",
        "duplicates": "Sheetly / Duplicates & Job Changes",
        "stale": "Sheetly / Stale Contacts (5y+)",
        "spam": "Sheetly / Spam & Blocked",
    },
}


def assign_review_groups(
    results: list[dict[str, Any]],
    merge_candidates: list[dict[str, Any]],
    locale: str = "ko-KR",
) -> list[dict[str, Any]]:
    """
    Assign each contact's `suggested_groups` and build a batch `google_contact_groups_plan`
    ready for Google People API `contactGroups.create` + `contactGroups.members.modify`.
    """
    lang = "ko" if (locale or "").lower().startswith("ko") else "en"
    labels = GROUP_LABELS[lang]

    dup_ids: set[str] = set()
    for mc in merge_candidates:
        dup_ids.update(mc.get("contact_ids", []))

    group_members: dict[str, list[str]] = {
        "needs_review": [],
        "duplicates": [],
        "stale": [],
        "spam": [],
    }

    for r in results:
        cid = r["id"]
        meta = r.get("meta") or {}
        flags = set(meta.get("safety_flags") or [])
        assigned: list[str] = []

        if meta.get("needs_review"):
            assigned.append(labels["needs_review"])
            group_members["needs_review"].append(cid)
        if cid in dup_ids:
            assigned.append(labels["duplicates"])
            group_members["duplicates"].append(cid)
        if "stale_contact_5y_plus" in flags:
            assigned.append(labels["stale"])
            group_members["stale"].append(cid)
        if r.get("contact_type") == "blocked_or_spam":
            assigned.append(labels["spam"])
            group_members["spam"].append(cid)

        r["suggested_groups"] = assigned

    plan: list[dict[str, Any]] = []
    for key in ("needs_review", "duplicates", "stale", "spam"):
        ids = group_members[key]
        if ids:
            plan.append(
                {
                    "group_key": key,
                    "group_name": labels[key],
                    "contact_ids": ids,
                    "count": len(ids),
                }
            )
    return plan
