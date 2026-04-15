# wipro-gcp-sre-observability-poc

**Role:** Site Reliability Engineer — Wipro (via KBC Technologies), Bristol
**Candidate:** Venu Gopal Jetti
**Stack:** Python · GCP · Dynatrace-style observability · SLO burn-rate alerting · CI/CD deployment gate

---

## What This Demonstrates

This POC showcases hands-on SRE capabilities directly aligned to Wipro's GCP platform requirements:

| Wipro JD Requirement | POC Module |
|---|---|
| GCP cloud infrastructure monitoring | `DynatraceStyleHealthController` |
| Mandatory Dynatrace hands-on | Anomaly detection engine with Dynatrace thresholds |
| CI/CD pipeline optimization | `GCPDeploymentGate` with 7-check gate |
| SLO/SLI + burn-rate alerting | `SLOBurnRateEngine` (Google SRE Book Ch. 5) |
| Incident management | `IncidentManagementEngine` (MTTD/MTTR, PIR) |
| Cost optimization | Cost delta gate in deployment controller |

---

## Modules

### 1. `DynatraceStyleHealthController`
Evaluates GCP service metrics (error rate, p99 latency, CPU, memory) against Dynatrace-aligned thresholds. Produces `HEALTHY / WARNING / CRITICAL` health reports with anomaly signals and recommended on-call actions.

### 2. `SLOBurnRateEngine`
Multi-window burn-rate engine aligned to Google SRE Book Chapter 5:
- **Fast burn** (1h window, 14.4x threshold) → PAGE alert
- **Slow burn** (6h window, 3.0x threshold) → TICKET alert
- TTBE (time-to-budget-exhaustion) forecast
- Release gate: `PROCEED / WARN_PROCEED / BLOCK`

### 3. `GCPDeploymentGate`
7-check CI/CD deployment gate for GCP workloads:
1. Test pass rate ≥ 95%
2. Coverage ≥ 80%
3. Zero critical CVEs
4. High CVEs ≤ 2
5. Dynatrace health not CRITICAL
6. SLO budget not EXHAUSTED/CRITICAL
7. Cost delta within budget

### 4. `IncidentManagementEngine`
Classifies incidents SEV1–SEV4, computes MTTD/MTTR, assesses SLO budget impact, schedules PIR actions, and returns structured incident reports.

---

## Running Tests

```bash
pip install pytest
pytest test_sre_platform.py -v
```

**25 tests · 100% pass rate**

---

## Tech Stack
- Python 3.10+
- pytest
- Pure Python (no external cloud dependencies — fully testable locally)
