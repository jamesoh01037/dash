#!/usr/bin/env python3
"""Unit & Integration Tests for On-Demand Domain Enrichment Cache."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
DATA_DIR = ENGINE_DIR.parent / "data"
sys.path.insert(0, str(ENGINE_DIR))

from candidate_collector import CandidateCollector
from domain_enricher import DomainEnrichmentCache, is_safe_public_domain, parse_html_metadata
from llm_normalizer import BatchNormalizationEngine


MOCK_PAGES = {
    "linear.app": """
        <html><head>
          <title>Linear – Plan and build products</title>
          <script type="application/ld+json">
            {
              "@context":"https://schema.org",
              "@type":"Organization",
              "name":"Linear",
              "address":{
                "@type":"PostalAddress",
                "streetAddress":"440 N Barranca Ave",
                "addressLocality":"San Francisco",
                "addressRegion":"CA",
                "addressCountry":"US"
              }
            }
          </script>
        </head></html>
    """,
    "mistral.ai": """
        <html><head>
          <title>Frontier AI in your hands | Mistral AI</title>
          <meta property="og:site_name" content="Mistral AI" />
        </head></html>
    """,
    "acme-robotics.ai": """
        <html><head>
          <title>Acme Robotics | Next-Gen Warehouse Automation</title>
        </head></html>
    """,
    "forsale.example": """
        <html><head>
          <title>forsale.example - This domain is for sale | Sedo</title>
        </head></html>
    """,
}


class TestDomainEnrichmentCache(unittest.TestCase):
    def test_html_metadata_priority(self) -> None:
        m1 = parse_html_metadata(MOCK_PAGES["linear.app"])
        self.assertEqual(m1["resolved_name"], "Linear")
        self.assertEqual(m1["hq_address"], "440 N Barranca Ave, San Francisco, CA, US")
        self.assertEqual(m1["classification"], "corporate")
        self.assertGreaterEqual(m1["confidence"], 0.90)

        m2 = parse_html_metadata(MOCK_PAGES["mistral.ai"])
        self.assertEqual(m2["resolved_name"], "Mistral AI")
        self.assertEqual(m2["og_site_name"], "Mistral AI")

        m3 = parse_html_metadata(MOCK_PAGES["acme-robotics.ai"])
        self.assertEqual(m3["resolved_name"], "Acme Robotics")

        m4 = parse_html_metadata(MOCK_PAGES["forsale.example"])
        self.assertIsNone(m4["resolved_name"])
        self.assertEqual(m4["classification"], "parked_or_dead")

    def test_ssrf_guard_blocks_internal_targets(self) -> None:
        for bad in ("localhost", "127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "not a domain"):
            self.assertFalse(is_safe_public_domain(bad), f"Expected SSRF guard to block {bad}")

    def test_dedup_caching_hits_and_promotion(self) -> None:
        fetch_calls: list[str] = []

        def mock_fetcher(domain: str) -> str | None:
            fetch_calls.append(domain)
            return MOCK_PAGES.get(domain)

        with tempfile.TemporaryDirectory() as tmp:
            cache = DomainEnrichmentCache(Path(tmp) / "cache.sqlite", fetcher=mock_fetcher)

            # First batch with duplicate domains -> should fetch 'linear.app' ONLY ONCE
            res1 = cache.resolve_batch(["linear.app", "linear.app", "mistral.ai", "forsale.example"])
            self.assertEqual(fetch_calls.count("linear.app"), 1)
            self.assertEqual(res1["linear.app"]["resolved_name"], "Linear")
            self.assertEqual(res1["mistral.ai"]["resolved_name"], "Mistral AI")
            self.assertEqual(res1["forsale.example"]["classification"], "parked_or_dead")

            # Second lookup -> 100% cache hit, zero new fetches, hit_count increments
            hit = cache.resolve_one("linear.app", allow_network=True)
            self.assertEqual(fetch_calls.count("linear.app"), 1)
            self.assertEqual(hit["hit_count"], 2)

            # Quality Gate promotion check
            promoted = cache.get_promotion_candidates(min_hits=2, min_confidence=0.88)
            self.assertEqual([p["domain"] for p in promoted], ["linear.app"])

    def test_end_to_end_batch_engine_integration(self) -> None:
        def mock_fetcher(domain: str) -> str | None:
            return MOCK_PAGES.get(domain)

        with tempfile.TemporaryDirectory() as tmp:
            cache = DomainEnrichmentCache(Path(tmp) / "cache.sqlite", fetcher=mock_fetcher)
            engine = BatchNormalizationEngine(DATA_DIR, domain_cache=cache)

            req = {
                "request_id": "req_enrich_e2e",
                "default_country_code": "US",
                "options": {"enable_domain_enrichment": True},
                "contacts": [
                    {
                        "id": "e_01",
                        "display_name": "Alice Chen PM",
                        "phones": [{"value": "+1 415-555-0101"}],
                        "emails": [{"value": "alice@linear.app"}],
                    },
                    {
                        "id": "e_02",
                        "display_name": "Bob Martin CTO",
                        "phones": [{"value": "+1 415-555-0102"}],
                        "emails": [{"value": "bob@acme-robotics.ai"}],
                    },
                ],
            }
            res = engine.normalize_batch(req, mode="deterministic")
            r1, r2 = res["results"]

            self.assertEqual(r1["company"], "Linear")
            self.assertEqual(r1["company_hq_address"], "440 N Barranca Ave, San Francisco, CA, US")
            self.assertEqual(r1["job_title"], "PM")
            self.assertEqual(r1["meta"]["confidence"], "high")
            self.assertFalse(r1["meta"]["needs_review"])
            self.assertIn("domain_enrichment_cache", r1["meta"]["signals_used"])

            self.assertEqual(r2["company"], "Acme Robotics")
            self.assertEqual(r2["job_title"], "CTO")
            self.assertEqual(r2["website"], "https://acme-robotics.ai")
            self.assertEqual(r2["meta"]["confidence"], "medium")  # <title> only -> needs_review
            self.assertTrue(r2["meta"]["needs_review"])

    def test_business_email_intelligence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = DomainEnrichmentCache(Path(tmp) / "cache.sqlite")
            engine = BatchNormalizationEngine(DATA_DIR, domain_cache=cache)

            req = {
                "request_id": "req_email_intel",
                "default_country_code": "KR",
                "contacts": [
                    {
                        "id": "em_01",
                        "display_name": "김민수",
                        "emails": [{"value": "minsu.kim@cloud.google.com"}],
                    },
                    {
                        "id": "em_02",
                        "display_name": "이영호",
                        "emails": [{"value": "ceo@newstartup.co.kr"}],
                    },
                    {
                        "id": "em_03",
                        "display_name": "홍길동",
                        "emails": [{"value": "gildong@gmail.com"}],
                    },
                ],
            }
            res = engine.normalize_batch(req, mode="deterministic")
            r1, r2, r3 = res["results"]

            # 1) Subdomain + root domain match + website + local-part English name hint
            self.assertEqual(r1["company"], "구글")
            self.assertEqual(r1["department"], "Cloud")
            self.assertEqual(r1["website"], "https://google.com")
            self.assertEqual(r1["emails"][0]["inferred_name_hint"]["formatted"], "Minsu Kim")

            # 2) Role-based local part ('ceo@') -> job_title + website
            self.assertEqual(r2["job_title"], "CEO")
            self.assertEqual(r2["website"], "https://newstartup.co.kr")

            # 3) Free personal email -> no website inferred
            self.assertIsNone(r3["website"])
            self.assertIsNone(r3["emails"][0]["subdomain_hint"])

    def test_contact_added_date_inference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = DomainEnrichmentCache(Path(tmp) / "cache.sqlite")
            engine = BatchNormalizationEngine(DATA_DIR, domain_cache=cache)

            req = {
                "request_id": "req_date_infer",
                "default_country_code": "KR",
                "contacts": [
                    {
                        "id": "dt_01",
                        "display_name": "김철수",
                        "notes": "2024.05.12 CES 부스 미팅",
                        "metadata_update_time": "2026-01-10T09:00:00Z",
                    },
                    {
                        "id": "dt_02",
                        "display_name": "박영희",
                        "groups": ["Imported on 2023-11-03"],
                        "first_email_date": "2023-08-21T14:22:00Z",
                        "metadata_update_time": "2025-12-01T00:00:00Z",
                    },
                    {
                        "id": "dt_03",
                        "display_name": "이민수",
                        "metadata_update_time": "2025-07-19T11:30:00Z",
                    },
                    {
                        "id": "dt_04",
                        "display_name": "최지훈",
                        "events": [
                            {"formattedType": "First Met / Added", "date": {"year": 2022, "month": 4, "day": 15}}
                        ],
                        "metadata_update_time": "2026-02-01T00:00:00Z",
                    },
                ],
            }
            res = engine.normalize_batch(req, mode="deterministic")
            r1, r2, r3, r4 = res["results"]

            # Notes date (2024-05-12) is earlier than updateTime (2026-01-10)
            self.assertEqual(r1["inferred_added_date"]["date"], "2024-05-12")
            self.assertEqual(r1["inferred_added_date"]["source"], "notes_date")
            self.assertEqual(
                r1["inferred_added_date"]["google_event_payload"]["date"],
                {"year": 2024, "month": 5, "day": 12},
            )

            # Gmail first message (2023-08-21) is earlier than group label (2023-11-03) and updateTime
            self.assertEqual(r2["inferred_added_date"]["date"], "2023-08-21")
            self.assertEqual(r2["inferred_added_date"]["source"], "gmail_first_message")

            # Fallback to Google metadata updateTime when no earlier clue exists
            self.assertEqual(r3["inferred_added_date"]["date"], "2025-07-19")
            self.assertEqual(r3["inferred_added_date"]["source"], "google_update_time")

            # Existing 'First Met / Added' event is preserved authoritatively
            self.assertEqual(r4["inferred_added_date"]["date"], "2022-04-15")
            self.assertEqual(r4["inferred_added_date"]["source"], "existing_event")

    def test_multi_organization_concurrent_and_former(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = DomainEnrichmentCache(Path(tmp) / "cache.sqlite")
            engine = BatchNormalizationEngine(DATA_DIR, domain_cache=cache)

            req = {
                "request_id": "req_multi_org",
                "default_country_code": "KR",
                "contacts": [
                    {
                        "id": "mo_01",
                        "display_name": "김철수",
                        "emails": [{"value": "cs.kim@samsung.com"}],
                        "organizations": [
                            {"company": "서울대", "department": "컴퓨터공학부", "job_title": "겸임교수", "current": True},
                            {"company": "삼전", "department": "DS부문", "job_title": "상무님", "current": True},
                            {"company": "네이버", "job_title": "팀장", "current": False},
                        ],
                    },
                    {
                        "id": "mo_02",
                        "display_name": "박영희 토스 대표이사 / 서울대 겸임교수",
                        "emails": [{"value": "ceo@toss.im"}],
                    },
                ],
            }
            res = engine.normalize_batch(req, mode="deterministic")
            r1, r2 = res["results"]

            # 1) Email-domain matched org ('삼성전자') wins Primary over '서울대학교'
            self.assertEqual(r1["company"], "삼성전자")
            self.assertEqual(r1["job_title"], "상무")
            self.assertEqual(len(r1["additional_organizations"]), 2)
            self.assertEqual(r1["additional_organizations"][0]["company"], "서울대학교")
            self.assertEqual(r1["additional_organizations"][0]["relation"], "concurrent")
            self.assertEqual(r1["additional_organizations"][1]["company"], "네이버")
            self.assertEqual(r1["additional_organizations"][1]["relation"], "former")
            self.assertEqual(len(r1["google_organizations_payload"]), 3)
            self.assertEqual(r1["google_organizations_payload"][0]["name"], "삼성전자")
            self.assertIn("[추가 소속 / 겸직]", r1["notes"])
            self.assertIn("서울대학교", r1["notes"])
            self.assertIn("[이전 경력]", r1["notes"])
            self.assertIn("네이버", r1["notes"])

            # 2) Single-line slash-separated multi-org string
            self.assertEqual(r2["company"], "비바리퍼블리카")
            self.assertEqual(r2["job_title"], "대표이사")
            self.assertEqual(r2["additional_organizations"][0]["company"], "서울대학교")
            self.assertEqual(r2["additional_organizations"][0]["job_title"], "교수")
            self.assertIn("[추가 소속 / 겸직]", r2["notes"])

    def test_adhoc_shop_and_representative_phone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = DomainEnrichmentCache(Path(tmp) / "cache.sqlite")
            engine = BatchNormalizationEngine(DATA_DIR, domain_cache=cache)

            req = {
                "request_id": "req_adhoc_places",
                "default_country_code": "KR",
                "contacts": [
                    {
                        "id": "pl_01",
                        "display_name": "봉피양 방이점 예약",
                        "phones": [{"value": "024155527"}],
                    },
                    {
                        "id": "pl_02",
                        "display_name": "삼성서비스센터",
                        "phones": [{"value": "15883366"}],
                    },
                    {
                        "id": "pl_03",
                        "display_name": "서초 단골 세탁소 배달",
                        "phones": [{"value": "02-555-8899"}],
                    },
                    {
                        "id": "pl_04",
                        "display_name": "Blue Bottle Coffee Gangnam",
                        "phones": [{"value": "02-1234-5678"}],
                    },
                ],
            }
            res = engine.normalize_batch(req, mode="deterministic")
            r1, r2, r3, r4 = res["results"]

            # 1) Branch name ('방이점') preserved, purpose ('예약') moved to notes, names stay null
            self.assertEqual(r1["contact_type"], "business_or_place")
            self.assertEqual(r1["ios_contact_type"], "organization")
            self.assertIsNone(r1["family_name"])
            self.assertIsNone(r1["given_name"])
            self.assertEqual(r1["company"], "봉피양 방이점")
            self.assertEqual(r1["phones"][0]["value"], "02-415-5527")
            self.assertIn("예약", r1["notes"])

            # 2) Korean 1588 representative number formatted & classified as customer_service
            self.assertEqual(r2["contact_type"], "service")
            self.assertEqual(r2["place_category"], "customer_service")
            self.assertEqual(r2["phones"][0]["value"], "1588-3366")
            self.assertEqual(r2["phones"][0]["phone_type"], "SHARED_COST")
            self.assertEqual(r2["phones"][0]["label"], "work")

            # 3) Neighborhood shop ('세탁소') -> living_service, '배달' moved to notes
            self.assertEqual(r3["place_category"], "living_service")
            self.assertEqual(r3["company"], "서초 단골 세탁소")
            self.assertIn("배달", r3["notes"])

            # 4) Global English cafe name -> food_cafe
            self.assertEqual(r4["place_category"], "food_cafe")
            self.assertEqual(r4["company"], "Blue Bottle Coffee Gangnam")

    def test_do_no_harm_safety_guardrails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = DomainEnrichmentCache(Path(tmp) / "cache.sqlite")
            engine = BatchNormalizationEngine(DATA_DIR, domain_cache=cache)

            req = {
                "request_id": "req_safety_policy",
                "default_country_code": "KR",
                "contacts": [
                    {"id": "sf_01", "display_name": "★엄마", "phones": [{"value": "010-1111-0001"}]},
                    {"id": "sf_02", "display_name": "받지마 스팸대출", "phones": [{"value": "010-9999-8888"}]},
                    {"id": "sf_03", "display_name": "402호", "phones": [{"value": "010-1111-0002"}]},
                    {"id": "sf_04", "display_name": "김과장", "phones": [{"value": "010-2222-0001"}]},
                    {"id": "sf_05", "display_name": "토스 제이슨", "phones": [{"value": "010-2222-0002"}]},
                    {"id": "sf_06", "display_name": "김철수 부부", "phones": [{"value": "010-3333-0001"}, {"value": "010-3333-0002"}]},
                    # Same person career change (same phone, different company) -> SAFE MERGE CANDIDATE
                    {"id": "sf_07", "display_name": "이민수 삼성전자 과장", "phones": [{"value": "010-4444-5555"}], "metadata_update_time": "2019-01-01T00:00:00Z"},
                    {"id": "sf_08", "display_name": "이민수 네이버 팀장", "phones": [{"value": "010-4444-5555"}]},
                    # Homonym (same name, DIFFERENT phone) -> MUST NOT MERGE
                    {"id": "sf_09", "display_name": "이민수 카카오 부장", "phones": [{"value": "010-7777-8888"}]},
                ],
            }
            res = engine.normalize_batch(req, mode="deterministic")
            by_id = {r["id"]: r for r in res["results"]}

            # 1) Personal relation + sort prefix preserved + suggest_star
            self.assertEqual(by_id["sf_01"]["contact_type"], "personal_relation")
            self.assertEqual(by_id["sf_01"]["display_name"], "★엄마")
            self.assertIsNone(by_id["sf_01"]["family_name"])
            self.assertTrue(by_id["sf_01"]["meta"]["suggest_star"])

            # 2) Spam / blocked preserved untouched
            self.assertEqual(by_id["sf_02"]["contact_type"], "blocked_or_spam")
            self.assertEqual(by_id["sf_02"]["display_name"], "받지마 스팸대출")

            # 3) Room number ('402호') protected
            self.assertEqual(by_id["sf_03"]["contact_type"], "personal_relation")

            # 4) Surname + title only ('김과장') -> family='김', given=None, title='과장'
            self.assertEqual(by_id["sf_04"]["family_name"], "김")
            self.assertIsNone(by_id["sf_04"]["given_name"])
            self.assertEqual(by_id["sf_04"]["job_title"], "과장")
            self.assertIn("surname_only_partial_name", by_id["sf_04"]["meta"]["safety_flags"])

            # 5) IT Hangul nickname ('토스 제이슨') -> NOT split into '제'+'이슨'
            self.assertEqual(by_id["sf_05"]["company"], "비바리퍼블리카")
            self.assertEqual(by_id["sf_05"]["nickname"], "제이슨")
            self.assertIsNone(by_id["sf_05"]["family_name"])
            self.assertIn("it_nickname_preserved", by_id["sf_05"]["meta"]["safety_flags"])

            # 6) Multi-person contact ('김철수 부부') -> flagged for review
            self.assertTrue(by_id["sf_06"]["meta"]["needs_review"])
            self.assertIn("multi_person_contact", by_id["sf_06"]["meta"]["safety_flags"])

            # 7) Stale contact (2019 -> 5y+ old) flagged
            self.assertIn("stale_contact_5y_plus", by_id["sf_07"]["meta"]["safety_flags"])

            # 8) Safe duplicate merge ONLY for sf_07 + sf_08 (same phone), NOT sf_09 (different phone)
            merges = res["duplicate_merge_candidates"]
            self.assertEqual(len(merges), 1)
            self.assertEqual(merges[0]["contact_ids"], ["sf_07", "sf_08"])
            self.assertEqual(merges[0]["merge_type"], "career_change_or_concurrent")

            # 9) Review groups plan automatically groups unresolved / duplicates / stale / spam
            plan_by_key = {g["group_key"]: g for g in res["google_contact_groups_plan"]}
            self.assertEqual(plan_by_key["needs_review"]["group_name"], "Sheetly / 확인 필요")
            self.assertIn("sf_06", plan_by_key["needs_review"]["contact_ids"])
            self.assertEqual(plan_by_key["duplicates"]["contact_ids"], ["sf_07", "sf_08"])
            self.assertEqual(plan_by_key["stale"]["contact_ids"], ["sf_07"])
            self.assertEqual(plan_by_key["spam"]["contact_ids"], ["sf_02"])
            self.assertIn("Sheetly / 스팸·차단", by_id["sf_02"]["suggested_groups"])
            self.assertIn("Sheetly / 중복·이직 확인", by_id["sf_07"]["suggested_groups"])

    def test_self_growing_candidate_collector_and_quality_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = DomainEnrichmentCache(Path(tmp) / "cache.sqlite")
            collector = CandidateCollector(Path(tmp) / "candidates.sqlite")
            engine = BatchNormalizationEngine(DATA_DIR, domain_cache=cache, candidate_collector=collector)

            # User A submits 2 contacts from unregistered startup 'NovaAI' (@nova-ai.io)
            # -> occurrence_count=2, but distinct_user_count MUST stay 1!
            engine.normalize_batch(
                {
                    "request_id": "req_u1",
                    "user_id": "user_a",
                    "default_country_code": "KR",
                    "contacts": [
                        {"id": "c1", "display_name": "김서연 NovaAI PM", "emails": [{"value": "sy@nova-ai.io"}]},
                        {"id": "c2", "display_name": "박도현 NovaAI 개발자", "emails": [{"value": "dh@nova-ai.io"}]},
                    ],
                },
                mode="deterministic",
            )
            self.assertEqual(collector.get_promotable_candidates(min_distinct_users=3), [])

            # User B and User C also normalize contacts from 'NovaAI' (@nova-ai.io)
            for uid in ("user_b", "user_c"):
                engine.normalize_batch(
                    {
                        "request_id": f"req_{uid}",
                        "user_id": uid,
                        "default_country_code": "KR",
                        "contacts": [
                            {"id": f"c_{uid}", "display_name": "이준호 NovaAI 대표", "emails": [{"value": "ceo@nova-ai.io"}]}
                        ],
                    },
                    mode="deterministic",
                )

            # Now distinct_user_count == 3 -> passes Quality Gate!
            promotable = collector.get_promotable_candidates(min_distinct_users=3, min_confidence=0.80)
            self.assertEqual(len(promotable), 1)
            self.assertEqual(promotable[0]["suggested_canonical"], "NovaAI")
            self.assertEqual(promotable[0]["supporting_domain"], "nova-ai.io")
            self.assertEqual(promotable[0]["distinct_user_count"], 3)
            self.assertEqual(promotable[0]["occurrence_count"], 4)

            exported = collector.export_promotable_companies(min_distinct_users=3, min_confidence=0.80)
            self.assertEqual(exported[0]["canonical_name"], "NovaAI")
            self.assertEqual(exported[0]["email_domains"], ["nova-ai.io"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
