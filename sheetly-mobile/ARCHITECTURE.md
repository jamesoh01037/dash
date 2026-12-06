# Sheetly Mobile — 글로벌 AI 연락처 자동 정리 서비스 설계서

> **작성일**: 2026-12-06  
> **버전**: v2.4 (Global Core + Full Prototype Engine Complete)  
> **목적**: 정리가 안 된 수백~수천 건의 글로벌 연락처 JSON을 배치(Batch)로 정규화하여 Google Contacts 및 모바일 기기 내부 연락처에 안전하게 반영하고, 비식별 통계로 참조 DB를 자동 성장시키는 실서비스 설계·구현 문서

---

## 1. 서비스 개요 및 핵심 흐름

사용자의 스마트폰·Google Contacts에는 `"김철수 삼전 무선사업부 부장님"`, `"Dr. John A. Smith Jr. Stripe CTO"`, `"박영희 토스 대표이사 / 서울대 겸임교수"`, `"봉피양 방이점 예약"`, `"★엄마"`처럼 다양한 형태가 섞여 있습니다. Sheetly Mobile은 이를 **Do No Harm(안전 우선) 원칙** 아래 완전 자동에 가깝게 정형화합니다.

1. **입력 (Raw JSON)**: 모바일 앱/MCP 클라이언트가 기기·Google 연락처를 읽어 고유 `id`가 포함된 JSON 배치로 전송
2. **가공 (5-Step 배치 정규화 엔진)**: 사전 매칭 · `libphonenumber` · 비즈니스 이메일 지능화 · On-Demand 도메인 캐시 · 다중 소속(겸직/이직) · 즉석 가게/장소 분류 · 입력일 추론 · Do No Harm 가드레일 · 청킹 병렬 LLM 정규화
3. **반영 & 검토 (Contacts Sync)**: 정리된 JSON을 원본 `id` 기준으로 반영하고(반영 전 로컬 백업 & 원복 지원), 미확정/중복/오래된/스팸 연락처는 `Sheetly / 확인 필요` 등 전용 라벨에 자동 배정
4. **지속 성장 (Zero-PII Self-Growing)**: 개인정보를 100% 제거한 미등록 `(회사명, 법인 도메인)` · `(직책)` 통계만 후보 DB에 자동 적재 → Quality Gate 통과 시 정식 DB로 승격

---

## 2. 시스템 아키텍처 (경량 백엔드 + 멀티 채널)

### 왜 경량 백엔드인가?

| 비교 항목 | 경량 백엔드 구축 (채택) | 모바일 앱 직접 LLM 호출 |
|---|---|---|
| **API 키 보안** | 서버에 안전 보관 | 앱 디컴파일 시 키 탈취 위험 (출시 불가) |
| **수천 건 배치 안정성** | 백그라운드 전환 시에도 서버에서 끝까지 완료 후 Push/폴링 | iOS/Android 백그라운드 제한으로 중단 |
| **사전 DB / 프롬프트 개선** | 앱 심사 없이 서버에서 즉시 반영 | 수정마다 앱 재배포 필요 |
| **멀티 채널 확장** | 동일 코어 위에 **모바일 앱 + REST API + MCP 서버** 동시 제공 | 앱 종속 |

### 전체 5-Step 처리 파이프라인

