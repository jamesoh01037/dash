/**
 * Sheetly Mobile — Global Contact Normalization & Reference DB TypeScript Schemas (v2.0)
 * Architecture: Global Core (Wikidata / GLEIF / O*NET / ESCO) + Locale Packs + On-Demand Domain Cache
 */

// ============================================================================
// 1. Global Reference DB Types (Companies, Locale Packs, Domain Cache, Titles)
// ============================================================================

export type NameOrder = 'western' | 'east_asian' | 'spanish_dual';

export interface LocalePackMetadata {
  pack_id: string; // e.g. 'global_en', 'ko_KR', 'ja_JP', 'de_DE'
  language_code: string; // ISO 639-1
  country_code?: string | null; // ISO 3166-1 alpha-2
  name_order: NameOrder;
  version: string;
}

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
  /** 기본 표시명 (로케일 팩에서는 현지명, 글로벌 코어에서는 영문명) */
  canonical_name: string;
  canonical_name_en?: string;
  /** 다국어 명칭 맵 (예: { en: 'Google', ko: '구글', ja: 'グーグル' }) */
  localizations?: Record<string, string>;
  /** 글로벌 표준 식별자 */
  wikidata_qid?: string; // e.g. 'Q95' (Google), 'Q20718' (Samsung Electronics)
  lei_code?: string; // 20-char GLEIF LEI
  group_name?: string;
  category: CompanyCategory;
  country_code: string;
  source_tier?: 1 | 2 | 3;
  aliases: string[];
  /** 단독으로 나오면 오탐 위험이 있어 이메일/문맥 확인이 필요한 약어 */
  ambiguous_aliases?: string[];
  email_domains: string[];
  shared_group_domains?: string[];
  disambiguation_note?: string;
}

export interface CompanyAliasDatabase {
  schema_version: string;
  updated_at: string;
  pack_id?: string;
  public_email_domains: string[];
  companies: CompanyAliasRecord[];
}

export type EmailDomainClass =
  | 'corporate'
  | 'free_personal'
  | 'disposable'
  | 'academic'
  | 'government'
  | 'nonprofit'
  | 'personal_custom'
  | 'parked_or_dead'
  | 'unknown';

export interface DomainEnrichmentCacheRecord {
  domain: string;
  resolved_company_id?: string | null;
  resolved_name?: string | null;
  resolved_name_native?: string | null;
  hq_address?: string | null;
  country_code?: string | null;
  category?: string | null;
  classification: EmailDomainClass;
  http_title?: string | null;
  og_site_name?: string | null;
  json_ld_org_name?: string | null;
  enrichment_source: 'wikidata' | 'homepage_meta' | 'llm_verified' | 'manual';
  confidence: number;
  hit_count: number;
  last_checked_at: string;
  ttl_expires_at: string;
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
  /** 다국어 표준 직책명 (예: { en: 'CEO', ko: '대표이사', ja: '代表取締役', de: 'Geschäftsführer' }) */
  localizations?: Record<string, string>;
  /** 글로벌 표준 직업 분류 코드 */
  onet_soc_code?: string; // e.g. '11-1011.00'
  esco_uri?: string;
  category: JobTitleCategory;
  seniority_level: number;
  aliases: string[];
  ambiguous_aliases?: string[];
  disambiguation_note?: string;
}

export interface JobTitleNormalizationRules {
  strip_honorific_suffixes: string[];
  strip_western_prefixes?: string[]; // e.g. 'Mr.', 'Ms.', 'Mrs.', 'Dr.', 'Prof.'
  strip_western_suffixes?: string[]; // e.g. 'Jr.', 'Sr.', 'III', 'PhD', 'MD', 'CPA', 'MBA'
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
  pack_id?: string;
  normalization_rules: JobTitleNormalizationRules;
  job_titles: JobTitleRecord[];
}

// ============================================================================
// 2. Global Batch Normalization API Request / Response Types
// ============================================================================

export interface RawContactInput {
  id: string;
  display_name?: string | null;
  honorific_prefix?: string | null;
  family_name?: string | null;
  given_name?: string | null;
  middle_name?: string | null;
  name_suffix?: string | null;
  nickname?: string | null;
  company?: string | null;
  department?: string | null;
  job_title?: string | null;
  /** 복수 소속 입력 (Google People API `organizations[]` 등) */
  organizations?: Array<{
    company?: string;
    name?: string;
    department?: string;
    job_title?: string;
    title?: string;
    current?: boolean;
  }>;
  phones?: Array<{ label?: string | null; value: string }>;
  emails?: Array<{ label?: string | null; value: string }>;
  notes?: string | null;
  groups?: string[];
  /** Google People API metadata.sources[].updateTime (ISO-8601) */
  metadata_update_time?: string | null;
  /** 기존 Google Contacts events 배열 */
  events?: Array<{
    type?: string;
    formattedType?: string;
    date?: { year?: number; month?: number; day?: number };
  }>;
  /** 선택: Gmail 최초 수발신일 / Google Calendar 최초 미팅일 (ISO-8601) */
  first_email_date?: string | null;
  first_calendar_date?: string | null;
}

