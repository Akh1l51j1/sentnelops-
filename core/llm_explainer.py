"""
Stage 3: LLM Explainer (Groq API)
===================================
Generates human-readable reasons and actionable suggestions using Groq.

Why Groq?
  Groq runs open-source LLMs (Llama 3) on custom LPU hardware — it's
  significantly faster than standard GPU inference and has a generous
  free tier with no credit card required.

Design Philosophy:
  The LLM receives Python's pre-computed analysis as context. It is NOT
  asked to recalculate numbers — only to explain them in plain English
  and suggest one specific action.

Fallback:
  If the API call fails for any reason, rule-based explanations are
  returned so the pipeline never crashes.
"""

import json
import os
import re

from groq import Groq
from dotenv import load_dotenv

load_dotenv()

# ─── Groq client initialization ───────────────────────────────────────────────
_API_KEY = os.getenv("GROQ_API_KEY")
_client = Groq(api_key=_API_KEY) if _API_KEY else None

# llama-3.1-8b-instant: fast, free, and more than capable for short explanations
_MODEL_NAME = "llama-3.1-8b-instant"


# ─── Fallback explanations (rule-based) ───────────────────────────────────────
# Used when API is unavailable so the pipeline always produces valid output.

_FALLBACK_EXPLANATIONS = {
    "over_provisioned": {
        "reason": "CPU and memory both below 30% — resource significantly oversized for actual workload.",
        "suggested_action": "Downsize instance by one tier (e.g., t3.large → t3.medium) to cut costs ~40%.",
    },
    "cpu_bottleneck": {
        "reason": "CPU p95 exceeds 85% — server cannot handle traffic spikes without degradation.",
        "suggested_action": "Upgrade to a compute-optimized instance (e.g., c5.xlarge) or add horizontal scaling.",
    },
    "memory_issue": {
        "reason": "Memory usage above 80% — risk of OOM kills or swap thrashing under load.",
        "suggested_action": "Profile application for memory leaks; if clean, upgrade to memory-optimized instance.",
    },
    "burst_pattern": {
        "reason": "CPU avg vs p95 gap >40% — workload is bursty and unpredictable.",
        "suggested_action": "Enable auto-scaling policies or migrate to a serverless/Lambda architecture.",
    },
    "none": {
        "reason": "All metrics within normal operating range — resource is healthy.",
        "suggested_action": "No action required; continue routine monitoring.",
    },
}


def generate_explanation(resource: dict, analysis: dict) -> dict:
    """
    Calls Groq API to generate a concise, specific explanation.

    Args:
        resource: Cleaned resource dict (output of validator)
        analysis: Analysis dict (output of analyzer.analyze())

    Returns:
        dict with keys: "reason" (str), "suggested_action" (str)
    """
    if not _client:
        fallback = _get_fallback(analysis["anomaly_type"])
        fallback["_source"] = "rule-based fallback (no GROQ_API_KEY set)"
        return fallback

    prompt = _build_prompt(resource, analysis)

    try:
        response = _client.chat.completions.create(
            model=_MODEL_NAME,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a senior Site Reliability Engineer. "
                        "You always respond with valid JSON only — no markdown, no explanation outside the JSON."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,       # Low randomness → consistent, factual answers
            max_tokens=200,
        )

        raw_text = response.choices[0].message.content.strip()
        return _parse_llm_response(raw_text, analysis["anomaly_type"])

    except Exception as exc:
        print(f"  ⚠️  LLM call failed for {resource.get('resource_id')}: {exc}")
        print("      Falling back to rule-based explanation.")
        return _get_fallback(analysis["anomaly_type"])


# ─── Private helpers ──────────────────────────────────────────────────────────

