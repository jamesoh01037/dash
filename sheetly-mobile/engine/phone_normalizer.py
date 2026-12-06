"""
Sheetly Mobile — Phone Number Normalizer
Uses Google's `phonenumbers` (libphonenumber) when installed, with a clean
zero-dependency fallback for offline prototype testing.
"""

from __future__ import annotations

import re
from typing import Any

try:
    import phonenumbers
    from phonenumbers import PhoneNumberFormat, PhoneNumberType, geocoder

    HAS_LIBPHONENUMBER = True
except ImportError:
    HAS_LIBPHONENUMBER = False


# Korean international carrier prefixes -> '+'
KR_IDD_PREFIX_RE = re.compile(r"^(001|002|00700|00365|00770|00)\-?")


def _clean_raw_phone(raw: str) -> str:
    s = raw.strip()
    # Replace Korean international call prefixes (e.g. 001-1-415-... -> +1-415-...)
    if not s.startswith("+"):
        m = KR_IDD_PREFIX_RE.match(s)
        if m and len(re.sub(r"\D", "", s)) >= 11:
            s = "+" + s[m.end() :]
    return s


def _map_lib_type(ptype: Any) -> str:
    if not HAS_LIBPHONENUMBER:
        return "UNKNOWN"
    mapping = {
        PhoneNumberType.MOBILE: "MOBILE",
        PhoneNumberType.FIXED_LINE: "FIXED_LINE",
        PhoneNumberType.FIXED_LINE_OR_MOBILE: "FIXED_LINE_OR_MOBILE",
        PhoneNumberType.VOIP: "VOIP",
        PhoneNumberType.TOLL_FREE: "TOLL_FREE",
    }
    return mapping.get(ptype, "UNKNOWN")


def _fallback_parse(raw: str, default_country: str, hint_countries: list[str] | None = None) -> dict[str, Any]:
    """Zero-dependency fallback when `phonenumbers` package is not installed."""
    cleaned = _clean_raw_phone(raw)
    digits = re.sub(r"\D", "", cleaned)
    has_plus = cleaned.startswith("+")

    # 1. Explicit international '+' prefix
    if has_plus:
        if digits.startswith("82"):
            nat = "0" + digits[2:] if not digits[2:].startswith("0") else digits[2:]
            return _format_kr_local(nat, raw)
        if digits.startswith("1") and len(digits) == 11:
            n = digits[1:]
            return {
                "value": f"+1 {n[:3]}-{n[3:6]}-{n[6:]}",
                "e164": f"+{digits}",
                "country_code": "US",
                "phone_type": "TOLL_FREE" if n[:3] in ("800", "888", "877", "866", "855", "844", "833") else "FIXED_LINE_OR_MOBILE",
                "is_valid": True,
                "needs_country_hint": False,
            }
        if digits.startswith("81") and len(digits) in (11, 12):
            n = digits[2:]
            ptype = "MOBILE" if n[:2] in ("90", "80", "70") else "FIXED_LINE"
            return {
                "value": f"+81 {n[:2]}-{n[2:6]}-{n[6:]}" if len(n) == 10 else f"+81 {n}",
                "e164": f"+{digits}",
                "country_code": "JP",
                "phone_type": ptype,
                "is_valid": True,
                "needs_country_hint": False,
            }
        if digits.startswith("86") and len(digits) == 13 and digits[2] == "1":
            n = digits[2:]
            return {
                "value": f"+86 {n[:3]}-{n[3:7]}-{n[7:]}",
                "e164": f"+{digits}",
                "country_code": "CN",
                "phone_type": "MOBILE",
                "is_valid": True,
                "needs_country_hint": False,
            }
        if digits.startswith("44") and len(digits) in (11, 12):
            n = digits[2:]
            return {
                "value": f"+44 {n}",
                "e164": f"+{digits}",
                "country_code": "GB",
                "phone_type": "MOBILE" if n.startswith("7") else "FIXED_LINE",
                "is_valid": True,
                "needs_country_hint": False,
            }
        return {
            "value": f"+{digits}",
            "e164": f"+{digits}",
            "country_code": None,
            "phone_type": "UNKNOWN",
            "is_valid": len(digits) >= 8,
            "needs_country_hint": False,
        }

    # 2. Local number without '+' prefix
    if default_country == "KR":
        kr = _format_kr_local(digits, raw)
        if kr["is_valid"]:
            return kr

    # 3. Prefix-less overseas candidate detection (e.g. 090-1234-5678 -> JP, 415-555-1234 -> US)
    hints = hint_countries or []
    if len(digits) == 11 and digits[:3] in ("090", "080") and ("JP" in hints or digits.startswith("090")):
        n = digits[1:]
        return {
            "value": f"+81 {n[:2]}-{n[2:6]}-{n[6:]}",
            "e164": f"+81{n}",
            "country_code": "JP",
            "phone_type": "MOBILE",
            "is_valid": True,
            "needs_country_hint": "JP" not in hints,
        }
    if len(digits) == 10 and not digits.startswith("0"):
        return {
            "value": f"+1 {digits[:3]}-{digits[3:6]}-{digits[6:]}",
            "e164": f"+1{digits}",
            "country_code": "US",
            "phone_type": "FIXED_LINE_OR_MOBILE",
            "is_valid": True,
            "needs_country_hint": "US" not in hints,
        }
    if len(digits) == 11 and digits[0] == "1" and digits[1] in "3456789":
        return {
            "value": f"+86 {digits[:3]}-{digits[3:7]}-{digits[7:]}",
            "e164": f"+86{digits}",
            "country_code": "CN",
            "phone_type": "MOBILE",
            "is_valid": True,
            "needs_country_hint": "CN" not in hints,
        }

    return {
        "value": raw.strip(),
        "e164": None,
        "country_code": default_country,
        "phone_type": "UNKNOWN",
        "is_valid": False,
        "needs_country_hint": True,
    }