```mermaid
flowchart TD
    A["Sheetly Mobile 앱 / MCP 클라이언트<br/>(연락처 읽기 + 로컬 백업 스냅샷)"] -->|"1. 배치 JSON 전송 (수백~수천 건)"| B["경량 백엔드 API 서버<br/>(인증 / 쿼터 체크)"]
    B -->|"2. job_id 즉시 반환"| A
    B --> C["비동기 배치 워커"]

    subgraph Pipeline ["5-Step 정규화 파이프라인 (sheetly-mobile/engine/)"]
        C --> D["Step 1: 1차 사전 매칭 & 시그널 추출<br/>- Alias DB + 표준 직책 DB (reference_matcher)<br/>- libphonenumber + 1588 대표번호 (phone_normalizer)<br/>- 이메일 분류·홈페이지·서브도메인·로컬파트 (email_classifier)<br/>- On-Demand 도메인 캐시 (domain_enricher)<br/>- 다중 소속/겸직 (org_resolver) · 가게/장소 (place_classifier)<br/>- 입력일/첫만남일 추론 (date_inferrer) · 2-Pass 배치 클러스터"]
        D --> E["Step 2: 청킹(20~50건) & LLM 병렬 호출<br/>- Structured Output(JSON) 강제 · 부분 실패 시 규칙 폴백"]
        E --> F["Step 3: Do No Harm 가드레일 & 1:1 ID 검증<br/>- 관계/스팸 보호 · 정렬 기호 보존 · 성+직책/IT 닉네임 보호"]
        F --> G["Step 4: 안전한 중복·이직 탐지 & 검토 라벨 배정<br/>- 전화/이메일 일치 시만 병합 제안 · Sheetly 전용 라벨 플랜"]
        G --> H["Step 5: Zero-PII Self-Growing 후보 적재<br/>- 이름/번호/메일 앞자리 완전 제거 후 Quality Gate 적재"]
    end

    H -->|"3. 완료 알림(Push/Polling) + 결과 JSON"| A
    H -.->|"익명 통계만 적재"| I["alias_candidates DB<br/>(N명 이상 교차 검증 후 승격)"]
    H -.->|"결과 전달 후 원본 즉시 파기<br/>(Zero-Retention)"| J["임시 작업 스토리지 삭제"]
```

---

## 3. 핵심 기능별 설계 요약

### A. 글로벌 전화번호 & 비즈니스 이메일 지능화
- **전화번호 (`phone_normalizer.py`)**: `libphonenumber` 기반 전 세계 200+ 국가 판별·포맷 통일, 한국 국제전화 식별번호(`001/002/00700`) 자동 변환, 한국 8자리 대표번호(`1588/1577/1600/1800` → `SHARED_COST`), Prefix 없는 해외 로컬 번호(`090-...`) 문맥 기반 국가코드 추정, 미국 `FIXED_LINE_OR_MOBILE` 원본 라벨 보존
- **이메일 (`email_classifier.py`)**: 무료 개인 메일 / 학계(`.ac.kr`, `.edu`) / 정부(`.go.kr`, `.gov`) / 공기업(`.or.kr`) / 법인 분류 + **회사 홈페이지(`website`) 자동 채움** + **서브도메인 부서/사업부 힌트**(`cloud.google.com` → `Cloud`) + **로컬파트 영문 이름·직무 힌트**(`minsu.kim@` → `Minsu Kim`, `ceo@` → `CEO`)

### B. 다중 소속(겸직·이직) & 즉석 가게/장소 & 입력일 추론
- **다중 소속 (`org_resolver.py`)**: Google Contacts UI/iOS 동기화 시 2·3번째 소속이 숨겨지거나 유실되는 한계를 해결하기 위해, 이메일 도메인 일치 > 현직 > 직책 서열 순으로 대표 소속(`organizations[0]`)을 선정하고, 전체 `google_organizations_payload`와 함께 메모(`notes`)에 `[추가 소속 / 겸직]` / `[이전 경력]` 블록을 이중 백업
- **즉석 가게/장소 (`place_classifier.py`)**: `"봉피양 방이점 예약"`, `"삼성서비스센터 1588-3366"` 등은 `family_name`/`given_name`을 `null`로 유지하고 `ios_contact_type: "organization"`, `place_category` 자동 태그 부여 (지점명은 상호에 보존, `예약`/`배달`/`문의` 등 용도 단어만 메모로 분리)
- **입력일 추론 (`date_inferrer.py`)**: Google People API에 `createTime`이 없는 제약을 보완하기 위해 기존 이벤트 → Gmail/Calendar 최초 기록 → 메모·라벨 날짜 → `metadata_update_time` 중 가장 이른 날짜를 추론하고 Google Contacts `events` 페이로드 생성

