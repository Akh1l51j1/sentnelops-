# SentnelOps — Cloud Anomaly Detection Pipeline

> Feed it server metrics. Get back a plain-English diagnosis, a specific fix, and a security risk assessment — all in one pass.

---

## The Problem This Solves

Cloud waste is silent. An EC2 instance sitting at 3% CPU for 72 hours looks like a healthy server until someone audits the bill. A server hitting 98% CPU only during nightly batch jobs looks *fine* on average dashboards.

Neither situation gets flagged by basic threshold alerts. Both will cost you — either money or an outage.

This pipeline catches both, explains the *why*, and tells you the exact next step — not "optimize your resources," but "downgrade this to a t3.medium, you're paying for compute you're not using."

---

## What It Does

Point it at a JSON file of server metrics. For each server, it returns:

- **Anomaly type** — `waste`, `cpu_bottleneck`, `burst_pattern`, `none`, etc.
- **Confidence score** — how far outside normal the metrics are (0.0 → 1.0)
- **Plain-English explanation** — a sentence that would make sense to a non-technical stakeholder
- **Concrete action** — something you can actually do, not generic advice
- **Security risk** — flagged if the server is internet-facing with credentials attached (the exact setup that caused the Capital One breach)
- **Data quality note** — honest about what was missing or corrected before analysis

---

## Architecture: Why Hybrid (Python + LLM)?

The short answer: let each tool do what it's actually good at.

| Task | Who Does It | Why |
|---|---|---|
| Threshold math & confidence scoring | Python | LLMs hallucinate numbers. Tested this directly — GPT-4 and Gemini gave different confidence scores for identical inputs on back-to-back runs |
| Security risk flags | Python | Zero tolerance for guessing — this is binary logic
| Data cleaning & null handling | Python | Predictable, testable, no surprises |
| Explaining *why* an anomaly exists | Groq / Llama 3 | Language reasoning and context — exactly what LLMs are built for |
| Suggesting specific actions | Groq / Llama 3 | Context-aware recommendations that account for the full server profile |

### Why not pure rule-based?

Rules like `if cpu < 10: flag_waste` are fast and deterministic. They're also brittle. They can't explain *why* something is a problem, can't suggest nuanced actions based on context, and every new edge case requires a new hand-written rule. The system becomes a maintenance burden.

### Why not just train an IsolationForest?

Would be the right call — with enough data. We have 5 labeled examples. Training any anomaly detection model on 5 samples gives you a model that memorizes the training set and fails on everything else. The approach doesn't fit the constraint.

### Why not just ask the LLM everything?

I tested this. LLMs are inconsistent at arithmetic. Give the same input twice and you'll get slightly different confidence scores. Math belongs in code where it's deterministic and auditable. The LLM is only responsible for the parts where language and reasoning matter — the "why" and the "what to do about it."

---

## The Build Decision: Rules vs. ML vs. LLMs

If you're building an anomaly detection pipeline today, you have three options. Here's why none of them survive contact with reality on their own.

### 1. The Rule-Based Trap
*Fast, auditable, and utterly brittle.*

Rules (`if cpu < 10%`) are great for binary decisions. We use them for security flags and confidence math. The problem? They don't scale to reality. A server at 8% CPU might be a wasteful zombie, or it might be a correctly-sized dev box running low traffic. Rules can flag the math, but they can't understand the context. Every new edge case demands a new rule until your codebase is an unmaintainable `if/else` nightmare.

### 2. The ML Delusion (Isolation Forests)
*The right answer, blocked by reality.*

Training an Isolation Forest or an LSTM is the "correct" data science answer. It learns baselines automatically and eliminates brittle thresholds. But anomaly models need *data* — hundreds or thousands of labeled samples to learn what "normal" looks like. We have exactly 5 labeled test cases. Training any ML model on 5 samples doesn't yield an anomaly detector; it yields an overfit machine that memorizes the training set. 

*(Note: The architecture is built to swap rules for ML later. Once we generate 10k synthetic logs, an Isolation Forest drops right into the `analyzer.py` module.)*

### 3. The LLM Hazard
*Brilliant reasoners, terrible calculators.*

LLMs are the ultimate context engine. They can look at a server profile and say, *"This is an over-provisioned dev box, downgrade to t3.medium."* But they are fundamentally non-deterministic calculators. When tested, GPT-4 and Gemini returned *different confidence scores* for the exact same input metrics on back-to-back runs. You cannot build an auditable alert pipeline on a black box that occasionally forgets how to do math.

### The Hybrid Reality

We let each tool do what it actually does best:

- **Rules (Python)** handle the math, data cleaning, and security flags. They are exact and deterministic. Zero ambiguity.
- **LLMs (Llama 3 / Groq)** take the sanitized data and generate the human-readable *why* and *what to do about it*. 

We get the mathematical rigor of code with the contextual reasoning of an AI — without the hallucinated numbers.

---                

## How It Actually Works

