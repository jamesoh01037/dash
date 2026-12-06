import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, '..');

function loadJson(relPath) {
  const fullPath = path.join(root, relPath);
  return JSON.parse(fs.readFileSync(fullPath, 'utf8'));
}

function norm(str) {
  return str.toLowerCase().replace(/[\s\-_().]/g, '');
}

const companyDb = loadJson('data/company_aliases.json');
const titleDb = loadJson('data/job_titles.json');
const sampleIo = loadJson('data/sample_contacts_io.json');

let errors = 0;
let warnings = 0;

// 1. Validate companies
const companyIds = new Set();
const aliasOwner = new Map();
const domainOwner = new Map();
let totalCompanyAliases = 0;
let totalEmailDomains = 0;

for (const c of companyDb.companies) {
  if (companyIds.has(c.id)) {
    console.error(`[ERROR] Duplicate company id: ${c.id}`);
    errors++;
  }
  companyIds.add(c.id);

  for (const a of c.aliases || []) {
    totalCompanyAliases++;
    const key = norm(a);
    if (aliasOwner.has(key) && aliasOwner.get(key) !== c.id) {
      console.warn(`[WARN] Company alias collision "${a}" (${key}): ${aliasOwner.get(key)} vs ${c.id}`);
      warnings++;
    } else {
      aliasOwner.set(key, c.id);
    }
  }

  const shared = new Set(c.shared_group_domains || []);
  for (const d of c.email_domains || []) {
    totalEmailDomains++;
    const key = d.toLowerCase();
    if (companyDb.public_email_domains.includes(key)) {
      console.error(`[ERROR] Public email domain mistakenly listed in company ${c.id}: ${key}`);
      errors++;
    }
    if (domainOwner.has(key) && domainOwner.get(key) !== c.id && !shared.has(key)) {
      console.warn(`[WARN] Shared email domain not marked in shared_group_domains: ${key} (${domainOwner.get(key)} vs ${c.id})`);
      warnings++;
    }
    domainOwner.set(key, c.id);
  }
}

// 2. Validate job titles
const titleIds = new Set();
const titleAliasOwner = new Map();
let totalTitleAliases = 0;

for (const t of titleDb.job_titles) {
  if (titleIds.has(t.id)) {
    console.error(`[ERROR] Duplicate job title id: ${t.id}`);
    errors++;
  }
  titleIds.add(t.id);

  for (const a of t.aliases || []) {
    totalTitleAliases++;
    const key = norm(a);
    if (titleAliasOwner.has(key) && titleAliasOwner.get(key) !== t.id) {
      console.warn(`[WARN] Job title alias collision "${a}" (${key}): ${titleAliasOwner.get(key)} vs ${t.id}`);
      warnings++;
    } else {
      titleAliasOwner.set(key, t.id);
    }
  }
}

// 3. Validate sample_contacts_io references
const reqIds = new Set(sampleIo.request.contacts.map((c) => c.id));
for (const r of sampleIo.expected_response.results) {
  if (!reqIds.has(r.id)) {
    console.error(`[ERROR] Sample output id "${r.id}" missing from request`);
    errors++;
  }
  if (r.meta.matched_company_id && !companyIds.has(r.meta.matched_company_id)) {
    console.error(`[ERROR] Sample matched_company_id "${r.meta.matched_company_id}" not found in company_aliases.json`);
    errors++;
  }
  if (r.meta.matched_title_id && !titleIds.has(r.meta.matched_title_id)) {
    console.error(`[ERROR] Sample matched_title_id "${r.meta.matched_title_id}" not found in job_titles.json`);
    errors++;
  }
}

console.log('=== Sheetly Mobile Reference DB Validation Summary ===');
console.log(`Companies:         ${companyDb.companies.length}`);
console.log(`Company Aliases:   ${totalCompanyAliases}`);
console.log(`Email Domains:     ${totalEmailDomains} (Public excluded: ${companyDb.public_email_domains.length})`);
console.log(`Standard Titles:   ${titleDb.job_titles.length}`);
console.log(`Title Aliases:     ${totalTitleAliases}`);
console.log(`Sample Contacts:   ${sampleIo.request.contacts.length}`);
console.log(`Errors: ${errors}, Warnings: ${warnings}`);

if (errors > 0) process.exit(1);
