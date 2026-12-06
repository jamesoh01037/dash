"""
Sheetly Mobile — Zero-PII Self-Growing Alias Candidate Collector (v2.4)

Automatically extracts anonymized entity patterns from normalized batch results
and stores them in SQLite (`alias_candidates` — mirrors PostgreSQL schema v2.0).

Strict Privacy (Zero PII):
  - NEVER stores person names, phone numbers, email local parts, or notes.
  - Tracks `distinct_user_count` via one-way SHA-256 user hash so one user cannot
    poison the shared dictionary (Quality Gate).
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _norm_token(text: str) -> str:
    return re.sub(r"[\s\-_().·•]", "", text.strip().lower())


def _hash_user(user_id: str) -> str:
    return hashlib.sha256(f"sheetly-anon-v1:{user_id}".encode("utf-8")).hexdigest()[:32]


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9가-힣]+", "_", text.strip().lower()).strip("_")
    return slug[:40] or "unknown"


class CandidateCollector:
    """SQLite-backed Zero-PII candidate collector with Quality Gate and promotion exporter."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alias_candidates (
                    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type             TEXT NOT NULL CHECK (entity_type IN ('company', 'job_title', 'email_domain')),
                    locale                  TEXT NOT NULL DEFAULT 'global',
                    raw_token               TEXT NOT NULL,
                    raw_token_normalized    TEXT NOT NULL,
                    suggested_canonical     TEXT NOT NULL,
                    supporting_domain       TEXT,
                    distinct_user_count     INTEGER NOT NULL DEFAULT 0,
                    occurrence_count        INTEGER NOT NULL DEFAULT 0,
                    avg_llm_confidence      REAL NOT NULL DEFAULT 0.0,
                    status                  TEXT NOT NULL DEFAULT 'pending'
                                            CHECK (status IN ('pending', 'approved', 'rejected', 'merged')),
                    first_seen_at           TEXT NOT NULL,
                    last_seen_at            TEXT NOT NULL,
                    UNIQUE (entity_type, locale, raw_token_normalized, suggested_canonical)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS candidate_user_votes (
                    candidate_id    INTEGER NOT NULL REFERENCES alias_candidates(id) ON DELETE CASCADE,
                    user_hash       TEXT NOT NULL,
                    PRIMARY KEY (candidate_id, user_hash)
                )
                """
            )

    def _record_candidate(
        self,
        conn: sqlite3.Connection,
        entity_type: str,
        locale: str,
        raw_token: str,
        suggested_canonical: str,
        supporting_domain: str | None,
        confidence: float,
        user_hash: str,
    ) -> None:
        tok = raw_token.strip()
        norm = _norm_token(tok)
        if len(norm) < 2:
            return
        now_iso = datetime.now(timezone.utc).isoformat()

        row = conn.execute(
            """
            SELECT id, occurrence_count, avg_llm_confidence, supporting_domain
            FROM alias_candidates
            WHERE entity_type = ? AND locale = ? AND raw_token_normalized = ? AND suggested_canonical = ?
            """,
            (entity_type, locale, norm, suggested_canonical.strip()),
        ).fetchone()

        if row is None:
            cur = conn.execute(
                """
                INSERT INTO alias_candidates (
                    entity_type, locale, raw_token, raw_token_normalized,
                    suggested_canonical, supporting_domain, distinct_user_count,
                    occurrence_count, avg_llm_confidence, status, first_seen_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?, 'pending', ?, ?)
                """,
                (
                    entity_type,
                    locale,
                    tok,
                    norm,
                    suggested_canonical.strip(),
                    supporting_domain,
                    round(confidence, 4),
                    now_iso,
                    now_iso,
                ),
            )
            cid = cur.lastrowid
            conn.execute(
                "INSERT OR IGNORE INTO candidate_user_votes (candidate_id, user_hash) VALUES (?, ?)",
                (cid, user_hash),
            )
        else:
            cid = row["id"]
            occ = int(row["occurrence_count"])
            prev_avg = float(row["avg_llm_confidence"])
            new_occ = occ + 1
            new_avg = ((prev_avg * occ) + confidence) / new_occ
            dom = row["supporting_domain"] or supporting_domain

            cur_vote = conn.execute(
                "INSERT OR IGNORE INTO candidate_user_votes (candidate_id, user_hash) VALUES (?, ?)",
                (cid, user_hash),
            )
            added_user = 1 if cur_vote.rowcount > 0 else 0

            conn.execute(
                """
                UPDATE alias_candidates
                SET occurrence_count = ?,
                    distinct_user_count = distinct_user_count + ?,
                    avg_llm_confidence = ?,
                    supporting_domain = ?,
                    last_seen_at = ?
                WHERE id = ?
                """,
                (new_occ, added_user, round(new_avg, 4), dom, now_iso, cid),
            )

    def ingest_batch_results(
        self,
        results: list[dict[str, Any]],
        user_id: str = "anonymous",
        locale: str = "global",
    ) -> int:
        """
        Extract ONLY non-PII unregistered company/domain and job_title patterns from a batch
        and upsert them into `alias_candidates`. Returns number of candidate observations recorded.
        """
        user_hash = _hash_user(user_id)
        recorded = 0

        with self._connect() as conn:
            for r in results:
                if r.get("contact_type") != "person":
                    continue
                meta = r.get("meta") or {}
                conf = float(meta.get("confidence_score", 0.0))
                contact_locale = (r.get("detected_locale") or locale or "global").split("-")[0].lower()

                # 1. Unregistered company + corporate email domain
                company = (r.get("company") or "").strip()
                if company and not meta.get("matched_company_id"):
                    corp_domains = [
                        e.get("domain")
                        for e in (r.get("emails") or [])
                        if e.get("classification") == "corporate" and e.get("domain")
                    ]
                    # Only collect unregistered companies backed by a corporate domain (prevents personal noise!)
                    if corp_domains:
                        self._record_candidate(
                            conn,
                            entity_type="company",
                            locale=contact_locale,
                            raw_token=company,
                            suggested_canonical=company,
                            supporting_domain=corp_domains[0],
                            confidence=conf,
                            user_hash=user_hash,
                        )
                        recorded += 1

                # 2. Unregistered job title (non-empty, >= 2 chars, not already in Tier 1 DB)
                job_title = (r.get("job_title") or "").strip()
                if job_title and not meta.get("matched_title_id") and len(job_title) >= 2:
                    self._record_candidate(
                        conn,
                        entity_type="job_title",
                        locale=contact_locale,
                        raw_token=job_title,
                        suggested_canonical=job_title,
                        supporting_domain=None,
                        confidence=conf,
                        user_hash=user_hash,
                    )
                    recorded += 1

        return recorded

    def get_promotable_candidates(
        self,
        min_distinct_users: int = 3,
        min_confidence: float = 0.80,
        entity_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Quality Gate: return candidates seen across >= min_distinct_users with high confidence."""
        sql = """
            SELECT * FROM alias_candidates
            WHERE status = 'pending'
              AND distinct_user_count >= ?
              AND avg_llm_confidence >= ?
        """
        params: list[Any] = [min_distinct_users, min_confidence]
        if entity_type:
            sql += " AND entity_type = ?"
            params.append(entity_type)
        sql += " ORDER BY distinct_user_count DESC, occurrence_count DESC, avg_llm_confidence DESC"

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def export_promotable_companies(
        self,
        min_distinct_users: int = 3,
        min_confidence: float = 0.80,
    ) -> list[dict[str, Any]]:
        """Format Quality-Gate-passing company candidates into Tier-1 CompanyAliasRecord dicts."""
        cands = self.get_promotable_candidates(
            min_distinct_users=min_distinct_users,
            min_confidence=min_confidence,
            entity_type="company",
        )
        exported: list[dict[str, Any]] = []
        for c in cands:
            name = c["suggested_canonical"]
            exported.append(
                {
                    "id": f"cmp_auto_{_slugify(name)}",
                    "canonical_name": name,
                    "category": "tech_startup",
                    "country_code": "KR" if c["locale"] == "ko" else "US",
                    "source_tier": 3,
                    "aliases": [c["raw_token"]] if c["raw_token"] != name else [],
                    "email_domains": [c["supporting_domain"]] if c.get("supporting_domain") else [],
                }
            )
        return exported