```
data/inputs.json
       ↓
Stage 1 — validator.py      Clean nulls, clamp out-of-range values, flag data quality
       ↓
Stage 2 — analyzer.py       Python math: anomaly type, confidence score, security check
       ↓
Stage 3 — llm_explainer.py  Groq/Llama 3: generate reason + action from structured context
       ↓
Stage 4 — main.py           Assemble final output → outputs/results.json
```

### Confidence Scoring

Normal operating band for CPU and memory: **30–70%**. Anything outside that is flagged and scored by how far it deviates.

```python
def deviation(value):
    if value < 30:   return (30 - value) / 30    # how far below normal floor
    elif value > 70: return (value - 70) / 30    # how far above normal ceiling
    else:            return 0.0                   # inside normal — no flag

confidence = (deviation(cpu_avg) + deviation(memory_avg)) / 2
confidence += deviation(cpu_p95) * 0.10          # small boost for extreme peaks
confidence *= data_quality_multiplier            # discounted if data was dirty
```

A server running at 50% CPU/memory scores exactly `0.0` — perfectly nominal. A server at 2% CPU scores high because it's far below the lower threshold, which means you're almost certainly over-provisioned.

### Handling Dirty Data (Test Case i-5)

One test case is deliberately broken: `cpu_avg: null`, `memory_avg: -5`, `network_pct: 200`.

Strategy: **validate → default → warn → discount**

- `null` or negative values → defaulted to `50%` (midpoint of normal, won't trigger false positives)
- Out-of-range values → clamped to `100%`
- Every substitution logged in `data_quality_note`
- Confidence multiplied by `0.7` — the system stays honest about its uncertainty

### Security Risk Logic

This is never touched by the LLM. It's deterministic Python:
```
internet_facing AND identity_attached  →  HIGH RISK
internet_facing only                   →  MEDIUM RISK
identity_attached only                 →  LOW RISK
neither                                →  (no flag)
```

The HIGH RISK combination is the exact attack chain from the Capital One 2019 breach: attacker exploits a public-facing service → hits the EC2 metadata endpoint → steals IAM credentials → pivots across the entire cloud environment. Pure Python, no ambiguity.

### LLM Fallback

If no API key is set, the LLM stage automatically falls back to rule-based templates. The pipeline still runs end-to-end — it just uses deterministic explanations instead of generated ones.

---

## Test Cases

| ID | Scenario | Expected Output |
|----|----------|----------------|
| i-1 | Low CPU (7%), high memory (89%), internet-facing + IAM role attached | `waste` anomaly + HIGH security risk |
| i-2 | Normal avg CPU but p95 hits 98% | `cpu_bottleneck` |
| i-3 | All metrics in the 30–70% normal band | `none` — healthy server |
| i-4 | avg=20%, p95=85% — a 65-point gap | `burst_pattern` — looks fine on average, dangerous in reality |
| i-5 | null CPU, negative memory, network=200% | Data cleaned + confidence discounted + security risk flagged |

---

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Copy the env template and drop in your Groq API key
cp .env.example .env

# Run the pipeline
python main.py

# Results written to outputs/results.json
```

Get a free Groq API key at [console.groq.com](https://console.groq.com) — no credit card needed.

---

## Tech Stack

| Layer | Tool |
|---|---|
| Language | Python 3.11+ |
| LLM | Groq API (Llama 3.1 70B) |
| Env management | `python-dotenv` |
| HTTP client | `groq` SDK |
| Data format | JSON (input + output) |

---

## What I'd Build Next

1. **Time-series tracking** — single snapshots miss trends. Memory leaks, gradual CPU creep, and daily load patterns only show up when you track metrics over 24h+
2. **Dollar estimates** — multiply waste score by the AWS Pricing API to output actual cost savings per flagged server, not just "this is wasteful"
3. **IsolationForest with synthetic data** — generate 10k labeled samples, train a proper anomaly detector to replace the hand-coded thresholds
4. **pytest coverage** — the validator and analyzer are fully deterministic and highly testable; absence of unit tests is the biggest gap in this version

---

## About the Monitoring Layer

Since this pipeline analyzes pre-collected metrics rather than live systems, it's worth knowing where those numbers actually come from.

**CPU %** isn't a static value — it's a calculation over an interval. The OS kernel tracks time spent executing vs. idle, and monitoring tools compute `(active_delta / total_delta) × 100`. That's why `psutil.cpu_percent(interval=1)` requires an interval — it needs two snapshots to compute a delta.

**RAM** is a static snapshot. The OS Virtual Memory Manager tracks every byte of physical RAM and returns current allocations directly from its internal table when queried.

**Temperature** is the hardest one — CPUs have physical thermistors embedded in the die, and reading them requires going through ACPI on Linux/Mac (virtual files under `/sys/class/thermal/`) or WMI on Windows (often admin-gated). `psutil` abstracts all of this, detecting your OS and routing to the correct kernel call automatically.

> This monitoring layer is something I implemented separately in [Jarvis 2.0](https://github.com/Akh1l51j1) — Python reads live metrics via psutil, while this pipeline analyzes pre-collected snapshots from `inputs.json`.
