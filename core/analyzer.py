"""
Stage 2: Python Math Analyzer
==============================
Pure Python analysis — NO LLM calls here.

Design Rationale:
  LLMs are excellent at nuanced reasoning but unreliable for arithmetic.
  All quantitative decisions (thresholds, scores, confidence) live in this
  module so results are deterministic and auditable.

Anomaly Type Priority Order (applied top-to-bottom, first match wins):
  1. security_risk  — checked separately and injected as a note, not a type
  2. cpu_bottleneck — most operationally urgent
  3. memory_issue   — second most urgent
  4. burst_pattern  — intermittent overload
  5. over_provisioned — waste / cost issue
  6. none           — healthy baseline
"""

# ─── Thresholds ──────────────────────────────────────────────────────────────
# Tuning note: These values are chosen to balance sensitivity and specificity.
# In production you'd derive these from historical percentile data.

CPU_BOTTLENECK_P95   = 85    # If p95 CPU exceeds this → under-provisioned
CPU_OVER_PROVISIONED = 10    # If avg CPU is below this → likely over-sized
MEM_OVER_PROVISIONED = 30    # If avg memory is below this → likely over-sized
MEM_ISSUE_THRESHOLD  = 80    # If avg memory exceeds this → leak / pressure
BURST_GAP_THRESHOLD  = 40    # If (p95 − avg) > this → bursty workload

# The "normal" operating band. Usage within [LOW, HIGH] is considered healthy.
NORMAL_BAND_LOW  = 30.0
NORMAL_BAND_HIGH = 70.0


# ─── Public API ───────────────────────────────────────────────────────────────

def analyze(resource: dict) -> dict:
    """
    Entry point for Stage 2. Runs all checks and returns a unified analysis dict.

    Args:
        resource: Cleaned dict from validator.validate_and_clean()

    Returns:
        dict with keys: anomaly_type, is_anomalous, confidence, security_note,
                        waste_score
    """
    cpu_avg     = resource["cpu_avg"]
    cpu_p95     = resource["cpu_p95"]
    memory_avg  = resource["memory_avg"]
    internet    = resource["internet_facing"]
    identity    = resource["identity_attached"]
    data_quality = resource.get("data_quality", 1.0)

    anomaly_type = detect_anomaly_type(resource)
    is_anomalous = anomaly_type != "none"
    confidence   = calculate_confidence(cpu_avg, memory_avg, cpu_p95, data_quality)
    security_note = check_security_risk(internet, identity)
    waste_score   = calculate_waste_score(cpu_avg, memory_avg)

    return {
        "anomaly_type":  anomaly_type,
        "is_anomalous":  is_anomalous,
        "confidence":    confidence,
        "security_note": security_note,
        "waste_score":   waste_score,
    }


def detect_anomaly_type(resource: dict) -> str:
    """
    Rule-based anomaly classification.

    Priority order matters: cpu_bottleneck is more urgent than over_provisioned,
    so we check performance issues before cost issues.

    Args:
        resource: Cleaned resource dict

    Returns:
        One of: "cpu_bottleneck", "memory_issue", "burst_pattern",
                "over_provisioned", "none"
    """
    cpu_avg    = resource["cpu_avg"]
    cpu_p95    = resource["cpu_p95"]
    memory_avg = resource["memory_avg"]

    # Rule 1: CPU is consistently maxed out → can't serve traffic peaks
    if cpu_p95 > CPU_BOTTLENECK_P95:
        return "cpu_bottleneck"

    # Rule 2: Memory is critically high → possible leak or undersized
    if memory_avg > MEM_ISSUE_THRESHOLD:
        return "memory_issue"

    # Rule 3: Large gap between average and peak → bursty, unpredictable load
    # This catches resources that look idle 95% of the time but spike hard.
    if (cpu_p95 - cpu_avg) > BURST_GAP_THRESHOLD:
        return "burst_pattern"

    # Rule 4: Both CPU and memory are very low → paying for unused capacity
    if cpu_avg < CPU_OVER_PROVISIONED and memory_avg < MEM_OVER_PROVISIONED:
        return "over_provisioned"

    return "none"


