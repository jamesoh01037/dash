# Sheetly Mobile — AI 연락처 자동 정리 서비스 설계서

> **작성일**: 2026-12-06  
> **버전**: v1.1  
> **목적**: 정리가 안 된 수백~수천 건의 연락처 JSON을 배치(Batch)로 정규화하여 Google Contacts 및 모바일 기기 내부 연락처에 깔끔하게 반영하는 실서비스 설계 문서

---

## 1. 서비스 개요 및 핵심 흐름

사용자의 스마트폰·Google Contacts에는 `"김철수 삼전 무선사업부 부장님"`, `"박영희(토스 PO)"`, `"김기사 대리운전"`처럼 필드가 뒤섞인 연락처가 많습니다. Sheetly Mobile은 이를 **완전 자동에 가깝게** 정형화합니다.

1. **입력 (Raw JSON)**: 모바일 앱이 기기/Google 연락처를 읽어 고유 `id`가 포함된 JSON 배치로 전송
2. **가공 (경량 백엔드 + 사전 DB + LLM)**: 회사명·부서·직책·성·이름·전화번호·메모로 정교하게 분리·표준화
3. **반영 (Contacts Sync)**: 정리된 JSON을 받아 원본 `id` 기준으로 기기 연락처 또는 Google Contacts에 일괄 업데이트 (반영 전 로컬 백업 & 원복 지원)

---

## 2. 시스템 아키텍처 (경량 백엔드 채택)

### 왜 모바일 앱 직접 호출이 아닌 "경량 백엔드"인가?

| 비교 항목 | 경량 백엔드 구축 (채택) | 모바일 앱 직접 LLM 호출 |
|---|---|---|
| **API 키 보안** | 서버에 안전 보관 | 앱 디컴파일 시 키 탈취 위험 (출시 불가) |
| **수천 건 배치 안정성** | 앱이 백그라운드로 가도 서버에서 끝까지 완료 후 Push/폴링 | iOS/Android 백그라운드 제한으로 중단 |
| **사전 DB / 프롬프트 개선** | 앱 심사 없이 서버에서 즉시 반영 | 수정마다 앱 재배포 필요 |
| **비용 최적화** | 모델 라우팅, Prompt Caching, 쿼터 제어 가능 | 제어 불가 |

### 전체 처리 파이프라인

```mermaid
flowchart TD
    A["Sheetly Mobile 앱<br/>(연락처 읽기 + 로컬 백업 스냅샷)"] -->|"1. 배치 JSON 전송 (수백~수천 건)"| B["백엔드 API 서버<br/>(인증 / 쿼터 체크)"]
    B -->|"2. job_id 즉시 반환"| A
    B --> C["비동기 배치 워커"]

    subgraph Pipeline ["정규화 파이프라인"]
        C --> D["Step 1: 1차 사전 매칭 & 패턴 분석<br/>- Tier 1 회사 Alias / 이메일 도메인 DB<br/>- Tier 2 국민연금 사업장 DB<br/>- 주소록 내 2-Pass 반복 조직명 추출"]
        D --> E["Step 2: 청킹(20~50건) & LLM 병렬 호출<br/>- 표준 직책 규칙(Prompt Caching)<br/>- Structured Output(JSON Schema) 강제"]
        E --> F["Step 3: 후처리 검증<br/>- 원본 ID 1:1 매핑 검증<br/>- 전화번호 포맷 정규화 / 유실 체크"]
    end

    F -->|"3. 완료 알림(Push/Polling) + 결과 JSON"| A
    F -.->|"비식별 패턴만 추출 (Zero PII)"| G["Self-Growing 후보 큐<br/>(alias_candidates)"]
    F -.->|"결과 전달 후 원본 즉시 파기<br/>(Zero-Retention / 짧은 TTL)"| H["임시 작업 스토리지 삭제"]
```

---

## 3. 수백~수천 건 배치 & 실서비스 핵심 요구사항

1. **청킹(Chunking) & 부분 실패 복구**
   - LLM 출력 토큰 제한과 타임아웃을 피하기 위해 **20~50건 단위 청크**로 분할해 병렬 처리
   - 일부 청크 실패 시 완료된 결과는 유지하고 실패 청크만 재시도
2. **원본 ID 1:1 매핑 필수**
   - Google Contacts `resourceName` 또는 기기 연락처 ID를 입력과 출력에 동일하게 유지하여 정확한 업데이트 보장
3. **로컬 백업 & 원복(Undo) 기능**
   - 수천 건 일괄 변경에 대한 사용자 불안 해소를 위해, 반영 직전 원본 JSON을 기기에 자동 백업하고 **"한 번에 되돌리기"** 제공
