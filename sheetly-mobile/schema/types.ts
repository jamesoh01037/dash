/**
 * Sheetly Mobile — Contact Normalization & Reference DB TypeScript Schemas
 */

// ============================================================================
// 1. Reference DB Types (Company Alias DB & Standard Job Title DB)
// ============================================================================

export type CompanyCategory =
  | 'conglomerate_electronics'
  | 'conglomerate_auto'
  | 'conglomerate_telecom'
  | 'conglomerate_chemical_energy'
  | 'conglomerate_retail_food'
  | 'conglomerate_heavy_construction'
  | 'conglomerate_general'
  | 'tech_platform'
  | 'tech_game'
  | 'tech_startup'
  | 'tech_b2b_saas'
  | 'tech_global'
  | 'finance_bank'
  | 'finance_securities'
  | 'finance_card_insurance'
  | 'finance_vc_pe'
  | 'pharma_bio_health'
  | 'consumer_fnb_fashion'
  | 'consulting_accounting'
  | 'law_firm'
  | 'entertainment_media'
  | 'public_enterprise'
  | 'government_ministry'
  | 'hospital_medical'
  | 'university_education';

export interface CompanyAliasRecord {
  id: string;
  canonical_name: string;
  canonical_name_en?: string;
  group_name?: string;
  category: CompanyCategory;
  country_code: string;
  aliases: string[];
  /** 단독으로 나오면 오탐 위험이 있어 이메일/문맥 확인이 필요한 약어 (예: 'ㅅㅅ', '삼전', '현차') */
  ambiguous_aliases?: string[];
  email_domains: string[];
  /** 그룹 공용 도메인 여부 (예: sk.com) */
  shared_group_domains?: string[];
  disambiguation_note?: string;
}

export interface CompanyAliasDatabase {
  schema_version: string;
  updated_at: string;
  public_email_domains: string[];
  companies: CompanyAliasRecord[];
}

export type JobTitleCategory =
  | 'executive'
  | 'leadership'
  | 'rank'
  | 'role'
  | 'finance_investment'
  | 'sales_ops_field'
  | 'professional'
  | 'medical'
  | 'academic'
  | 'public'
  | 'media'
  | 'religion_arts_sports';

export interface JobTitleRecord {
  id: string;
  canonical_title: string;
  canonical_title_en?: string;
  category: JobTitleCategory;
  /** 1 (인턴/사원) ~ 10 (회장/대표) */
  seniority_level: number;
  aliases: string[];
  ambiguous_aliases?: string[];
  disambiguation_note?: string;
}

export interface JobTitleNormalizationRules {
  strip_honorific_suffixes: string[];
  strip_company_legal_affixes: string[];
  compound_title_priority: string[];
  ambiguous_patterns: Array<{
    token: string;
    non_title_examples: string[];
    rule: string;
  }>;
}

export interface JobTitleDatabase {
  schema_version: string;
  updated_at: string;
  normalization_rules: JobTitleNormalizationRules;
  job_titles: JobTitleRecord[];
}

// ============================================================================
// 2. Batch Normalization API Request / Response Types
// ============================================================================

export interface RawContactInput {
  /** 원본 연락처 고유 ID (Google resourceName 또는 기기 연락처 ID) */
  id: string;
  display_name?: string | null;
  family_name?: string | null;
  given_name?: string | null;
  middle_name?: string | null;
  nickname?: string | null;
  company?: string | null;
  department?: string | null;
  job_title?: string | null;
  phones?: Array<{ label?: string | null; value: string }>;
  emails?: Array<{ label?: string | null; value: string }>;
  notes?: string | null;
  groups?: string[];
}

export interface BatchNormalizeRequest {
  request_id: string;
  source: 'google_contacts' | 'ios_contacts' | 'android_contacts' | 'json_upload';
  locale?: 'ko-KR' | 'en-US';
  options?: {
    /** 회사명 약어를 정식 명칭으로 확장할지 여부 (기본: true) */
    expand_company_aliases?: boolean;
    /** 직책 뒤 '님' 등 호칭 제거 여부 (기본: true) */
    strip_honorifics?: boolean;
    /** 전화번호 E.164 또는 국내 표준 포맷팅 여부 (기본: true) */
    format_phones?: boolean;
    /** 파싱에 실패하거나 애매한 텍스트를 notes에 보존할지 여부 (기본: true) */
    preserve_unparsed_in_notes?: boolean;
  };
  contacts: RawContactInput[];
}

export type ConfidenceLevel = 'high' | 'medium' | 'low';

export interface NormalizedContactOutput {
  /** 입력의 id와 1:1 정확히 일치해야 함 */
  id: string;
  contact_type: 'person' | 'business_or_place' | 'service' | 'unknown';
  family_name: string | null;
  given_name: string | null;
  /** 표시용 정리된 이름 (예: '김철수' 또는 상호 '강남 세브란스 치과') */
  display_name: string | null;
  company: string | null;
  department: string | null;
  job_title: string | null;
  phones: Array<{ label: string; value: string }>;
  emails: Array<{ label: string; value: string }>;
  /** 기존 메모 + 파싱되지 않고 보존된 부가 정보 */
  notes: string | null;

  /** 정규화 메타데이터 (자동 반영 / 검토 분류용) */
  meta: {
    confidence: ConfidenceLevel;
    confidence_score: number; // 0.00 ~ 1.00
    needs_review: boolean;
    review_reason?: string | null;
    matched_company_id?: string | null;
    matched_title_id?: string | null;
    signals_used: Array<
      | 'company_alias_db'
      | 'email_domain_db'
      | 'job_title_db'
      | 'batch_cluster_pattern'
      | 'llm_inference'
    >;
    /** 원본에서 추출했지만 필드에 넣지 않고 notes에 보존한 조각 */
    unparsed_tokens?: string[];
  };
}

export interface BatchNormalizeResponse {
  request_id: string;
  job_id: string;
  status: 'completed' | 'partial_failed' | 'failed';
  summary: {
    total: number;
    high_confidence: number;
    medium_confidence: number;
    low_confidence: number;
    needs_review_count: number;
  };
  results: NormalizedContactOutput[];
}
