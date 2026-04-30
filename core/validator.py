"""
Stage 1: Data Validator
=======================
Handles missing/invalid metrics before any analysis occurs.

Design Decision:
  We validate FIRST because downstream math (confidence scores, anomaly detection)
  can produce nonsensical results if fed garbage values (e.g., cpu_avg = -10).
  Instead of crashing, we substitute safe defaults and log every substitution
  so the final output is transparent about data quality.
"""

# Safe default for any missing or invalid percentage metric.
# 50% was chosen because it represents "normal" — it won't trigger
# any anomaly threshold in either direction.
DEFAULT_METRIC_PCT = 50.0

# Fields we expect and their valid ranges [min, max]
METRIC_RANGES = {
    "cpu_avg":    (0.0, 100.0),
    "cpu_p95":    (0.0, 100.0),
    "memory_avg": (0.0, 100.0),
    "network_pct": (0.0, 100.0),
}

REQUIRED_BOOL_FIELDS = ["internet_facing", "identity_attached"]


def validate_and_clean(resource: dict) -> tuple[dict, list[str]]:
    """
    Validates and cleans a single resource record.

    Strategy:
      - Replace None / missing numeric metrics with DEFAULT_METRIC_PCT (50%)
      - Clamp out-of-range values to [0, 100] rather than discarding them
        entirely — the metric may still carry signal even if the sensor
        reported a slightly impossible value (e.g. 102% due to rounding).
      - Default missing boolean flags to False (safest assumption)
      - Track every substitution in `warnings` for the data_quality_note field

    Args:
        resource: Raw dict from inputs.json

    Returns:
        (cleaned_resource, warnings)
        - cleaned_resource: dict with all values validated and safe to use
        - warnings: list of human-readable issue strings (empty if perfect data)
    """
    cleaned = dict(resource)  # work on a copy, never mutate input
    warnings = []

    # ── Numeric percentage fields ─────────────────────────────────────────────
    for field, (lo, hi) in METRIC_RANGES.items():
        raw = resource.get(field)

        if raw is None:
            # Field is entirely absent or explicitly null in JSON
            cleaned[field] = DEFAULT_METRIC_PCT
            warnings.append(
                f"'{field}' was missing — defaulted to {DEFAULT_METRIC_PCT}%"
            )
        elif not isinstance(raw, (int, float)):
            # Unexpected type (e.g. a string slipped in)
            cleaned[field] = DEFAULT_METRIC_PCT
            warnings.append(
                f"'{field}' had non-numeric value '{raw}' — defaulted to {DEFAULT_METRIC_PCT}%"
            )
        elif raw < lo:
            # Negative percentages are physically impossible
            cleaned[field] = DEFAULT_METRIC_PCT
            warnings.append(
                f"'{field}' was {raw} (below minimum {lo}) — defaulted to {DEFAULT_METRIC_PCT}%"
            )
        elif raw > hi:
            # Values above 100% are clamped, not discarded — the system
            # was clearly under high load; we just correct the measurement error.
            cleaned[field] = hi
            warnings.append(
                f"'{field}' was {raw} (above maximum {hi}) — clamped to {hi}%"
            )
        # else: value is valid — nothing to do

    # ── Boolean fields ────────────────────────────────────────────────────────
    for field in REQUIRED_BOOL_FIELDS:
        raw = resource.get(field)
        if raw is None:
            # Missing boolean: default to False (least risky assumption)
            cleaned[field] = False
            warnings.append(
                f"'{field}' was missing — defaulted to False (assume not exposed)"
            )
        elif not isinstance(raw, bool):
            # Coerce truthy/falsy values if possible
            cleaned[field] = bool(raw)
            warnings.append(
                f"'{field}' was non-boolean '{raw}' — coerced to {bool(raw)}"
            )

    # ── resource_id sanity check ──────────────────────────────────────────────
    if not resource.get("resource_id"):
        cleaned["resource_id"] = "UNKNOWN"
        warnings.append("'resource_id' was missing — set to 'UNKNOWN'")

    # ── Compute data_quality score ────────────────────────────────────────────
    # 1.0 = perfect data, 0.7 = data had issues requiring intervention.
    # This score is used downstream to discount confidence when data was dirty.
    cleaned["data_quality"] = 0.7 if warnings else 1.0

    return cleaned, warnings
