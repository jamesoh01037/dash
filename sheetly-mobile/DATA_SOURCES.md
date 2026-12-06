# Sheetly Mobile — Global & Regional Reference Data Sources (v2.0)

글로벌 연락처 정규화용 **회사명/법인 마스터 DB**와 **표준 직책·직위·직무 DB** 구축을 위한 글로벌 코어 및 9개 주요국 공식 원천 데이터 목록입니다.

---

## 0. Global Core (전 세계 공통 — 최우선 구축)

| 영역 | 기관 / 출처 | 제공 형태 | URL | 특징 |
|---|---|---|---|---|
| **회사/법인** | **Wikidata** | SPARQL API / CC0 Dump | https://www.wikidata.org/ | 다국어 정식명 + 약어(Aliases) + 공식 도메인(`P856`) + LEI 연결 |
| **회사/법인** | **GLEIF (Global LEI)** | 무료 CC0 CSV (Golden Copy) | https://www.gleif.org/ | 전 세계 **250만+ 법인** 정식명·국가·모회사 관계 |
| **직책/직무** | **EU ESCO** | 무료 CSV / API | https://esco.ec.europa.eu/ | **28개 언어** 표준 직무·직책 및 다국어 동의어 매핑 |
| **직책/직무** | **ILO ISCO-08** | 무료 분류표 | https://ilostat.ilo.org/ | 국제노동기구 표준직업분류 (국가별 코드 교차 매핑 기준) |
| **이메일** | **free-email-domains** | 오픈소스 TXT | (GitHub 오픈소스) | 전 세계 무료 개인 이메일 ~4,500개 도메인 |

---

## 1. 주요 9개국 공식 원천 데이터

