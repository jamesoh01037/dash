"""
Sheetly Mobile — Contact Entry / First-Met Date Inference Module (v2.1)

Google People API does not expose `createTime` (only `metadata.sources[].updateTime`).
This module infers the earliest likely entry / first-met date by combining:
  1. Existing Google Contacts `events` ('Added' / 'First Met') — preserved as authoritative
  2. External interaction dates (optional Gmail first message / Google Calendar first meeting)
  3. Dates parsed from `notes` / `biographies` and `groups` / `memberships` (e.g. 'Imported on 2023-11-12', '2024.05.12 CES')
  4. Google Contacts `metadata_update_time` (upper bound on true creation time)

Outputs both the inferred date and a ready-to-write Google People API `events` payload.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any

# Full date patterns: 2024-05-12, 2024.5.12, 2024/05/12, 2024년 5월 12일
FULL_DATE_RE = re.compile(
    r"(?<!\d)(20[0-2]\d|199\d)\s*[.\-/년]\s*(0?[1-9]|1[0-2])\s*[.\-/월]\s*(0?[1-9]|[12]\d|3[01])(?:\s*일)?(?!\d)"
)
# Short 2-digit year: 24.05.12, 24/5/3
SHORT_DATE_RE = re.compile(
    r"(?<!\d)([0-2]\d)\s*[.\-/]\s*(0?[1-9]|1[0-2])\s*[.\-/]\s*(0?[1-9]|[12]\d|3[01])(?!\d)"
)
# Year-month: 2024.05, 2024-05, 2024년 5월
YEAR_MONTH_RE = re.compile(
    r"(?<!\d)(20[0-2]\d)\s*[.\-/년]\s*(0?[1-9]|1[0-2])(?:\s*월)?(?![.\-/0-9])"
)
# ISO timestamp: 2025-03-14T09:12:33Z
ISO_DATE_RE = re.compile(r"^(20[0-2]\d|199\d)-(\d{2})-(\d{2})")

ADDED_EVENT_LABELS = {"added", "first met", "first met / added", "등록일", "입력일", "첫 만남"}


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        dt = date(y, m, d)
    except ValueError:
        return None
    today = datetime.now(timezone.utc).date()
    if dt.year < 1995 or dt > date(today.year, today.month, today.day):
        return None
    return dt


def _parse_iso_date(iso_str: str | None) -> date | None:
    if not iso_str:
        return None
    m = ISO_DATE_RE.match(iso_str.strip())
    if not m:
        return None
    return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _extract_dates_from_text(text: str, source: str) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    if not text:
        return candidates

    for m in FULL_DATE_RE.finditer(text):
        dt = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if dt:
            candidates.append({"date": dt, "precision": "day", "source": source, "confidence": 0.90})

    if not candidates:
        for m in SHORT_DATE_RE.finditer(text):
            yr = 2000 + int(m.group(1))
            dt = _safe_date(yr, int(m.group(2)), int(m.group(3)))
            if dt:
                candidates.append({"date": dt, "precision": "day", "source": source, "confidence": 0.82})

    if not candidates:
        for m in YEAR_MONTH_RE.finditer(text):
            dt = _safe_date(int(m.group(1)), int(m.group(2)), 1)
            if dt:
                candidates.append({"date": dt, "precision": "month", "source": source, "confidence": 0.78})

    return candidates


def _to_google_event_payload(dt: date, precision: str) -> dict[str, Any]:
    date_obj: dict[str, int] = {"year": dt.year, "month": dt.month}
    if precision == "day":
        date_obj["day"] = dt.day
    return {
        "date": date_obj,
        "type": "other",
        "formattedType": "First Met / Added",
    }


def infer_added_date(contact: dict[str, Any]) -> dict[str, Any] | None:
    """Infer earliest entry / first-met date from contact metadata, notes, groups, and optional Gmail/Calendar dates."""
    # 1. Check if an authoritative 'Added' / 'First Met' event already exists
    for ev in contact.get("events") or []:
        label = (ev.get("formattedType") or ev.get("type") or "").strip().lower()
        if label in ADDED_EVENT_LABELS and isinstance(ev.get("date"), dict):
            d = ev["date"]
            dt = _safe_date(int(d.get("year", 0)), int(d.get("month", 1)), int(d.get("day", 1)))
            if dt:
                prec = "day" if d.get("day") else "month"
                return {
                    "date": dt.isoformat() if prec == "day" else f"{dt.year:04d}-{dt.month:02d}",
                    "precision": prec,
                    "source": "existing_event",
                    "confidence": 0.99,
                    "google_event_payload": _to_google_event_payload(dt, prec),
                }

    candidates: list[dict[str, Any]] = []

    # 2. Optional Gmail / Google Calendar earliest interaction dates
    gmail_dt = _parse_iso_date(contact.get("first_email_date"))
    if gmail_dt:
        candidates.append({"date": gmail_dt, "precision": "day", "source": "gmail_first_message", "confidence": 0.96})

    cal_dt = _parse_iso_date(contact.get("first_calendar_date"))
    if cal_dt:
        candidates.append({"date": cal_dt, "precision": "day", "source": "calendar_first_meeting", "confidence": 0.96})

    # 3. Notes / biographies dates
    candidates.extend(_extract_dates_from_text(str(contact.get("notes") or ""), "notes_date"))

    # 4. Group / label dates (e.g. 'Imported on 2023-11-12', '2024.01 CES')
    for grp in contact.get("groups") or []:
        candidates.extend(_extract_dates_from_text(str(grp), "group_label_date"))

    # 5. Google People API metadata.sources[].updateTime (upper bound on true creation time)
    upd_dt = _parse_iso_date(contact.get("metadata_update_time"))
    if upd_dt:
        candidates.append({"date": upd_dt, "precision": "day", "source": "google_update_time", "confidence": 0.72})

    if not candidates:
        return None

    # Earliest date wins (updateTime can only be >= true creation time)
    candidates.sort(key=lambda c: (c["date"], -c["confidence"]))
    best = candidates[0]
    dt: date = best["date"]
    prec: str = best["precision"]

    return {
        "date": dt.isoformat() if prec == "day" else f"{dt.year:04d}-{dt.month:02d}",
        "precision": prec,
        "source": best["source"],
        "confidence": best["confidence"],
        "google_event_payload": _to_google_event_payload(dt, prec),
    }
