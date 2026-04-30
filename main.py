"""
SentnelOps Anomaly Detection — Pipeline Orchestrator
======================================================
Runs the 4-stage hybrid pipeline for every resource in data/inputs.json
and writes results to outputs/results.json.

Stage Flow:
  [inputs.json]
      │
      ▼
  [Stage 1: validator.py]   ← Clean & validate raw metrics
      │
      ▼
  [Stage 2: analyzer.py]    ← Python math: confidence, anomaly type, security
      │
      ▼
  [Stage 3: llm_explainer.py] ← Gemini API: human-readable reasons & actions
      │
      ▼
  [Stage 4: assemble]       ← Merge outputs into final JSON structure
      │
      ▼
  [outputs/results.json]
"""

import json
import os
import sys
import time
from pathlib import Path

# Add project root to path so imports work regardless of working directory
sys.path.insert(0, str(Path(__file__).parent))

from core import validator
from core import analyzer
from core import llm_explainer


# ─── Paths ────────────────────────────────────────────────────────────────────
INPUT_FILE  = Path(__file__).parent / "data"    / "inputs.json"
OUTPUT_FILE = Path(__file__).parent / "outputs" / "results.json"


def process_resource(resource: dict) -> dict:
    """
    Runs the full 4-stage pipeline for a single resource.

    Args:
        resource: Raw dict from inputs.json

    Returns:
        Final result dict matching the required output schema
    """
    resource_id = resource.get("resource_id", "UNKNOWN")
    print(f"  Processing {resource_id}...")

    # ── Stage 1: Validate & Clean ─────────────────────────────────────────────
    cleaned, warnings = validator.validate_and_clean(resource)

    if warnings:
        print(f"    ⚠️  Data quality issues detected ({len(warnings)} warning(s)):")
        for w in warnings:
            print(f"       • {w}")

    # ── Stage 2: Python Math Analysis ────────────────────────────────────────
    analysis = analyzer.analyze(cleaned)

    print(f"    📊 Anomaly type : {analysis['anomaly_type']}")
    print(f"    📊 Confidence   : {analysis['confidence']}")
    print(f"    📊 Is anomalous : {analysis['is_anomalous']}")

    # ── Stage 3: LLM Explanation ──────────────────────────────────────────────
    # Note: If GEMINI_API_KEY is not set, llm_explainer falls back to
    # rule-based explanations automatically — pipeline never crashes.
    explanation = llm_explainer.generate_explanation(cleaned, analysis)

    # ── Stage 4: Assemble Final Output ────────────────────────────────────────
    result = {
        "resource_id":       resource_id,
        "is_anomalous":      analysis["is_anomalous"],
        "anomaly_type":      analysis["anomaly_type"],
        "reason":            explanation["reason"],
        "suggested_action":  explanation["suggested_action"],
        "confidence":        analysis["confidence"],
        "security_note":     analysis["security_note"],
        # Only include data quality note if there were actual issues
        "data_quality_note": ", ".join(warnings) if warnings else "",
    }

    return result


def main():
    """
    Entry point. Loads all test cases, processes each, saves results.
    """
    print("=" * 60)
    print("  SentnelOps Cloud Anomaly Detection Pipeline")
    print("=" * 60)

    # ── Load inputs ───────────────────────────────────────────────────────────
    if not INPUT_FILE.exists():
        print(f"❌ Input file not found: {INPUT_FILE}")
        sys.exit(1)

    with open(INPUT_FILE, encoding="utf-8") as f:
        resources = json.load(f)

    print(f"\n📂 Loaded {len(resources)} resource(s) from {INPUT_FILE.name}\n")

    # ── Create outputs directory if it doesn't exist ──────────────────────────
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    # ── Process each resource ─────────────────────────────────────────────────
    results = []
    start_time = time.time()

    for i, resource in enumerate(resources, start=1):
        print(f"[{i}/{len(resources)}]", end=" ")
        try:
            result = process_resource(resource)
            results.append(result)
            print(f"    ✅ Done\n")
        except Exception as exc:
            # Catch unexpected errors per-resource so one bad record
            # doesn't stop the entire batch.
            resource_id = resource.get("resource_id", "UNKNOWN")
            print(f"    ❌ Failed to process {resource_id}: {exc}\n")
            results.append({
                "resource_id":       resource_id,
                "is_anomalous":      None,
                "anomaly_type":      "error",
                "reason":            f"Pipeline error: {exc}",
                "suggested_action":  "Investigate pipeline logs",
                "confidence":        0.0,
                "security_note":     "",
                "data_quality_note": "Processing failed — see logs",
            })

    # ── Save results ──────────────────────────────────────────────────────────
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    elapsed = time.time() - start_time

    print("=" * 60)
    print(f"✅ Analysis complete in {elapsed:.1f}s")
    print(f"📄 Results saved to: {OUTPUT_FILE}")
    print("=" * 60)

    # ── Quick summary to console ──────────────────────────────────────────────
    print("\nSUMMARY:")
    print(f"  {'Resource':<10} {'Anomaly Type':<20} {'Confidence':<12} {'Anomalous'}")
    print(f"  {'-'*10} {'-'*20} {'-'*12} {'-'*10}")
    for r in results:
        anomalous_str = "YES ⚠️" if r.get("is_anomalous") else "no"
        print(
            f"  {r['resource_id']:<10} "
            f"{r['anomaly_type']:<20} "
            f"{str(r['confidence']):<12} "
            f"{anomalous_str}"
        )


if __name__ == "__main__":
    main()
