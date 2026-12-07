# Sheetly Mobile — Data Source Fetcher & Importer Guide

`fetch_data_sources.py`는 외부 패키지 설치 없이 **Python 3.9+ 표준 라이브러리만**으로 글로벌·국가별 오픈 데이터를 받아 `sheetly-mobile/data/generated/`에 Sheetly `v2.0` JSON 포맷으로 정제합니다.

---

## 1. API 키 없이 1줄로 바로 받기 (온라인 직접 수집)

터미널에서 아래 명령어 한 줄로 **Wikidata(글로벌 기업·도메인) + 무료 이메일 리스트(~4,500개) + 미국 SEC EDGAR 상장사 + 미국 O\*NET 직책/별칭(56,000+)**을 한 번에 다운로드 및 정제할 수 있습니다:

```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --fetch wikidata free-email-domains sec-edgar onet \
  --wikidata-limit 3000
```

> **한국 DART 상장/공시 법인**까지 받으려면 (무료 API 키: https://opendart.fss.or.kr):
> ```bash
> DART_API_KEY="YOUR_DART_KEY" python3 sheetly-mobile/scripts/fetch_data_sources.py --fetch kr-dart
> ```

---

## 2. 대용량 공공 CSV 파일 임포트 (스트리밍 처리)

포털에서 무료 CSV를 다운받아 `sheetly-mobile/data/raw/`에 넣은 뒤 실행하면 메모리 부담 없이 정제·필터링됩니다:

### 🇰🇷 한국 국민연금 가입 사업장 (정상 + 5인 이상 자동 필터)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --kr-nps-csv sheetly-mobile/data/raw/nps_workplaces.csv \
  --min-employees 5
```

### 🌍 GLEIF 글로벌 법인 마스터 (250만+ Active 법인)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --gleif-csv sheetly-mobile/data/raw/gleif_golden_copy.csv
```

### 🇬🇧 영국 Companies House (`BasicCompanyData`)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --uk-ch-csv sheetly-mobile/data/raw/BasicCompanyData.csv
```

### 🇯🇵 일본 국세청 법인번호 (NTA)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --jp-nta-csv sheetly-mobile/data/raw/00_zenkoku_all.csv
```

### 🇸🇬 싱가포르 ACRA 등록 법인 (`data.gov.sg`)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --sg-acra-csv sheetly-mobile/data/raw/acra_entities.csv
```

### 🇫🇷 프랑스 INSEE SIRENE (`StockUniteLegale` CSV)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --fr-sirene-csv sheetly-mobile/data/raw/StockUniteLegale.csv
```

### 🇪🇺 EU ESCO 다국어 직책 (28개 언어: `en`, `de`, `fr`, `es` 등)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --esco-csv sheetly-mobile/data/raw/occupations_de.csv \
  --esco-lang de
```

### 🇰🇷 한국 행정안전부 공공 직위·직급 코드표 (`code.go.kr`)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --kr-mois-csv sheetly-mobile/data/raw/mois_positions.csv
```

### 🇰🇷 한국고용정보원 직업·직무 명칭 (`keis.or.kr`)
```bash
python3 sheetly-mobile/scripts/fetch_data_sources.py \
  --kr-keis-csv sheetly-mobile/data/raw/keis_occupations.csv
```

---

## 3. 생성 결과물 위치
- 원본 파일: `sheetly-mobile/data/raw/` (`.gitignore` 처리됨)
- 정제된 Sheetly `v2.0` JSON: `sheetly-mobile/data/generated/` (`.gitignore` 처리됨)
  - `free_email_domains.json`이 생성되면 `engine/email_classifier.py`가 **자동으로 인식**하여 무료 메일 4,500+개를 즉시 반영합니다!