### C. "Do No Harm" 안전 정책 & 전용 검토 라벨 (`safety_guard.py`)
1. **관계·가족·호수·스팸 보호**: `"★엄마"`, `"402호"`, `"받지마 스팸대출"` 등은 원문 그대로 보존
2. **정렬 접두사(`★`, `001 `, `AAA `) 보호**: 기본값(`strip_sort_prefixes: false`)으로 유지하고 `suggest_star: true`로 즐겨찾기 전환 제안
3. **성+직책(`김과장`) & IT 영어 닉네임(`토스 제이슨`) 보호**: 이름 환각 및 `성: 제, 이름: 이슨` 오분리 원천 차단
4. **복수 인물 혼재(`김철수 부부`, `비서 박대리`) 경고**: 임의 분리 금지 + `needs_review: true`
5. **안전한 중복·이직 탐지**: 이름만 같은 동명이인은 절대 병합 금지, **E.164 전화번호 또는 이메일이 정확히 일치할 때만** `duplicate_merge_candidates` 제안
6. **전용 검토 라벨 자동 배정 (`google_contact_groups_plan`)**:
   - 한국어: `Sheetly / 확인 필요`, `Sheetly / 중복·이직 확인`, `Sheetly / 오래된 연락처`, `Sheetly / 스팸·차단`
   - 영문(글로벌): `Sheetly / Needs Review`, `Sheetly / Duplicates & Job Changes`, `Sheetly / Stale Contacts (5y+)`, `Sheetly / Spam & Blocked`

---

## 4. 3-Tier 글로벌 데이터 확장 전략