def _format_kr_local(digits: str, raw: str) -> dict[str, Any]:
    if len(digits) == 8 and digits[:4] in (
        "1544", "1566", "1577", "1588", "1599",
        "1600", "1644", "1661", "1666", "1670", "1688",
        "1800", "1811", "1855", "1877", "1899",
    ):
        return {
            "value": f"{digits[:4]}-{digits[4:]}",
            "e164": f"+82{digits}",
            "country_code": "KR",
            "phone_type": "SHARED_COST",
            "is_valid": True,
            "needs_country_hint": False,
        }
    if len(digits) == 11 and digits.startswith("010"):
        return {
            "value": f"{digits[:3]}-{digits[3:7]}-{digits[7:]}",
            "e164": f"+82{digits[1:]}",
            "country_code": "KR",
            "phone_type": "MOBILE",
            "is_valid": True,
            "needs_country_hint": False,
        }
    if len(digits) == 11 and digits.startswith("070"):
        return {
            "value": f"{digits[:3]}-{digits[3:7]}-{digits[7:]}",
            "e164": f"+82{digits[1:]}",
            "country_code": "KR",
            "phone_type": "VOIP",
            "is_valid": True,
            "needs_country_hint": False,
        }
    if len(digits) in (10, 11) and digits.startswith("080"):
        mid = 3 if len(digits) == 10 else 4
        return {
            "value": f"{digits[:3]}-{digits[3:3+mid]}-{digits[3+mid:]}",
            "e164": f"+82{digits[1:]}",
            "country_code": "KR",
            "phone_type": "TOLL_FREE",
            "is_valid": True,
            "needs_country_hint": False,
        }
    if digits.startswith("02") and len(digits) in (9, 10):
        mid = 3 if len(digits) == 9 else 4
        return {
            "value": f"02-{digits[2:2+mid]}-{digits[2+mid:]}",
            "e164": f"+82{digits[1:]}",
            "country_code": "KR",
            "phone_type": "FIXED_LINE",
            "is_valid": True,
            "needs_country_hint": False,
        }
    if re.match(r"^0[3-6][1-5]\d{7,8}$", digits):
        mid = 3 if len(digits) == 10 else 4
        return {
            "value": f"{digits[:3]}-{digits[3:3+mid]}-{digits[3+mid:]}",
            "e164": f"+82{digits[1:]}",
            "country_code": "KR",
            "phone_type": "FIXED_LINE",
            "is_valid": True,
            "needs_country_hint": False,
        }
    return {
        "value": raw.strip(),
        "e164": None,
        "country_code": None,
        "phone_type": "UNKNOWN",
        "is_valid": False,
        "needs_country_hint": False,
    }