4. **개인정보 보호 (Zero-Retention)**
   - 연락처 원본은 처리 완료 및 결과 수신 후 서버에서 즉시 삭제(또는 짧은 TTL 후 자동 파기)
5. **연동 출시 전략 (Google 심사 대응)**
   - Google People API 쓰기 권한(`contacts`)은 **Google Restricted Scope**로 OAuth 보안 심사가 까다로움
   - **1단계(MVP)**: 기기 내부 연락처(iOS Contacts / Android ContactsContract) 직접 연동 (어차피 iCloud/Google 계정과 자동 동기화되는 경우가 많음)
   - **2단계**: Google Contacts 직접 연동 추가

---

## 4. "모르는 회사·직책" 처리 및 RAG vs 사전 DB 설계

### 불확실성 처리 원칙
- **추측(환각) 금지**: 확실하지 않은 회사명·직책은 지어내지 않고 `null` 처리하거나 원본 텍스트를 `notes`에 보존
- **신뢰도(`confidence`) & 검토(`needs_review`) 분리**:
  - `high`: 자동 반영 대상
  - `medium` / `low`: 모호한 초성 약어(`ㅅㅅ`), 미등록 스타트업, 동음이의어 등은 `review_reason`과 함께 별도 검토 목록으로 분류
- **주소록 내 2-Pass 패턴 분석**: 같은 주소록에 `"ABC 김철수"`, `"ABC 박영희"`가 반복 등장하고 그중 한 명이 `@abc-corp.com`을 쓰면 나머지 연락처의 회사명도 자동 확정

### 왜 순수 벡터 RAG 대신 "구조화 사전 + 경량 검색 + 프롬프트"인가?

| 대상 | 벡터 DB RAG | 채택 방식 | 이유 |
|---|---|---|---|
| **회사명 / 약어** | △ (짧은 약어·초성에 취약) | **별칭 사전 DB + 이메일 도메인 매핑 + 키워드/퍼지 검색** | `"삼전"`, `"현차"`, `"배민"` 같은 약어는 임베딩 유사도가 낮음. 사전에서 밀리초 단위로 후보를 뽑아 LLM에 힌트 주입하는 편이 훨씬 정확하고 빠름 |
| **표준 직책 / 직급** | ❌ (불필요한 노이즈) | **표준 직책 테이블 + 시스템 프롬프트 (Prompt Caching)** | 패턴이 한정적이므로 표준 표와 호칭·동음이의어 규칙(`대리운전` ≠ `대리`, `Dr.` 구분 등)을 프롬프트에 캐싱해 쓰는 것이 가장 일관되고 저렴 |

---

## 5. 3-Tier 데이터 확장 전략

| 계층 | 원천 데이터 | 목표 규모 | 역할 |
|---|---|---|---|
| **Tier 1 (핵심 큐레이션 Alias DB)** | [company_aliases.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/company_aliases.json), [job_titles.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/job_titles.json) | 회사 수천 개 / 직책 수백 개 | 약어·브랜드명·구어체·호칭·법인 이메일 도메인 **최우선 매칭** |
| **Tier 2 (공공 원천 마스터 DB)** | 국민연금 사업장 CSV + 행정안전부 + 한국고용정보원 + DART | 기업 10~15만 개+ | 중소기업·법인·공직·민간 세분화 직무 **롱테일 존재 검증** |
| **Tier 3 (Self-Growing 후보 큐)** | 운영 중 비식별 통계 (`alias_candidates`) | 지속 자동 증가 | PII 제거 후 **서로 다른 N명 이상** 등장 + 고신뢰도 통과 시 정식 DB 편입 (오염 방지 Quality Gate) |

