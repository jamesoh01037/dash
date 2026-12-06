"""
Sheetly Mobile — Ad-Hoc Business / Shop / Place / Service Classifier (v2.2)

Handles contacts entered on the spot with only a shop/company name and phone number
(e.g. '봉피양 방이점', '서초 단골 세탁소', '삼성서비스센터 1588-3366', 'Blue Bottle Coffee Gangnam').

Principles:
  1. Never split shop/place names into `family_name` / `given_name` (keep both null).
  2. Preserve branch/location tokens in the shop name ('봉피양 방이점', '강남 세브란스 치과')
     so multiple branches remain distinguishable, and move only purpose words ('예약', '배달', '문의') to `notes`.
  3. Assign `place_category` for Google Contacts auto-labeling and `ios_contact_type = 'organization'`.
"""

from __future__ import annotations

import re
from typing import Any

CATEGORY_KEYWORDS: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "service",
        "delivery_transport",
        ("대리운전", "택배", "퀵서비스", "화물", "이사", "용달", "콜택시", "delivery", "courier", "taxi"),
    ),
    (
        "service",
        "customer_service",
        ("고객센터", "서비스센터", "상담센터", "콜센터", "대표번호", "helpdesk", "support", "service center"),
    ),
    (
        "business_or_place",
        "medical",
        (
            "치과", "병원", "의원", "소아과", "내과", "피부과", "안과", "정형외과", "산부인과", "이비인후과",
            "한의원", "약국", "동물병원", "clinic", "dental", "hospital", "pharmacy",
        ),
    ),
    (
        "business_or_place",
        "food_cafe",
        (
            "식당", "맛집", "카페", "커피", "베이커리", "빵집", "치킨", "피자", "초밥", "스시",
            "고깃집", "국밥", "분식", "레스토랑", "와인바", "이자카야", "cafe", "coffee", "restaurant", "bakery", "bistro",
        ),
    ),
    (
        "business_or_place",
        "living_service",
        (
            "세탁소", "미용실", "헤어샵", "네일샵", "카센터", "정비소", "인테리어", "철물점", "열쇠",
            "꽃집", "사진관", "헬스장", "필라테스", "요가", "학원", "어린이집", "유치원",
            "salon", "gym", "laundry", "repair", "studio",
        ),
    ),
    (
        "business_or_place",
        "real_estate_finance",
        ("부동산", "공인중개사", "영업점", "realty", "estate"),
    ),
    (
        "business_or_place",
        "lodging_travel",
        ("호텔", "리조트", "펜션", "모텔", "게스트하우스", "렌터카", "hotel", "resort"),
    ),
    (
        "business_or_place",
        "retail_store",
        ("마트", "편의점", "백화점", "아울렛", "대리점", "본점", "직영점", "점", "store", "shop", "market"),
    ),
]

PURPOSE_TOKENS = {"예약", "배달", "문의", "주차", "상담", "주문", "접수", "reservation", "delivery", "booking"}
KO_PERSON_NAME_RE = re.compile(r"^[가-힣]{2,4}$")


def classify_place_or_service(
    raw: dict[str, Any],
    phones: list[dict[str, Any]],
    emails: list[dict[str, Any]],
    resolved_title: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """
    Detect whether a contact is an ad-hoc business/place/service rather than a person.
    Returns None if it looks like a person; otherwise returns:
      {contact_type, place_category, clean_name, purpose_notes}
    """
    # If explicit family+given name or a clear job title exists, treat as a person
    if raw.get("family_name") and raw.get("given_name"):
        return None
    if resolved_title is not None:
        return None

    display = (raw.get("display_name") or raw.get("company") or "").strip()
    if not display:
        return None
    display_lower = display.lower()

    matched_type: str | None = None
    matched_category: str | None = None

    # 1. Keyword match (check specific categories first; '점' only as suffix like '방이점', '강남역점')
    for ctype, cat, keywords in CATEGORY_KEYWORDS:
        for kw in keywords:
            if kw == "점":
                if re.search(r"[가-힣]{2,}점(?:\s|$)", display):
                    matched_type, matched_category = ctype, cat
                    break
            elif kw in display_lower:
                matched_type, matched_category = ctype, cat
                break
        if matched_type:
            break

    # 2. Role-based email address (info@, support@, sales@) without person name
    if not matched_type and any(e.get("is_role_address") for e in emails):
        matched_type, matched_category = "business_or_place", "customer_service"

    # 3. Phone signal: 1588/1577 (SHARED_COST), 080/1-800 (TOLL_FREE), or landline (FIXED_LINE)
    #    when display_name is NOT a 2-4 char Korean personal name
    if not matched_type and phones:
        ptypes = {p.get("phone_type") for p in phones}
        if "SHARED_COST" in ptypes or "TOLL_FREE" in ptypes:
            matched_type, matched_category = "service", "customer_service"
        elif "FIXED_LINE" in ptypes and not KO_PERSON_NAME_RE.match(display) and not emails:
            matched_type, matched_category = "business_or_place", "general_business"

    if not matched_type:
        return None

    # Clean purpose-only trailing tokens ('예약', '배달', '문의') while preserving branch/location names!
    tokens = display.split()
    kept: list[str] = []
    purpose_notes: list[str] = []
    for tok in tokens:
        if tok.lower() in PURPOSE_TOKENS:
            purpose_notes.append(tok)
        else:
            kept.append(tok)

    clean_name = " ".join(kept).strip() or display
    return {
        "contact_type": matched_type,
        "place_category": matched_category,
        "clean_name": clean_name,
        "purpose_notes": purpose_notes,
    }
