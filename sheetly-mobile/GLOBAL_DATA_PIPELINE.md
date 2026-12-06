# Sheetly Mobile — Global Reference Data Ingestion Pipeline (v2.0)

한국 특화를 넘어 **전 세계 연락처를 자동으로 정규화**하기 위한 오픈 데이터 수집·정제·캐싱 파이프라인 설계서입니다.

---

## 1. 전체 데이터 아키텍처 (Global Core + Locale Packs + Live Cache)

```mermaid
flowchart LR
    subgraph OpenSources ["오픈 글로벌 원천 데이터 (무료/CC0)"]
        W["Wikidata<br/>(기업 다국어명·약어·도메인)"]
        G["GLEIF LEI CSV<br/>(글로벌 250만+ 법인)"]
        O["O*NET TSV<br/>(미국/영문 직무·별칭)"]
        E["ESCO CSV<br/>(EU 28개 언어 직무)"]
        F["free-email-domains<br/>(전 세계 무료 메일 ~4,500개)"]
    end

    subgraph Ingest ["오프라인 배치 적재 (월 1회)"]
        P["ingest_global_sources.py<br/>정규화 · 중복병합 · 충돌검사"]
    end

    subgraph Runtime ["실시간 정규화 DB (PostgreSQL v2.0)"]
        C["companies / localizations / aliases"]
        T["job_titles / localizations / aliases"]
        D["email_domain_classifications"]
        X["domain_enrichment_cache<br/>(미등록 도메인 1회 크롤링 후 180일 캐시)"]
    end

    W & G --> P --> C
    O & E --> P --> T
    F --> P --> D
    X -.->|"고빈도/검증 완료 시 승격"| C
```

---

## 2. Wikidata 기업 · 다국어명 · 약어 · 도메인 수집

### 왜 Wikidata인가?
- **CC0 퍼블릭 도메인** (상업적 서비스 무료 사용 가능)
- 하나의 `wikidata_qid`(예: `Q20718` 삼성전자, `Q95` Google) 아래에 **영문/국문/일문/중문 정식명, 약어(`skos:altLabel`), 공식 웹사이트(`P856`), 본사 국가(`P17`), LEI 코드(`P1278`)**가 모두 연결되어 있음.

### 수집 방법
1. **소규모·중규모 테스트 (수만 건)**: Wikidata Query Service SPARQL API (`https://query.wikidata.org/sparql`)에서 국가/업종별로 분할 쿼리
2. **대규모 전수 구축 (수십만 건)**: Wikidata JSON Dump(`latest-truthy.nt.bz2` 또는 `latest-all.json.bz2`)에서 `P31` (instance of)가 `Q4830453`(business), `Q783794`(company), `Q891723`(public company), `Q3918`(university), `Q16917`(hospital)이고 `P856`(official website)이 있는 엔티티만 스트리밍 추출

### 바로 실행 가능한 SPARQL 템플릿 (주요 글로벌 상장사/기업 + 도메인 + 다국어)

```sparql
SELECT ?item ?itemLabelEn ?itemLabelKo ?itemLabelJa ?website ?countryCode ?lei
       (GROUP_CONCAT(DISTINCT ?altEn; separator="|") AS ?aliasesEn)
       (GROUP_CONCAT(DISTINCT ?altKo; separator="|") AS ?aliasesKo)
WHERE {
  ?item wdt:P31/wdt:P279* wd:Q891723 .   # Public company (필요시 Q4830453 business로 확장)
  ?item wdt:P856 ?website .             # 공식 웹사이트 필수 (도메인 추출용)
  OPTIONAL { ?item wdt:P17 ?country . ?country wdt:P297 ?countryCode . }
  OPTIONAL { ?item wdt:P1278 ?lei . }
  OPTIONAL { ?item rdfs:label ?itemLabelEn . FILTER(LANG(?itemLabelEn) = "en") }
  OPTIONAL { ?item rdfs:label ?itemLabelKo . FILTER(LANG(?itemLabelKo) = "ko") }
  OPTIONAL { ?item rdfs:label ?itemLabelJa . FILTER(LANG(?itemLabelJa) = "ja") }
  OPTIONAL { ?item skos:altLabel ?altEn . FILTER(LANG(?altEn) = "en") }
  OPTIONAL { ?item skos:altLabel ?altKo . FILTER(LANG(?altKo) = "ko") }
}
GROUP BY ?item ?itemLabelEn ?itemLabelKo ?itemLabelJa ?website ?countryCode ?lei
LIMIT 5000
```

### 정제 규칙
- `website` URL에서 `https://`, `www.`, 경로(`/en/`) 제거 후 루트 도메인만 추출 (`https://www.stripe.com/kr` → `stripe.com`)
- `countryCode` + `lei`가 존재하면 `companies.lei_code`로 GLEIF 데이터와 자동 병합
- 2글자 이하 별칭(예: `GE`, `HP`, `GM`, `SK`)은 충돌 가능성을 고려해 `is_ambiguous = true`로 안전하게 태깅