| 계층 | 원천 데이터 | 역할 |
|---|---|---|
| **Tier 1 (핵심 큐레이션 DB)** | [company_aliases.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/company_aliases.json), [job_titles.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/job_titles.json) | 약어·브랜드명·구어체·호칭·법인 이메일 도메인 **최우선 매칭** |
| **Tier 2 (글로벌·국가별 오픈 데이터)** | **Wikidata · GLEIF · O\*NET · EU ESCO** + 주요 9개국 공식 DB ([DATA_SOURCES.md](file:///Users/james/Documents/Junior/sheetly-mobile/DATA_SOURCES.md), [GLOBAL_DATA_PIPELINE.md](file:///Users/james/Documents/Junior/sheetly-mobile/GLOBAL_DATA_PIPELINE.md)) | 전 세계 롱테일 법인·다국어 직책 존재 검증 |
| **Tier 3 (실시간 캐시 & Self-Growing)** | `domain_enrichment_cache` (SSRF 차단 + 180일 TTL) + `alias_candidates` (SHA-256 사용자 해시 기반 Quality Gate) | 미등록 글로벌 스타트업 도메인 자동 학습 및 `N명 이상` 교차 검증 후 정식 DB 승격 |

---

## 5. 현재 구축된 산출물 (`sheetly-mobile/`)

| 영역 | 파일 | 설명 / 현황 |
|---|---|---|
| **설계 문서** | [ARCHITECTURE.md](file:///Users/james/Documents/Junior/sheetly-mobile/ARCHITECTURE.md) | 전체 서비스 아키텍처 및 안전 정책 (`v2.4`) |
| | [DATA_SOURCES.md](file:///Users/james/Documents/Junior/sheetly-mobile/DATA_SOURCES.md) | Global Core + 9개국(한·미·싱·일·중·영·프·독·스) 공식 데이터 출처 |
| | [GLOBAL_DATA_PIPELINE.md](file:///Users/james/Documents/Junior/sheetly-mobile/GLOBAL_DATA_PIPELINE.md) | Wikidata SPARQL, GLEIF, O\*NET, ESCO, 도메인 캐시 파이프라인 설계 |
| **스키마** | [schema.sql](file:///Users/james/Documents/Junior/sheetly-mobile/schema/schema.sql) | PostgreSQL Global `v2.0` DDL (로케일 팩·다국어·도메인 캐시·후보 큐) |
| | [types.ts](file:///Users/james/Documents/Junior/sheetly-mobile/schema/types.ts) | 배치 API 입출력 및 참조 DB TypeScript 타입 정의 |
| **시드 DB** | [company_aliases.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/company_aliases.json) | **314개 기업 / 924개 별칭 / 361개 도메인** (25개 업종, 충돌 0) |
| | [job_titles.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/job_titles.json) | **124개 표준 직책 / 680개 별칭** (12개 직군, 충돌 0) |
| | [sample_contacts_io.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/sample_contacts_io.json) | 엣지케이스 8건 입출력 샘플 |
| **정규화 엔진** | [phone_normalizer.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/phone_normalizer.py) | `libphonenumber` + 1588 대표번호 + 해외 로컬 번호 추정 |
| | [email_classifier.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/email_classifier.py) | 이메일 분류 + 홈페이지·서브도메인·로컬파트 이름/직무 힌트 |
| | [reference_matcher.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/reference_matcher.py) | 인메모리 사전 매처 + 2-Pass 배치 클러스터링 |
| | [domain_enricher.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/domain_enricher.py) | On-Demand 도메인 자동 캐시 (SQLite, SSRF 차단, 180일 TTL) |
| | [org_resolver.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/org_resolver.py) | 다중 소속(겸직/이직) 우선순위 선정 + Google 페이로드 + 메모 백업 |
| | [place_classifier.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/place_classifier.py) | 즉석 가게/장소 분류 + `place_category` + iOS `organization` 플래그 |
| | [date_inferrer.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/date_inferrer.py) | 연락처 입력일/첫만남일 추론 + Google `events` 페이로드 |
| | [safety_guard.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/safety_guard.py) | Do No Harm 6대 가드레일 + 안전한 중복 탐지 + 검토 라벨 플랜 |
| | [candidate_collector.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/candidate_collector.py) | Zero-PII Self-Growing 후보 수집기 + Quality Gate + 승격 익스포터 |
| | [llm_normalizer.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/llm_normalizer.py) | 청킹 병렬 Gemini API / 결정론적 오프라인 배치 정규화 오케스트레이터 |
| | [run_batch.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/run_batch.py) | CLI 배치 실행기 |
| **스크립트/테스트** | [ingest_global_sources.py](file:///Users/james/Documents/Junior/sheetly-mobile/scripts/ingest_global_sources.py) | Wikidata JSON / O\*NET TSV / 무료 이메일 리스트 변환기 |
| | [validate_data.mjs](file:///Users/james/Documents/Junior/sheetly-mobile/scripts/validate_data.mjs) | 시드 DB 무결성 검증 스크립트 |
| | [test_domain_enricher.py](file:///Users/james/Documents/Junior/sheetly-mobile/engine/test_domain_enricher.py) | 전체 코어 모듈 단위·통합 테스트 (**10/10 통과**) |

---

## 6. 다음 단계 로드맵 (Next Steps)

1. **API & MCP 서버 래퍼 구현**: 현재 `engine/` 코어 위에 **FastAPI 비동기 Job REST API** 및 **MCP 서버** 얇은 어댑터 추가
2. **Tier 2 글로벌 오픈 데이터 적재**: Wikidata SPARQL, O\*NET, EU ESCO, 무료 이메일 리스트 및 주요국 법인 CSV(영국·일본·싱가포르·한국 등) 일괄 적재
3. **모바일 앱 연동 (MVP)**: 기기 연락처(iOS/Android) 읽기 → 로컬 백업 스냅샷 → 백엔드 배치 요청 → 미리보기/일괄 반영/원복(Undo) 및 Google Contacts 연동