def normalize_phone(
    raw_value: str,
    raw_label: str | None = None,
    default_country: str = "KR",
    phone_format: str = "national_if_local",
    hint_countries: list[str] | None = None,
) -> dict[str, Any]:
    """Normalize a single phone number into Sheetly NormalizedPhone structure."""
    cleaned = _clean_raw_phone(raw_value)
    result: dict[str, Any]

    if HAS_LIBPHONENUMBER:
        parsed = None
        used_hint = False
        # 1. Try default country first (ignored automatically if '+' prefix is present)
        try:
            cand = phonenumbers.parse(cleaned, default_country)
            if phonenumbers.is_valid_number(cand):
                parsed = cand
        except phonenumbers.NumberParseException:
            pass

        # 2. If invalid and no '+', try context hint countries (e.g. JP for 090-...)
        if parsed is None and not cleaned.startswith("+"):
            for hc in (hint_countries or []) + ["JP", "US", "CN", "GB", "SG"]:
                if hc == default_country:
                    continue
                try:
                    cand = phonenumbers.parse(cleaned, hc)
                    if phonenumbers.is_valid_number(cand):
                        parsed = cand
                        used_hint = hc not in (hint_countries or [])
                        break
                except phonenumbers.NumberParseException:
                    continue

        if parsed is not None:
            region = phonenumbers.region_code_for_number(parsed)
            e164 = phonenumbers.format_number(parsed, PhoneNumberFormat.E164)
            if phone_format == "e164":
                display = e164
            elif phone_format == "national_if_local" and region == default_country:
                display = phonenumbers.format_number(parsed, PhoneNumberFormat.NATIONAL)
            else:
                display = phonenumbers.format_number(parsed, PhoneNumberFormat.INTERNATIONAL)
            result = {
                "value": display,
                "e164": e164,
                "country_code": region,
                "phone_type": _map_lib_type(phonenumbers.number_type(parsed)),
                "is_valid": True,
                "needs_country_hint": used_hint,
            }
        else:
            result = {
                "value": raw_value.strip(),
                "e164": None,
                "country_code": None,
                "phone_type": "UNKNOWN",
                "is_valid": False,
                "needs_country_hint": False,
            }
    else:
        result = _fallback_parse(raw_value, default_country, hint_countries)
        if phone_format == "e164" and result.get("e164"):
            result["value"] = result["e164"]

    # Determine label (preserve original label for US FIXED_LINE_OR_MOBILE)
    label = (raw_label or "").strip().lower()
    if not label:
        if result["phone_type"] == "MOBILE":
            label = "mobile"
        elif result["phone_type"] in ("FIXED_LINE", "VOIP", "TOLL_FREE", "SHARED_COST"):
            label = "work"
        else:
            label = "mobile"
    elif result["phone_type"] == "MOBILE" and label in ("other", "main"):
        label = "mobile"

    return {
        "label": label,
        "value": result["value"],
        "e164": result["e164"],
        "country_code": result["country_code"],
        "phone_type": result["phone_type"],
        "is_valid": result["is_valid"],
        "needs_country_hint": result.get("needs_country_hint", False),
    }
