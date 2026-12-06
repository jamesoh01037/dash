# Sheetly Mobile — Reference Data Sources

연락처 정규화용 **회사명 Alias DB**와 **표준 직책·직위·직무 DB** 확장을 위한 공식 공공/기관 원천 데이터 목록입니다.

---

## 1. 회사명 / 사업장 마스터 데이터 (Tier 2)

| 기관 / 출처 | 데이터명 | 제공 형태 | URL | 활용 전략 |
|---|---|---|---|---|
| **국민연금공단** (공공데이터포털) | 국민연금 가입 사업장 내역 | 월별 CSV 파일데이터 / Open API | https://www.data.go.kr | 월 1회 CSV 일괄 적재 → 정상 운영(`가입상태=1`) + `가입자수 >= 5인` 필터 → `(주)/주식회사` 정제 후 Tier 2 사업장 DB 구축 |
| **금융감독원 (DART)** | 공시대상 법인 / 상장사 목록 | Open API / 파일 | https://opendart.fss.or.kr | 상장사·대기업 계열사 정식 법인명 및 영문명 보강 |

---

## 2. 직책 · 직위 · 직업 · 직무 명칭 데이터

| 기관 / 출처 | 범위 | 제공 형태 | URL | 활용 전략 |
|---|---|---|---|---|
| **행정안전부 (행정표준코드관리시스템)** | 공공 분야 직위·직급·기관 표준코드 | 검색 / 코드표 다운로드 / Open API | https://www.code.go.kr/ | 공무원 직급(1~9급, 서기관, 사무관 등)·공공기관 보직·기관명 표준화 테이블 보강 |
| **한국고용정보원 (KEIS / 워크넷·한국표준직업분류)** | 민간 포함 전체 직업·직무 명칭 | 검색 / 분류표 / Open API | https://www.keis.or.kr/keis/ko/index.do | 민간 산업 전반의 세분화된 직무·전문직·현장직 명칭을 `job_titles.json`의 `role` / `professional` / `sales_ops_field` 카테고리에 매핑 |

---

## 3. 데이터 계층 구조 (권장)

1. **Tier 1 (핵심 큐레이션 Alias DB)**: [company_aliases.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/company_aliases.json), [job_titles.json](file:///Users/james/Documents/Junior/sheetly-mobile/data/job_titles.json) — 약어·구어체·호칭·법인 이메일 도메인 최우선 매칭
2. **Tier 2 (공공 원천 마스터 DB)**: 국민연금 사업장 CSV + 행정안전부 직위코드 + 한국고용정보원 직업·직무 데이터 — 롱테일 공식 명칭 존재 여부 검증
3. **Tier 3 (Self-Growing 후보 큐)**: 서비스 운영 중 비식별 빈도 통계(`alias_candidates`)를 통한 지속적 자동 확장