def _build_prompt(resource: dict, analysis: dict) -> str:
    """Constructs the strict prompt sent to the LLM."""
    security_level = (
        "HIGH"   if "HIGH RISK"   in analysis["security_note"] else
        "MEDIUM" if "MEDIUM RISK" in analysis["security_note"] else
        "LOW"
    )

    # Anomaly type plain-English definitions to prevent the LLM misreading them
    anomaly_descriptions = {
        "over_provisioned": "resource is massively oversized — very low CPU AND very low memory means money is being wasted",
        "cpu_bottleneck":   "CPU is maxed out — server will drop requests during traffic spikes",
        "memory_issue":     "memory is critically high — risk of out-of-memory crashes or swap thrashing",
        "burst_pattern":    "CPU is normally idle but spikes hard — workload is unpredictable and bursty",
        "none":             "all metrics are within the normal 30-70% band — resource is completely healthy",
    }
    anomaly_desc = anomaly_descriptions.get(analysis["anomaly_type"], analysis["anomaly_type"])

    return f"""You are a senior Site Reliability Engineer writing a brief report on a cloud server.

RESOURCE METRICS:
- CPU average: {resource['cpu_avg']}%
- CPU 95th percentile: {resource['cpu_p95']}%
- Memory average: {resource['memory_avg']}%
- Network utilization: {resource['network_pct']}%
- Internet-facing: {resource['internet_facing']}
- IAM credentials attached: {resource['identity_attached']}

PYTHON ANALYSIS (trust these — do not contradict them):
- Anomaly type: {analysis['anomaly_type']} ({anomaly_desc})
- Confidence: {analysis['confidence']} (0=not anomalous, 1=definitely anomalous)
- Security risk: {security_level}
- Waste score: {analysis.get('waste_score', 'N/A')} (0=no waste, 1=completely idle)

FEW-SHOT EXAMPLES of good output:
{{
  "reason": "CPU averages 2% with p95 of 5%, indicating near-zero utilization on an oversized instance.",
  "suggested_action": "Downgrade to t3.micro to eliminate ~80% compute cost immediately."
}}
{{
  "reason": "CPU p95 hits 98% while average is 85%, server is saturated and will timeout under load.",
  "suggested_action": "Add a c5.xlarge behind a load balancer or enable EC2 Auto Scaling."
}}
{{
  "reason": "CPU avg 50% and memory 55% — both within the healthy 30-70% operating band.",
  "suggested_action": "No action needed."
}}

RULES:
- Max 50 words per field
- Reference the EXACT metric numbers above
- If anomaly_type is "none", suggested_action MUST be exactly "No action needed." — do NOT add alarms, monitoring, or any other advice
- If anomaly_type is NOT "none", give one concrete fix a sysadmin can act on RIGHT NOW — name the exact instance type, CLI command, or AWS service
- Do NOT use "optimize", "improve", "enhance", "consider", "monitor", or "set up alarms"
- Do NOT contradict the Python analysis (e.g. don't say CPU is high if cpu_avg is low)

Return ONLY this JSON (no markdown, no extra text):
{{"reason": "...", "suggested_action": "..."}}"""


def _parse_llm_response(raw_text: str, anomaly_type: str) -> dict:
    """
    Parses LLM response with three fallback layers:
    1. Direct JSON parse
    2. Regex extraction (if model added surrounding text)
    3. Rule-based fallback
    """
    # Attempt 1: Direct parse
    try:
        parsed = json.loads(raw_text)
        if "reason" in parsed and "suggested_action" in parsed:
            return {"reason": str(parsed["reason"]), "suggested_action": str(parsed["suggested_action"])}
    except json.JSONDecodeError:
        pass

    # Attempt 2: Extract JSON substring
    json_match = re.search(r'\{[^{}]+\}', raw_text, re.DOTALL)
    if json_match:
        try:
            parsed = json.loads(json_match.group())
            if "reason" in parsed and "suggested_action" in parsed:
                return {"reason": str(parsed["reason"]), "suggested_action": str(parsed["suggested_action"])}
        except json.JSONDecodeError:
            pass

    # Attempt 3: Rule-based fallback
    print("  ⚠️  Could not parse LLM response — using rule-based fallback.")
    return _get_fallback(anomaly_type)


def _get_fallback(anomaly_type: str) -> dict:
    return dict(_FALLBACK_EXPLANATIONS.get(anomaly_type, _FALLBACK_EXPLANATIONS["none"]))
