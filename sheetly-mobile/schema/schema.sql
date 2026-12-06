-- Sheetly Mobile: Global Contact Normalization Reference DB Schema v2.0 (PostgreSQL 15+)
-- Architecture: Global Core (Wikidata / GLEIF / O*NET / ESCO) + Locale Packs + On-Demand Domain Cache
-- Zero PII Policy: This DB stores ONLY public/reference/anonymized domain & entity data.

-- Optional extension for multilingual fuzzy matching
-- CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ============================================================================
-- 0. LOCALE PACK REGISTRY (모듈식 언어/국가 팩 관리)
-- ============================================================================

CREATE TABLE locale_packs (
    pack_id             TEXT PRIMARY KEY,              -- e.g. 'global_en', 'ko_KR', 'ja_JP', 'de_DE'
    language_code       TEXT NOT NULL,                 -- ISO 639-1: 'en', 'ko', 'ja', 'de'
    country_code        CHAR(2),                       -- ISO 3166-1 alpha-2 (nullable for global)
    name_order          TEXT NOT NULL DEFAULT 'western'
                        CHECK (name_order IN ('western', 'east_asian', 'spanish_dual')),
    version             TEXT NOT NULL DEFAULT '1.0.0',
    is_enabled          BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- 1. GLOBAL COMPANY MASTER, LOCALIZATIONS & ALIASES
-- ============================================================================

CREATE TABLE companies (
    id                  TEXT PRIMARY KEY,              -- e.g. 'cmp_samsung_electronics', 'cmp_stripe'
    canonical_name_en   TEXT NOT NULL,                 -- 글로벌 기본 영문명 (예: 'Samsung Electronics', 'Stripe')
    canonical_name_native TEXT,                        -- 본사 현지 정식명 (예: '삼성전자', 'トヨタ自動車')
    legal_name          TEXT,                          -- 법인 등록명 (GLEIF / DART / Companies House)
    parent_company_id   TEXT REFERENCES companies(id) ON DELETE SET NULL,
    group_name          TEXT,
    category            TEXT NOT NULL,                 -- 글로벌 업종 분류
    country_code        CHAR(2) NOT NULL DEFAULT 'US', -- 본사 국가 코드
    -- 외부 글로벌 표준 식별자 (중복 병합 및 자동 갱신 핵심 키)
    wikidata_qid        TEXT UNIQUE,                   -- e.g. 'Q20718' (Samsung Electronics)
    lei_code            CHAR(20) UNIQUE,               -- GLEIF Legal Entity Identifier (20-char ISO 17442)
    primary_domain      TEXT,                          -- 대표 공식 도메인 (예: 'samsung.com', 'stripe.com')
    source_tier         SMALLINT NOT NULL DEFAULT 1,   -- 1: Curated Core, 2: Public Master (Wikidata/GLEIF/NPS), 3: Auto-Enriched
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    disambiguation_note TEXT,
    version             INTEGER NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_companies_canonical_en ON companies (canonical_name_en);
CREATE INDEX idx_companies_country_category ON companies (country_code, category);
CREATE INDEX idx_companies_primary_domain ON companies (primary_domain);

-- 다국어 회사명 테이블 (예: Google -> en:'Google', ko:'구글', ja:'グーグル', zh:'谷歌')
CREATE TABLE company_localizations (
    company_id          TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    locale              TEXT NOT NULL,                 -- e.g. 'ko', 'ja', 'zh', 'de', 'fr', 'es'
    localized_name      TEXT NOT NULL,
    source              TEXT NOT NULL DEFAULT 'wikidata',
    PRIMARY KEY (company_id, locale)
);

-- 다국어 회사 별칭 / 약어 / 구어체 / 구 상호 매핑 테이블
CREATE TABLE company_aliases (
    id                  BIGSERIAL PRIMARY KEY,
    company_id          TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    locale              TEXT NOT NULL DEFAULT 'global',-- 'global' | 'en' | 'ko' | 'ja' ...
    alias               TEXT NOT NULL,                 -- 예: '삼전', 'SEC', 'AWS', 'GMBH' 등
    alias_normalized    TEXT NOT NULL,                 -- 소문자/공백/특수문자 정규화 키
    alias_type          TEXT NOT NULL DEFAULT 'abbr',  -- 'abbr' | 'brand' | 'former_name' | 'colloquial' | 'choseong' | 'subsidiary_short'
    is_ambiguous        BOOLEAN NOT NULL DEFAULT FALSE,-- 단독 확정 금지 여부
    priority            SMALLINT NOT NULL DEFAULT 100, -- 낮을수록 우선
    source              TEXT NOT NULL DEFAULT 'seed',  -- 'seed' | 'wikidata' | 'gleif' | 'national_registry' | 'auto_promoted'
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, locale, alias_normalized)
);

CREATE INDEX idx_company_aliases_norm ON company_aliases (alias_normalized);
CREATE INDEX idx_company_aliases_locale_norm ON company_aliases (locale, alias_normalized);
-- CREATE INDEX idx_company_aliases_trgm ON company_aliases USING GIN (alias_normalized gin_trgm_ops);

-- 회사 이메일 도메인 매핑 테이블
CREATE TABLE company_email_domains (
    domain              TEXT PRIMARY KEY,              -- 소문자 도메인 (예: 'stripe.com', 'toss.im')
    company_id          TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    is_shared_group     BOOLEAN NOT NULL DEFAULT FALSE,-- 그룹 공용 도메인 여부 (예: 'samsung.com', 'korea.kr')
    confidence          NUMERIC(3,2) NOT NULL DEFAULT 0.98,
    source              TEXT NOT NULL DEFAULT 'seed',  -- 'seed' | 'wikidata' | 'domain_enrichment' | 'auto_promoted'
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_company_email_domains_company_id ON company_email_domains (company_id);

-- ============================================================================
-- 2. ON-DEMAND DOMAIN ENRICHMENT CACHE (글로벌 롱테일 기업 자동 해결 핵심)
-- ============================================================================
-- 무료 이메일 리스트에 없는 새 법인 도메인이 들어오면 1회만 메타데이터/LLM 조회 후 영구 캐싱.

CREATE TABLE email_domain_classifications (
    domain              TEXT PRIMARY KEY,              -- e.g. 'gmail.com', 'mailinator.com', 'snu.ac.kr'
    domain_type         TEXT NOT NULL
                        CHECK (domain_type IN ('free_personal', 'disposable', 'academic', 'government', 'nonprofit', 'isp')),
    provider_name       TEXT,
    country_code        CHAR(2),
    source              TEXT NOT NULL DEFAULT 'free_email_domains_list',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_email_domain_class_type ON email_domain_classifications (domain_type);

CREATE TABLE domain_enrichment_cache (
    domain              TEXT PRIMARY KEY,              -- e.g. 'acme-robotics.ai'
    resolved_company_id TEXT REFERENCES companies(id) ON DELETE SET NULL,
    resolved_name       TEXT,                          -- 추출된 회사명 (예: 'Acme Robotics')
    resolved_name_native TEXT,
    country_code        CHAR(2),
    category            TEXT,
    classification      TEXT NOT NULL DEFAULT 'corporate'
                        CHECK (classification IN ('corporate', 'academic', 'government', 'personal_custom', 'parked_or_dead', 'unknown')),
    -- 크롤링/검증 메타데이터 (Zero PII)
    http_title          TEXT,                          -- 홈페이지 <title>
    og_site_name        TEXT,                          -- <meta property="og:site_name">
    json_ld_org_name    TEXT,                          -- Schema.org Organization.name
    enrichment_source   TEXT NOT NULL DEFAULT 'homepage_meta', -- 'wikidata' | 'homepage_meta' | 'llm_verified' | 'manual'
    confidence          NUMERIC(3,2) NOT NULL DEFAULT 0.00,
    hit_count           INTEGER NOT NULL DEFAULT 1,
    last_checked_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ttl_expires_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '180 days')
);

CREATE INDEX idx_domain_cache_expires ON domain_enrichment_cache (ttl_expires_at);
CREATE INDEX idx_domain_cache_hits ON domain_enrichment_cache (hit_count DESC);

-- ============================================================================
-- 3. GLOBAL STANDARD JOB TITLES, LOCALIZATIONS & ALIASES (O*NET + ESCO + Locale Packs)
-- ============================================================================

CREATE TABLE job_titles (
    id                  TEXT PRIMARY KEY,              -- e.g. 'ttl_ceo', 'ttl_software_engineer'
    canonical_title_en  TEXT NOT NULL,                 -- 글로벌 표준 영문 직책 (예: 'CEO', 'Software Engineer')
    category            TEXT NOT NULL,                 -- 'executive' | 'leadership' | 'rank' | 'role' | 'finance_investment' | ...
    seniority_level     SMALLINT,                      -- 1 (Intern) ~ 10 (Chairman/CEO)
    -- 글로벌 표준 직업 분류 코드 매핑
    onet_soc_code       TEXT,                          -- 미국 O*NET-SOC 코드 (예: '11-1011.00', '15-1252.00')
    esco_uri            TEXT,                          -- EU ESCO URI (28개 언어 연결 키)
    disambiguation_note TEXT,
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_job_titles_category ON job_titles (category);
CREATE INDEX idx_job_titles_onet ON job_titles (onet_soc_code);

-- 다국어 표준 직책명 (예: ttl_ceo -> en:'CEO', ko:'대표이사', ja:'代表取締役', de:'Geschäftsführer')
CREATE TABLE job_title_localizations (
    job_title_id        TEXT NOT NULL REFERENCES job_titles(id) ON DELETE CASCADE,
    locale              TEXT NOT NULL,
    localized_title     TEXT NOT NULL,
    source              TEXT NOT NULL DEFAULT 'seed',  -- 'seed' | 'esco' | 'keis' | 'mois'
    PRIMARY KEY (job_title_id, locale)
);

CREATE TABLE job_title_aliases (
    id                  BIGSERIAL PRIMARY KEY,
    job_title_id        TEXT NOT NULL REFERENCES job_titles(id) ON DELETE CASCADE,
    locale              TEXT NOT NULL DEFAULT 'global',-- 'global' | 'en' | 'ko' | 'ja' ...
    alias               TEXT NOT NULL,
    alias_normalized    TEXT NOT NULL,
    alias_type          TEXT NOT NULL DEFAULT 'variant', -- 'variant' | 'honorific' | 'abbr' | 'onet_alt' | 'esco_alt'
    is_ambiguous        BOOLEAN NOT NULL DEFAULT FALSE,
    priority            SMALLINT NOT NULL DEFAULT 100,
    source              TEXT NOT NULL DEFAULT 'seed',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (job_title_id, locale, alias_normalized)
);

CREATE INDEX idx_job_title_aliases_norm ON job_title_aliases (alias_normalized);
CREATE INDEX idx_job_title_aliases_locale_norm ON job_title_aliases (locale, alias_normalized);

-- ============================================================================
-- 4. SELF-GROWING CANDIDATE QUEUE (ZERO PII, QUALITY GATE)
-- ============================================================================

CREATE TABLE alias_candidates (
    id                      BIGSERIAL PRIMARY KEY,
    entity_type             TEXT NOT NULL CHECK (entity_type IN ('company', 'job_title', 'email_domain')),
    locale                  TEXT NOT NULL DEFAULT 'global',
    raw_token               TEXT NOT NULL,
    raw_token_normalized    TEXT NOT NULL,
    suggested_canonical     TEXT NOT NULL,
    suggested_entity_id     TEXT,
    supporting_domain       TEXT,
    distinct_user_count     INTEGER NOT NULL DEFAULT 1,
    occurrence_count        INTEGER NOT NULL DEFAULT 1,
    avg_llm_confidence      NUMERIC(3,2) NOT NULL DEFAULT 0.00,
    status                  TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'approved', 'rejected', 'merged')),
    reviewed_by             TEXT,
    reviewed_at             TIMESTAMPTZ,
    first_seen_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (entity_type, locale, raw_token_normalized, suggested_canonical)
);

CREATE INDEX idx_alias_candidates_status_count
    ON alias_candidates (status, distinct_user_count DESC, avg_llm_confidence DESC);