export interface BatchNormalizeRequest {
  request_id: string;
  source: 'google_contacts' | 'ios_contacts' | 'android_contacts' | 'json_upload' | 'mcp_client';
  /** 사용자 기기/계정 기본 로케일 (예: 'en-US', 'ko-KR', 'ja-JP') — 로컬 전화번호 기본 국가 추정에 사용 */
  default_locale?: string;
  default_country_code?: string; // ISO 3166-1 alpha-2 (e.g. 'US', 'KR', 'JP')
  options?: {
    expand_company_aliases?: boolean;
    strip_honorifics?: boolean;
    phone_format?: 'e164' | 'international' | 'national_if_local';
    enable_domain_enrichment?: boolean;
    preserve_unparsed_in_notes?: boolean;
    /** 정렬용 특수문자/숫자 접두사('★', '001 ') 제거 여부 (기본: false = 원문 보존) */
    strip_sort_prefixes?: boolean;
    /** 출력 회사/직책 표기 언어 ('auto' = 연락처 자체 언어 유지, 또는 'en', 'ko' 등 지정) */
    output_language?: 'auto' | string;
  };
  contacts: RawContactInput[];
}

export type ConfidenceLevel = 'high' | 'medium' | 'low';

export interface NormalizedPhone {
  label: string;
  value: string; // Formatted display value
  e164?: string | null; // e.g. '+14155551234', '+821012345678'
  country_code?: string | null; // e.g. 'US', 'KR', 'JP'
  phone_type?: 'MOBILE' | 'FIXED_LINE' | 'FIXED_LINE_OR_MOBILE' | 'VOIP' | 'TOLL_FREE' | 'SHARED_COST' | 'UNKNOWN';
  is_valid?: boolean;
}

export interface NormalizedEmail {
  label: string;
  value: string;
  domain: string;
  classification: EmailDomainClass;
  inferred_website?: string | null;
  subdomain_hint?: string | null;
  role_hint?: string | null;
  inferred_name_hint?: {
    given: string;
    family: string;
    formatted: string;
  } | null;
}

export interface OrganizationEntry {
  company: string;
  department?: string | null;
  job_title?: string | null;
  relation: 'primary' | 'concurrent' | 'former';
  is_current: boolean;
  matched_company_id?: string | null;
  matched_title_id?: string | null;
}

export interface GoogleOrganizationPayload {
  name: string;
  department?: string;
  title?: string;
  current: boolean;
  type: 'work';
}

export interface NormalizedContactOutput {
  id: string;
  contact_type:
    | 'person'
    | 'business_or_place'
    | 'service'
    | 'personal_relation'
    | 'blocked_or_spam'
    | 'unknown';
  /** iOS Contacts 반영 시 건물 아이콘 표시용 플래그 */
  ios_contact_type?: 'person' | 'organization';
  /** 가게/기관 자동 분류 카테고리 (Google Contacts 라벨 자동화용) */
  place_category?: string | null;
  detected_locale?: string | null; // e.g. 'en-US', 'ko-KR', 'ja-JP'
  honorific_prefix?: string | null; // e.g. 'Dr.', 'Prof.'
  family_name: string | null;
  given_name: string | null;
  middle_name?: string | null;
  name_suffix?: string | null; // e.g. 'Jr.', 'PhD', 'MD'
  nickname?: string | null;
  display_name: string | null;
  company: string | null;
  department: string | null;
  job_title: string | null;
  /** 2·3번째 겸직 또는 이전 경력 목록 */
  additional_organizations?: OrganizationEntry[];
  /** Google People API `Person.organizations[]`에 바로 전송할 배열 */
  google_organizations_payload?: GoogleOrganizationPayload[];
  website?: string | null;
  /** 도메인 JSON-LD/법인DB에서 추출된 본사(HQ) 대표 주소 (보조 정보) */
  company_hq_address?: string | null;
  phones: NormalizedPhone[];
  emails: NormalizedEmail[];
  notes: string | null;
  /** 나중에 편하게 검토할 수 있도록 제안된 Google Contacts 라벨 목록 */
  suggested_groups?: string[];
  inferred_added_date?: {
    date: string;
    precision: 'day' | 'month';
    source:
      | 'existing_event'
      | 'gmail_first_message'
      | 'calendar_first_meeting'
      | 'notes_date'
      | 'group_label_date'
      | 'google_update_time';
    confidence: number;
    google_event_payload: {
      date: { year: number; month: number; day?: number };
      type: string;
      formattedType: string;
    };
  } | null;

  meta: {
    confidence: ConfidenceLevel;
    confidence_score: number;
    needs_review: boolean;
    review_reason?: string | null;
    matched_company_id?: string | null;
    matched_wikidata_qid?: string | null;
    matched_title_id?: string | null;
    signals_used: Array<
      | 'company_alias_db'
      | 'email_domain_db'
      | 'domain_enrichment_cache'
      | 'libphonenumber'
      | 'job_title_db'
      | 'batch_cluster_pattern'
      | 'llm_inference'
    >;
    unparsed_tokens?: string[];
    /** Do No Harm 안전 가드레일 플래그 */
    safety_flags?: string[];
    /** 정렬 접두사('★', '001 ')가 감지되어 즐겨찾기(Star) 전환 제안 여부 */
    suggest_star?: boolean;
  };
}

export interface DuplicateMergeCandidate {
  contact_ids: string[];
  matched_on: 'phone_e164' | 'email';
  matched_value: string;
  merge_type: 'exact_duplicate' | 'career_change_or_concurrent';
  companies_involved: string[];
  recommendation: string;
}

export interface GoogleContactGroupPlan {
  group_key: 'needs_review' | 'duplicates' | 'stale' | 'spam';
  group_name: string;
  contact_ids: string[];
  count: number;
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
    duplicate_merge_count?: number;
  };
  duplicate_merge_candidates?: DuplicateMergeCandidate[];
  /** Google People API `contactGroups.members.modify` 일괄 배정 계획 */
  google_contact_groups_plan?: GoogleContactGroupPlan[];
  results: NormalizedContactOutput[];
}