---

## 3. GLEIF (글로벌 법인 마스터 250만+) 수집

- **출처**: https://www.gleif.org/en/lei-data/gleif-golden-copy/download-the-golden-copy (무료 CC0 CSV)
- **필터링 기준**:
  1. `Entity.EntityStatus = 'ACTIVE'` (폐업/비활성 법인 제외)
  2. `Entity.LegalName`에서 글로벌 법인 접사 자동 제거 (`Inc.`, `LLC`, `Corp.`, `Ltd.`, `PLC`, `GmbH`, `AG`, `S.A.`, `S.r.l.`, `B.V.`, `Pty Ltd`, `K.K.`, `(주)`, `주식회사`)
  3. Wikidata에 이미 `lei_code`가 매칭된 기업은 `legal_name` 보강, 없는 기업은 `source_tier = 2` 롱테일 마스터로 적재

---

## 4. O\*NET + ESCO 글로벌 표준 직책 수집

### A. 미국 O\*NET (영어권 비즈니스 표준 + 수만 개 별칭)
- **출처**: https://www.onetcenter.org/database.html (CC BY 4.0, 탭 구분 텍스트 `.txt` 다운로드)
- **사용할 파일 2개**:
  1. `Occupation Data.txt`: `O*NET-SOC Code`, `Title`, `Description` (약 1,000개 표준 직무)
  2. `Alternate Titles.txt`: `O*NET-SOC Code`, `Alternate Title`, `Short Title` (**약 56,000개의 실무 별칭·약어!**)
- **정제 규칙**:
  - `Short Title`(예: `CEO`, `CTO`, `VP`, `PM`, `SWE`)과 `Alternate Title`을 `job_title_aliases (locale='en', source='onet_alt')`로 적재
  - 단, O\*NET에는 비-비즈니스 직종(예: 어업·광업 세부 직무)도 많으므로 **연락처 등장 빈도가 높은 화이트칼라·전문직·IT·경영·의료·법조·영업·서비스 대분류(SOC 11~29, 41, 43 등)를 우선 인덱싱**

### B. 유럽 ESCO (28개 언어 다국어 매핑)
- **출처**: https://esco.ec.europa.eu/en/use-esco/download (무료 CSV)
- **사용할 파일**: `occupations_en.csv`, `occupations_de.csv`, `occupations_fr.csv`, `occupations_es.csv` 등
- **정제 규칙**:
  - 공통 키 `conceptUri` (`esco_uri`)를 기준으로 각 언어별 `preferredLabel` → `job_title_localizations`, `altLabels`(줄바꿈 구분) → `job_title_aliases`에 일괄 적재

---

## 5. 전 세계 무료/일회용 이메일 도메인 리스트

- **무료 개인 이메일 (`free_personal`)**: `free-email-domains` 오픈소스 리스트 (약 4,500개: `gmail.com`, `yahoo.co.jp`, `gmx.de`, `qq.com`, `naver.com` 등)
- **일회용 이메일 (`disposable`)**: `disposable-email-domains` 오픈소스 리스트
- **TLD 자동 규칙**: `.ac.*`, `.edu` → `academic` / `.go.*`, `.gov`, `.mil` → `government` / `.or.*`, `.org` → `nonprofit`

---

## 6. On-Demand 도메인 자동 캐싱 워커 설계 (`domain_enrichment_cache`)

사전에 없는 글로벌 스타트업·중소기업 이메일(`alice@linear.app`, `bob@mistral.ai`)이 들어왔을 때의 실시간 처리 흐름입니다:

1. **사전 조회 (0.1ms)**: `email_domain_classifications` (개인/학계/정부) 및 `company_email_domains` 확인
2. **캐시 조회 (0.5ms)**: `domain_enrichment_cache`에서 `ttl_expires_at > NOW()`인 결과 확인 → hit 시 `hit_count += 1` 후 즉시 반환
3. **캐시 미스 시 경량 메타데이터 조회 (비동기 워커, 도메인당 평생 1회)**:
   - SSRF 차단(사설 IP/로컬호스트 차단) 후 `https://<domain>`에 3초 타임아웃으로 `GET` 요청 (최대 64KB HTML 헤드만 파싱)
   - 우선순위로 회사명 추출:
     1) `<script type="application/ld+json">` 내 `Organization.name`
     2) `<meta property="og:site_name">`
     3) `<title>` 앞부분 (구분자 `|`, `-`, `—`, `:` 앞의 브랜드명)
   - 추출된 메타데이터를 경량 LLM에 넘겨 `resolved_name`과 `classification`(`corporate` vs `personal_custom` vs `parked_or_dead`) 확정
   - `domain_enrichment_cache`에 **180일 TTL**로 저장
4. **자동 승격 (Quality Gate)**: `hit_count >= 5`이고 `confidence >= 0.90`인 도메인은 정식 `companies` + `company_email_domains` 테이블로 자동 승격
