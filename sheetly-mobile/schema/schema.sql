-- Sheetly Mobile: Contact Normalization Reference DB Schema (PostgreSQL 15+)
-- Purpose:
--   1. Fast exact/fuzzy/domain lookup for Company Aliases before LLM batch calls
--   2. Standard Job Title & Rank taxonomy + alias normalization
--   3. Self-growing candidate queue with quality gate (zero PII stored)

-- Optional extension for Korean/English fuzzy trigram matching
-- CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ============================================================================
-- 1. COMPANY MASTER & ALIASES
-- ============================================================================

CREATE TABLE companies (
    id                  TEXT PRIMARY KEY,              -- e.g. 'cmp_samsung_electronics'
    canonical_name      TEXT NOT NULL,                 -- 정식/표준 국문명 (예: '삼성전자')
    canonical_name_en   TEXT,                          -- 표준 영문명 (예: 'Samsung Electronics')
    legal_name          TEXT,                          -- 법인명 (예: '삼성전자 주식회사')
    group_name          TEXT,                          -- 소속 그룹 (예: '삼성그룹')
    category            TEXT NOT NULL,                 -- 업종 분류 (예: 'tech_electronics', 'finance_bank', 'startup_fintech')
    country_code        CHAR(2) NOT NULL DEFAULT 'KR',
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    disambiguation_note TEXT,                          -- 동음이의어/혼동 주의 메모 (LLM 힌트용)
    version             INTEGER NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_companies_canonical_name ON companies (canonical_name);
CREATE INDEX idx_companies_category ON companies (category);

-- 회사 별칭/약어/구어체/초성 매핑 테이블
CREATE TABLE company_aliases (
    id                  BIGSERIAL PRIMARY KEY,
    company_id          TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    alias               TEXT NOT NULL,                 -- 원본 별칭 (예: '삼전', 'SEC', '삼성전자(주)')
    alias_normalized    TEXT NOT NULL,                 -- 소문자/공백제거/특수문자제거 정규화 키
    alias_type          TEXT NOT NULL DEFAULT 'abbr',  -- 'abbr' | 'english' | 'former_name' | 'colloquial' | 'choseong' | 'subsidiary_short'
    is_ambiguous        BOOLEAN NOT NULL DEFAULT FALSE,-- true면 단독 확정 금지, 문맥(이메일 등) 확인 필요 (예: 'ㅅㅅ', '삼전')
    priority            SMALLINT NOT NULL DEFAULT 100, -- 동일 alias 충돌 시 우선순위 (낮을수록 우선)
    source              TEXT NOT NULL DEFAULT 'seed',  -- 'seed' | 'public_dart' | 'auto_promoted' | 'manual'
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, alias_normalized)
);

CREATE INDEX idx_company_aliases_norm ON company_aliases (alias_normalized);
CREATE INDEX idx_company_aliases_company_id ON company_aliases (company_id);
-- CREATE INDEX idx_company_aliases_trgm ON company_aliases USING GIN (alias_normalized gin_trgm_ops);

-- 회사 이메일 도메인 매핑 테이블 (정확도 99% 핵심 시그널)
CREATE TABLE company_email_domains (
    domain              TEXT PRIMARY KEY,              -- 소문자 도메인 (예: 'samsung.com', 'toss.im')
    company_id          TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    is_shared_group     BOOLEAN NOT NULL DEFAULT FALSE,-- 그룹 공용 도메인 여부 (예: 'sk.com', 'lg.com' 등은 계열사 확정 보류)
    confidence          NUMERIC(3,2) NOT NULL DEFAULT 0.98,
    source              TEXT NOT NULL DEFAULT 'seed',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_company_email_domains_company_id ON company_email_domains (company_id);

-- 공용 무료 이메일 도메인 (회사 추론 제외 대상: gmail.com, naver.com, daum.net 등)
CREATE TABLE public_email_domains (
    domain              TEXT PRIMARY KEY,
    provider_name       TEXT
);

-- ============================================================================
-- 2. STANDARD JOB TITLES & ALIASES
-- ============================================================================

CREATE TABLE job_titles (
    id                  TEXT PRIMARY KEY,              -- e.g. 'ttl_ceo', 'ttl_team_lead'
    canonical_title     TEXT NOT NULL,                 -- 표준 국문 직책 (예: '대표이사', '팀장', '부장')
    canonical_title_en  TEXT,                          -- 표준 영문 직책 (예: 'CEO', 'Team Lead', 'General Manager')
    category            TEXT NOT NULL,                 -- 'executive' | 'leadership' | 'rank' | 'professional' | 'academic' | 'medical' | 'public' | 'media' | 'role'
    seniority_level     SMALLINT,                      -- 1(인턴/사원) ~ 10(회장/대표) 정렬·우선순위용
    disambiguation_note TEXT,                          -- 예: '과장'은 일반 기업 직급 또는 병원 진료과장
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_job_titles_category ON job_titles (category);

CREATE TABLE job_title_aliases (
    id                  BIGSERIAL PRIMARY KEY,
    job_title_id        TEXT NOT NULL REFERENCES job_titles(id) ON DELETE CASCADE,
    alias               TEXT NOT NULL,                 -- 예: '대표님', '대표', 'CEO', 'C.E.O', '사장님'
    alias_normalized    TEXT NOT NULL,
    alias_type          TEXT NOT NULL DEFAULT 'variant', -- 'variant' | 'honorific' | 'english' | 'abbr' | 'slang'
    is_ambiguous        BOOLEAN NOT NULL DEFAULT FALSE,  -- 예: '대리'(대리점 vs 직급), '프로'(골프프로 vs 삼성 프로)
    priority            SMALLINT NOT NULL DEFAULT 100,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (job_title_id, alias_normalized)
);

CREATE INDEX idx_job_title_aliases_norm ON job_title_aliases (alias_normalized);

-- ============================================================================
-- 3. SELF-GROWING CANDIDATE QUEUE (ZERO PII)
-- ============================================================================
-- 주의: 절대 이름/전화번호/이메일 로컬파트 등 PII를 저장하지 않음.
-- 익명화된 (원본 회사/직책 문자열, 이메일 도메인, LLM 제안값) 통계만 집계.

CREATE TABLE alias_candidates (
    id                      BIGSERIAL PRIMARY KEY,
    entity_type             TEXT NOT NULL CHECK (entity_type IN ('company', 'job_title', 'email_domain')),
    raw_token               TEXT NOT NULL,             -- 익명화된 원본 토큰 (예: '리벨리온', 'rebellions.ai')
    raw_token_normalized    TEXT NOT NULL,
    suggested_canonical     TEXT NOT NULL,             -- LLM이 제안한 표준명
    suggested_entity_id     TEXT,                      -- 기존 companies.id 또는 job_titles.id (있을 경우)
    supporting_domain       TEXT,                      -- 함께 등장한 회사 이메일 도메인 (옵션)
    distinct_user_count     INTEGER NOT NULL DEFAULT 1,-- 서로 다른 사용자 수 (오염 방지 핵심 지표)
    occurrence_count        INTEGER NOT NULL DEFAULT 1,-- 총 등장 횟수
    avg_llm_confidence      NUMERIC(3,2) NOT NULL DEFAULT 0.00,
    status                  TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'approved', 'rejected', 'merged')),
    reviewed_by             TEXT,
    reviewed_at             TIMESTAMPTZ,
    first_seen_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (entity_type, raw_token_normalized, suggested_canonical)
);

CREATE INDEX idx_alias_candidates_status_count
    ON alias_candidates (status, distinct_user_count DESC, avg_llm_confidence DESC);
