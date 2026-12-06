#!/usr/bin/env python3
"""
Sheetly Mobile — CLI Batch Normalization Runner

Examples:
  # Offline deterministic mode (no API key needed)
  python3 sheetly-mobile/engine/run_batch.py --input sheetly-mobile/data/sample_contacts_io.json

  # Live Gemini API mode (requires GEMINI_API_KEY)
  GEMINI_API_KEY=... python3 sheetly-mobile/engine/run_batch.py \
      --input sheetly-mobile/data/sample_contacts_io.json --mode gemini --chunk-size 30
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
DATA_DIR = ENGINE_DIR.parent / "data"
sys.path.insert(0, str(ENGINE_DIR))

from llm_normalizer import BatchNormalizationEngine
from phone_normalizer import HAS_LIBPHONENUMBER


def main() -> None:
    parser = argparse.ArgumentParser(description="Sheetly Mobile Batch Contact Normalizer")
    parser.add_argument("--input", type=Path, required=True, help="Input JSON file (BatchNormalizeRequest or sample_contacts_io.json)")
    parser.add_argument("--output", type=Path, help="Optional output JSON file path")
    parser.add_argument("--mode", choices=("deterministic", "gemini"), default="deterministic")
    parser.add_argument("--model", default="gemini-2.5-flash", help="Gemini model name (for --mode gemini)")
    parser.add_argument("--chunk-size", type=int, default=30, help="Contacts per LLM chunk")
    parser.add_argument("--workers", type=int, default=4, help="Parallel chunk workers")
    parser.add_argument("--enrich-domains", action="store_true", help="Enable live On-Demand Domain Enrichment fetching")
    args = parser.parse_args()

    raw_doc = json.loads(args.input.read_text(encoding="utf-8"))
    request = raw_doc["request"] if "request" in raw_doc else raw_doc
    if args.enrich_domains:
        request.setdefault("options", {})["enable_domain_enrichment"] = True

    engine = BatchNormalizationEngine(DATA_DIR)
    response = engine.normalize_batch(
        request,
        mode=args.mode,
        model=args.model,
        chunk_size=args.chunk_size,
        max_workers=args.workers,
    )

    if args.output:
        args.output.write_text(json.dumps(response, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Saved normalized output -> {args.output}")
    else:
        print(json.dumps(response, ensure_ascii=False, indent=2))

    s = response["summary"]
    print(
        f"\n[Summary] mode={args.mode} | libphonenumber={HAS_LIBPHONENUMBER} | "
        f"total={s['total']} | high={s['high_confidence']} | med={s['medium_confidence']} | "
        f"low={s['low_confidence']} | needs_review={s['needs_review_count']}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