def calculate_confidence(
    cpu_avg: float,
    memory_avg: float,
    cpu_p95: float,
    data_quality: float = 1.0,
) -> float:
    """
    Estimates how confident we are that a detected anomaly is real.

    Algorithm:
      Confidence = deviation from the normal operating band, normalized to [0, 1].

      Normal band: [30%, 70%]. A resource sitting at 50% CPU and 50% memory
      has zero deviation → confidence 0.0 (not anomalous at all).

      A resource at 2% CPU is 28 points below the lower bound (30%).
      A resource at 98% CPU is 28 points above the upper bound (70%).
      Both represent equally extreme deviations → high confidence.

      We average the CPU and memory deviations, then boost if p95 is also extreme.
      Finally, we scale by data_quality to discount noisy measurements.

    Args:
        cpu_avg:      Cleaned average CPU %
        memory_avg:   Cleaned average memory %
        cpu_p95:      Cleaned 95th-percentile CPU %
        data_quality: 1.0 for clean data, 0.7 for data with issues

    Returns:
        Confidence score in [0.0, 1.0]
    """
    def deviation(value: float) -> float:
        """Distance outside the normal band, scaled to [0, 1]."""
        if value < NORMAL_BAND_LOW:
            # How far below the lower bound, max possible distance = 30 (0% → 30%)
            return (NORMAL_BAND_LOW - value) / NORMAL_BAND_LOW
        elif value > NORMAL_BAND_HIGH:
            # How far above the upper bound, max possible distance = 30 (70% → 100%)
            return (value - NORMAL_BAND_HIGH) / (100.0 - NORMAL_BAND_HIGH)
        else:
            # Inside normal band — no deviation
            return 0.0

    cpu_dev = deviation(cpu_avg)
    mem_dev = deviation(memory_avg)

    # Average the two primary signals
    base_confidence = (cpu_dev + mem_dev) / 2.0

    # p95 boost: if peak CPU is also extreme, strengthen confidence
    # Max boost is +0.10 to avoid over-weighting a single metric.
    p95_boost = deviation(cpu_p95) * 0.10
    raw_confidence = min(1.0, base_confidence + p95_boost)

    # Scale down if the input data had quality issues
    final_confidence = round(raw_confidence * data_quality, 4)

    return final_confidence


def calculate_waste_score(cpu_avg: float, memory_avg: float) -> float:
    """
    Measures how much resource capacity is being wasted.

    Formula:
      waste = average idle fraction of CPU and memory
      idle_cpu = (100 - cpu_avg) / 100
      idle_mem = (100 - memory_avg) / 100
      waste_score = (idle_cpu + idle_mem) / 2

    A fully idle server scores 1.0; a fully utilized server scores 0.0.
    Used to prioritize over-provisioned resources by cost impact.

    Args:
        cpu_avg:    Cleaned average CPU %
        memory_avg: Cleaned average memory %

    Returns:
        Waste score in [0.0, 1.0]
    """
    idle_cpu = (100.0 - cpu_avg) / 100.0
    idle_mem = (100.0 - memory_avg) / 100.0
    return round((idle_cpu + idle_mem) / 2.0, 4)


def check_security_risk(internet_facing: bool, identity_attached: bool) -> str:
    """
    Evaluates the combination of network exposure and credential attachment.

    Risk Logic:
      Both flags true → HIGH RISK. An internet-facing server with IAM/cloud
      credentials is the classic "attacker gets in → pivots to all AWS resources"
      scenario. This is a textbook privilege escalation vector.

      Only one flag true → MEDIUM risk (still worth noting).
      Neither flag → LOW risk.

    Args:
        internet_facing:   Is the resource publicly reachable?
        identity_attached: Does it carry cloud credentials (e.g. IAM role)?

    Returns:
        Human-readable risk string for the security_note field
    """
    if internet_facing and identity_attached:
        return (
            "HIGH RISK: Internet-facing resource with IAM credentials attached — "
            "credential theft via public exploit is a critical attack vector"
        )
    elif internet_facing:
        return "MEDIUM RISK: Internet-facing resource with no attached credentials"
    elif identity_attached:
        return "LOW RISK: Internal resource with IAM credentials — monitor for lateral movement"
    else:
        return ""  # No notable security concern