### 🇰🇷 대한민국 (KR)
- **회사/사업장**:
  - **국민연금공단** (`국민연금 가입 사업장 내역`, 공공데이터포털 https://www.data.go.kr) — 월별 CSV, 정상+5인 이상 필터 권장
  - **금융감독원 DART** (https://opendart.fss.or.kr) — 상장사·공시 법인 정식명/영문명
- **직책/직위/직무**:
  - **행정안전부 행정표준코드관리시스템** (https://www.code.go.kr/) — 공공 분야 직위·직급·기관 표준코드
  - **한국고용정보원 (KEIS)** (https://www.keis.or.kr/keis/ko/index.do) — 민간 포함 전체 직업·직무 명칭

### 🇺🇸 미국 (US)
- **회사/법인**:
  - **SEC EDGAR** (https://www.sec.gov/edgar) — 미국 상장사·공시 법인 무료 JSON/API (`company_tickers.json`, CIK)
  - **SAM.gov Entity Management** (https://sam.gov/) — 연방 등록 법인(UEI) 무료 API/CSV
  - *(참고: 일반 비상장 법인은 주(State) 단위 분산 등록이므로 **GLEIF + SEC + On-Demand 도메인 캐시** 조합이 정석)*
- **직책/직무**:
  - **O\*NET (미국 노동부)** (https://www.onetcenter.org/database.html) — CC BY 4.0 무료 TSV, **56,000+ 실무 직책 별칭(`Alternate Titles.txt`)** 포함 (글로벌 영어권 핵심!)
  - **BLS SOC** (https://www.bls.gov/soc/) — 미국 연방 표준직업분류

### 🇸🇬 싱가포르 (SG)
- **회사/법인**:
  - **ACRA (Accounting and Corporate Regulatory Authority)** via **data.gov.sg** (https://data.gov.sg/) — *"Entities Registered with ACRA"* 싱가포르 전체 등록 법인(UEN·상호·운영상태) **무료 CSV & Open API** (개방성 최상)
- **직책/직무**:
  - **SingStat / MOM SSOC** (https://www.singstat.gov.sg/standards/standards-and-classifications/ssoc) — 싱가포르 표준직업분류 (Excel 무료 다운로드)

### 🇯🇵 일본 (JP)
- **회사/법인**:
  - **국세청 법인번호 공표 사이트 (NTA)** (https://www.houjin-bangou.nta.go.jp/) — 일본 전수 법인(500만+ 개, 법인번호·상호·영문명·주소) **완전 무료 CSV & Web-API** (개방성 최상)
  - **경제산업성 gBizINFO** (https://info.gbiz.go.jp/) — 법인 기본정보·공식 웹사이트·재무 통합 무료 API/CSV
- **직책/직무**:
  - **후생노동성 job tag (일본판 O\*NET)** (https://shigoto.mhlw.go.jp/) — 일본 실무 직무명·별칭
  - **총무성 일본표준직업분류 (JSOC)** (https://www.soumu.go.jp/toukei_toukatsu/index/seido/shokgyou/)

### 🇨🇳 중국 (CN)
- **회사/법인**:
  - **국가기업신용정보공시시스템 (GSXT / SAMR)** (https://www.gsxt.gov.cn/) — 공식 등기 시스템 (단, 대량 수집·API 제한이 강함)
  - **실무 대안**: 무료는 **Wikidata + GLEIF + 상해/선전 상장사 목록**, 중국 내수 전수 커버가 필요하면 민간 Open API(**치차차 Qichacha / 톈옌차 Tianyancha**) 연동
- **직책/직무**:
  - **인력자원사회보장부 (MOHRSS) 국가직업분류대전 (GB/T 6565)** (http://www.mohrss.gov.cn/)

### 🇬🇧 영국 (GB)
- **회사/법인**:
  - **Companies House** (https://developer.company-information.service.gov.uk/) — 영국 전수 법인 **완전 무료 월별 벌크 CSV (`BasicCompanyData`) + 무료 REST API** (개방성 최상)
- **직책/직무**:
  - **ONS SOC 2020** (https://www.ons.gov.uk/methodology/classificationsandstandards/standardoccupationalclassificationsoc) — 영국 표준직업분류 + **Coding Index (수만 개 실무 직책/별칭 Excel 무료 다운로드)**

### 🇫🇷 프랑스 (FR)
- **회사/법인**:
  - **INSEE SIRENE DB** (https://www.data.gouv.fr/ / https://annuaire-entreprises.data.gouv.fr/) — 프랑스 전수 기업·사업장(SIREN/SIRET, 1,400만+ 건) **완전 무료 Parquet/CSV & API** (개방성 최상)
- **직책/직무**:
  - **France Travail (구 Pôle emploi) ROME v4** (https://www.francetravail.fr/) — 프랑스 공식 직무·직책 별칭 사전 (Open Data API/CSV) + **EU ESCO (`fr`)**

### 🇩🇪 독일 (DE)
- **회사/법인**:
  - **Handelsregister / Unternehmensregister** (https://www.handelsregister.de/) — 공식 상업등기소 (개별 조회 무료; 벌크는 **OffeneRegister** 오픈 데이터 또는 GLEIF 활용)
- **직책/직무**:
  - **Bundesagentur für Arbeit — KldB 2010 / BERUFENET** (https://web.arbeitsagentur.de/berufenet/) — 독일 연방고용청 공식 직업/직책 목록 + **EU ESCO (`de`)**

### 🇪🇸 스페인 (ES)
- **회사/법인**:
  - **BORME (상업등기 관보)** (https://www.boe.es/diario_borme/) — 무료 공개 등기 관보 + **GLEIF / Wikidata**
- **직책/직무**:
  - **INE CNO-11** (https://www.ine.es/) — 스페인 통계청 표준직업분류 + **EU ESCO (`es`)** (중남미 스페인어권 공통 활용 가능)

---

## 2. 구축 우선순위 추천 (가성비 순)

1. **1순위 (글로벌 전체 70% 커버)**: **Wikidata + GLEIF + O\*NET + EU ESCO + On-Demand 도메인 캐시**
2. **2순위 (무료 전수 CSV 개방 최상위 4개국)**: **영국(Companies House) · 일본(NTA 법인번호) · 싱가포르(ACRA) · 프랑스(INSEE SIRENE)** + **한국(국민연금)**
3. **3순위 (보강)**: 미국(SEC EDGAR / SAM.gov), 독일(OffeneRegister / KldB), 스페인(INE CNO), 중국(상장사 + 필요 시 민간 API)