### 확보할 공식 원천 데이터 ([DATA_SOURCES.md](file:///Users/james/Documents/Junior/sheetly-mobile/DATA_SOURCES.md))
- **국민연금공단 (공공데이터포털)**: `국민연금 가입 사업장 내역` — Open API 대신 **월별 CSV 파일**을 일괄 적재. `가입상태=1(정상)` + `가입자수 >= 5인` 필터 + `(주)/주식회사` 제거 + 2글자 이하 상호 `is_ambiguous` 처리로 노이즈 차단
- **행정안전부 행정표준코드관리시스템** (https://www.code.go.kr/): 공공 분야 직위·직급·기관 표준코드
- **한국고용정보원 KEIS** (https://www.keis.or.kr/keis/ko/index.do): 민간 포함 전체 직업·직무 명칭 데이터
- **금융감독원 DART** (https://opendart.fss.or.kr): 상장사·공시대상 법인명 및 영문명

---

## 6. 현재 구축된 산출물 (`sheetly-mobile/`)

| 파일 | 설명 | 현재 현황 |
|---|---|---|
| [schema.sql](file:///Users/james/Documents/Junior/sheetly-mobile/schema/schema.sql) | PostgreSQL 테이블 스키마 (회사·별칭·도메인·직책·후보 큐) | 완료 |
| [types.ts](file:///Users/james/Documents/Junior/sheetly-mobile/schema/types.ts) | 참조 DB 및 배치 입출력 API TypeScript 타입 정의 | 완료 (`v1.1.0`) |
| [company_aliases.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/company_aliases.json) | Tier 1 회사명 Alias & 법인 이메일 도메인 시드 DB | **314개 기업 / 924개 별칭 / 361개 도메인** (25개 업종, 충돌 0) |
| [job_titles.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/job_titles.json) | Tier 1 표준 직책·직급 및 호칭/동음이의어 정제 규칙 | **124개 표준 직책 / 680개 별칭** (12개 직군, 충돌 0) |
| [sample_contacts_io.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/sample_contacts_io.json) | 엣지케이스 8건 배치 입출력 샘플 JSON | 완료 |
| [validate_data.mjs](file:///Users/james/Documents/Junior/sheetly-mobile/scripts/validate_data.mjs) | 중복 ID·별칭 충돌·도메인 충돌 자동 검증 스크립트 | 완료 (0 Errors / 0 Warnings) |
| [DATA_SOURCES.md](file:///Users/james/Documents/Junior/sheetly-mobile/DATA_SOURCES.md) | 공공/기관 원천 데이터 출처 및 활용 전략 | 완료 |

---

## 7. "Do No Harm" 안전 정책 (자동 정리 불가 사각지대 방어 규칙)

AI가 무리하게 추측하거나 사용자 의도를 훼손해 주소록을 망가뜨리는 사고를 막기 위해, 아래 **6가지 사각지대 방어 정책**을 엔진 레벨(`safety_guard.py`)에서 강제합니다:

1. **본명 없는 관계·별명·스팸 보호 (`personal_relation` / `blocked_or_spam`)**
   - `"엄마"`, `"민수 엄마"`, `"402호"`, `"집주인"`, `"받지마"`, `"스팸"` 등은 성/이름을 절대 쪼개지 않고 원문 그대로 보존합니다.
2. **정렬용 특수문자/숫자 접두사 보호 (`★`, `001`, `AAA`)**
   - 사용자가 상단 고정을 위해 붙인 기호는 기본값(`strip_sort_prefixes: false`)으로 유지하고, `suggest_star: true`를 반환해 앱에서 "기호 제거 후 즐겨찾기(Star)로 이동" 옵션을 제안합니다.
3. **성(姓)만 있는 호칭 & IT 영어 닉네임 보호**
   - `"김과장"` → `family_name: "김"`, `given_name: null`, `job_title: "과장"` (이름 환각 금지)
   - `"토스 제이슨"` → `nickname: "제이슨"`, `family_name: null` (`성: 제, 이름: 이슨` 오분리 차단)
4. **동명이인 vs 이직(중복 병합) 엄격 규칙**
   - **이름만 같은 연락처는 절대 자동 병합 금지**. 반드시 **정규화된 E.164 전화번호 또는 이메일 주소가 정확히 일치할 때만** `duplicate_merge_candidates`로 제안합니다.
5. **복수 인물 혼재 연락처 경고 (`multi_person_contact`)**
   - `"김철수 부부"`, `"이대표 (비서 박대리)"` 등 2명 이상이 섞인 연락처는 임의로 쪼개지 않고 `needs_review: true`와 경고 플래그를 부여합니다.
6. **오래된 연락처 플래그 (`stale_contact_5y_plus`)**
   - 추론된 입력일/수정일이 5년 이상 지난 연락처는 별도 정리 필터로 모아볼 수 있도록 플래그만 제공합니다.

---

## 8. 다음 단계 로드맵 (Next Steps)

1. **Tier 2 공공 데이터 적재 파이프라인 구축**: 국민연금 월별 CSV / 행안부·고용정보원 코드표 파싱·필터링·적재 스크립트 작성
2. **1차 사전 매칭 엔진 + LLM 배치 워커 프로토타입**: `company_aliases.json` + `job_titles.json` 사전 조회 → 힌트 주입 → LLM Structured Output 정규화 테스트
3. **경량 백엔드 API 서버 & 모바일 연동**: 비동기 Job API 구축, 기기 연락처 읽기/로컬 백업/일괄 쓰기/원복(Undo) 구현
