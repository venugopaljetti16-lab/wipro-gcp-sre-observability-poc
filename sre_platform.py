"""
wipro-gcp-sre-observability-poc
================================
GCP SRE Observability Platform with Dynatrace-style anomaly detection,
multi-window SLO burn-rate alerting, and CI/CD deployment gate.

Demonstrates hands-on SRE skills relevant to Wipro's GCP platform:
  - Dynatrace-style service health controller with anomaly detection
  - SLO/SLI burn-rate engine (Google SRE Book Chapter 5 model)
  - CI/CD deployment gate enforcing reliability and cost gates before release
  - Incident management: severity classification, MTTD/MTTR, PIR scheduling
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ---------------------------------------------------------------------------
# Enums and shared types
# ---------------------------------------------------------------------------

class HealthState(str, Enum):
    HEALTHY = "HEALTHY"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    UNKNOWN = "UNKNOWN"


class BudgetState(str, Enum):
    HEALTHY = "HEALTHY"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    EXHAUSTED = "EXHAUSTED"


class DeployDecision(str, Enum):
    PROCEED = "PROCEED"
    WARN_PROCEED = "WARN_PROCEED"
    BLOCK = "BLOCK"


class IncidentSeverity(str, Enum):
    SEV1 = "SEV1"  # critical — full outage
    SEV2 = "SEV2"  # major — partial outage
    SEV3 = "SEV3"  # moderate — degraded
    SEV4 = "SEV4"  # minor — informational


class AlertType(str, Enum):
    FAST_BURN = "FAST_BURN"
    SLOW_BURN = "SLOW_BURN"
    PAGE = "PAGE"
    TICKET = "TICKET"
    RESOLVED = "RESOLVED"


# ---------------------------------------------------------------------------
# 1. Dynatrace-style GCP Service Health Controller
# ---------------------------------------------------------------------------

@dataclass
class GCPServiceMetrics:
    service_name: str
    error_rate: float         # 0.0–1.0
    p99_latency_ms: float
    cpu_utilization: float    # 0.0–1.0
    memory_utilization: float # 0.0–1.0
    request_rate: float       # requests/sec
    timestamp: float = field(default_factory=time.time)


@dataclass
class AnomalySignal:
    metric: str
    observed_value: float
    threshold: float
    severity: str             # "warn" | "critical"
    message: str


@dataclass
class ServiceHealthReport:
    service_name: str
    state: HealthState
    anomalies: list[AnomalySignal]
    recommended_action: str
    timestamp: float = field(default_factory=time.time)


class DynatraceStyleHealthController:
    """
    Evaluates GCP service metrics against dynamic baselines.
    Returns a ServiceHealthReport with Dynatrace-style anomaly signals.
    """

    # Thresholds aligned to typical Dynatrace default sensitivity
    THRESHOLDS = {
        "error_rate": {"warn": 0.01, "critical": 0.05},          # 1% warn, 5% critical
        "p99_latency_ms": {"warn": 500.0, "critical": 2000.0},
        "cpu_utilization": {"warn": 0.70, "critical": 0.90},
        "memory_utilization": {"warn": 0.75, "critical": 0.92},
    }

    def evaluate(self, metrics: GCPServiceMetrics) -> ServiceHealthReport:
        anomalies: list[AnomalySignal] = []

        for metric, thresholds in self.THRESHOLDS.items():
            value = getattr(metrics, metric)
            if value >= thresholds["critical"]:
                anomalies.append(AnomalySignal(
                    metric=metric,
                    observed_value=value,
                    threshold=thresholds["critical"],
                    severity="critical",
                    message=f"{metric} {value:.3f} exceeds critical threshold {thresholds['critical']}"
                ))
            elif value >= thresholds["warn"]:
                anomalies.append(AnomalySignal(
                    metric=metric,
                    observed_value=value,
                    threshold=thresholds["warn"],
                    severity="warn",
                    message=f"{metric} {value:.3f} exceeds warning threshold {thresholds['warn']}"
                ))

        critical_count = sum(1 for a in anomalies if a.severity == "critical")
        warn_count = sum(1 for a in anomalies if a.severity == "warn")

        if critical_count >= 1:
            state = HealthState.CRITICAL
            action = "PAGE on-call SRE immediately. Open SEV1/SEV2 incident in Dynatrace problem feed."
        elif warn_count >= 2:
            state = HealthState.WARNING
            action = "Create TICKET. Monitor burn rate. Investigate root cause within 30 minutes."
        elif warn_count == 1:
            state = HealthState.WARNING
            action = "Watch metric trend. Escalate if condition persists > 15 minutes."
        else:
            state = HealthState.HEALTHY
            action = "No action required."

        return ServiceHealthReport(
            service_name=metrics.service_name,
            state=state,
            anomalies=anomalies,
            recommended_action=action,
        )


# ---------------------------------------------------------------------------
# 2. SLO Burn-Rate Engine (Google SRE Book Chapter 5 model)
# ---------------------------------------------------------------------------

@dataclass
class SLODefinition:
    service_name: str
    objective_pct: float         # e.g. 99.9
    window_days: int = 28
    total_budget_minutes: Optional[float] = None

    def __post_init__(self):
        if self.total_budget_minutes is None:
            total_minutes = self.window_days * 24 * 60
            error_budget_fraction = 1.0 - (self.objective_pct / 100.0)
            self.total_budget_minutes = total_minutes * error_budget_fraction


@dataclass
class BurnRateWindow:
    label: str
    window_hours: float
    burn_rate_threshold: float
    alert_type: AlertType


@dataclass
class SLOBurnRateReport:
    service_name: str
    objective_pct: float
    current_error_rate: float
    budget_consumed_pct: float
    budget_state: BudgetState
    alerts_firing: list[BurnRateWindow]
    estimated_minutes_to_exhaustion: Optional[float]
    release_gate: DeployDecision
    summary: str


# Multi-window burn-rate thresholds (Google SRE Book Chapter 5)
BURN_WINDOWS = [
    BurnRateWindow("1h/6h PAGE",   1,  14.4, AlertType.PAGE),
    BurnRateWindow("6h/3d TICKET", 6,   3.0, AlertType.TICKET),
]


class SLOBurnRateEngine:
    """
    Computes SLO error budget burn rate across multiple windows.
    Fires PAGE or TICKET alerts per Google SRE Book burn-rate model.
    """

    def evaluate(
        self,
        slo: SLODefinition,
        current_error_rate: float,          # fraction, e.g. 0.005 = 0.5%
        budget_consumed_minutes: float,      # minutes of budget already consumed
    ) -> SLOBurnRateReport:

        error_rate_vs_budget = (
            current_error_rate / (1.0 - slo.objective_pct / 100.0)
        )
        budget_consumed_pct = (budget_consumed_minutes / slo.total_budget_minutes) * 100.0

        if budget_consumed_pct >= 100.0:
            budget_state = BudgetState.EXHAUSTED
        elif error_rate_vs_budget >= 14.4 or budget_consumed_pct >= 90.0:
            budget_state = BudgetState.CRITICAL
        elif error_rate_vs_budget >= 3.0 or budget_consumed_pct >= 50.0:
            budget_state = BudgetState.WARNING
        else:
            budget_state = BudgetState.HEALTHY

        alerts_firing: list[BurnRateWindow] = []
        for window in BURN_WINDOWS:
            if error_rate_vs_budget >= window.burn_rate_threshold:
                alerts_firing.append(window)

        if current_error_rate > 0:
            remaining_minutes = slo.total_budget_minutes - budget_consumed_minutes
            minutes_per_minute = current_error_rate * 60
            estimated_ttbe = remaining_minutes / minutes_per_minute if minutes_per_minute > 0 else None
        else:
            estimated_ttbe = None

        if budget_state == BudgetState.EXHAUSTED:
            gate = DeployDecision.BLOCK
        elif budget_state == BudgetState.CRITICAL:
            gate = DeployDecision.BLOCK
        elif budget_state == BudgetState.WARNING:
            gate = DeployDecision.WARN_PROCEED
        else:
            gate = DeployDecision.PROCEED

        page_alerts = [a for a in alerts_firing if a.alert_type == AlertType.PAGE]
        ticket_alerts = [a for a in alerts_firing if a.alert_type == AlertType.TICKET]

        summary_parts = [
            f"SLO {slo.objective_pct}% | error_rate={current_error_rate:.4f} "
            f"({error_rate_vs_budget:.1f}x budget rate) | "
            f"budget consumed {budget_consumed_pct:.1f}% | state={budget_state.value}"
        ]
        if page_alerts:
            summary_parts.append(f"PAGE alerts firing: {[a.label for a in page_alerts]}")
        if ticket_alerts:
            summary_parts.append(f"TICKET alerts firing: {[a.label for a in ticket_alerts]}")
        if estimated_ttbe:
            summary_parts.append(f"TTBE: {estimated_ttbe:.0f} min")

        return SLOBurnRateReport(
            service_name=slo.service_name,
            objective_pct=slo.objective_pct,
            current_error_rate=current_error_rate,
            budget_consumed_pct=budget_consumed_pct,
            budget_state=budget_state,
            alerts_firing=alerts_firing,
            estimated_minutes_to_exhaustion=estimated_ttbe,
            release_gate=gate,
            summary=" | ".join(summary_parts),
        )


# ---------------------------------------------------------------------------
# 3. CI/CD Deployment Gate (GCP workload deployment guard)
# ---------------------------------------------------------------------------

@dataclass
class DeploymentArtifact:
    service_name: str
    version: str
    test_pass_rate: float          # 0.0–1.0
    coverage_pct: float            # 0–100
    security_critical_cves: int
    security_high_cves: int
    dynatrace_health: HealthState
    slo_budget_state: BudgetState
    estimated_cost_delta_gbp: float   # positive = cost increase
    cost_budget_gbp: float            # allowed max cost increase


@dataclass
class GateResult:
    check_name: str
    passed: bool
    message: str


@dataclass
class DeploymentGateReport:
    service_name: str
    version: str
    decision: DeployDecision
    gate_results: list[GateResult]
    blocking_failures: list[str]
    warnings: list[str]
    summary: str


class GCPDeploymentGate:
    """
    Enforces reliability, security, observability, and cost gates
    before releasing a GCP workload to production.
    """

    def evaluate(self, artifact: DeploymentArtifact) -> DeploymentGateReport:
        results: list[GateResult] = []
        blocking: list[str] = []
        warnings: list[str] = []

        # Gate 1: test pass rate
        pass_rate_ok = artifact.test_pass_rate >= 0.95
        results.append(GateResult(
            "test_pass_rate",
            pass_rate_ok,
            f"pass_rate={artifact.test_pass_rate:.1%} (required ≥95%)"
        ))
        if not pass_rate_ok:
            blocking.append(f"Test pass rate {artifact.test_pass_rate:.1%} < 95%")

        # Gate 2: coverage
        coverage_ok = artifact.coverage_pct >= 80.0
        results.append(GateResult(
            "coverage",
            coverage_ok,
            f"coverage={artifact.coverage_pct:.0f}% (required ≥80%)"
        ))
        if not coverage_ok:
            warnings.append(f"Coverage {artifact.coverage_pct:.0f}% < 80%")

        # Gate 3: security — no critical CVEs
        no_critical_cves = artifact.security_critical_cves == 0
        results.append(GateResult(
            "security_critical_cves",
            no_critical_cves,
            f"critical CVEs={artifact.security_critical_cves} (required 0)"
        ))
        if not no_critical_cves:
            blocking.append(f"{artifact.security_critical_cves} critical CVE(s) detected")

        # Gate 4: security — high CVEs capped at 2
        high_cves_ok = artifact.security_high_cves <= 2
        results.append(GateResult(
            "security_high_cves",
            high_cves_ok,
            f"high CVEs={artifact.security_high_cves} (allowed ≤2)"
        ))
        if not high_cves_ok:
            blocking.append(f"{artifact.security_high_cves} high CVE(s) exceeds limit of 2")

        # Gate 5: Dynatrace health
        dynatrace_ok = artifact.dynatrace_health in (HealthState.HEALTHY, HealthState.WARNING)
        results.append(GateResult(
            "dynatrace_health",
            dynatrace_ok,
            f"dynatrace_health={artifact.dynatrace_health.value} (CRITICAL blocks deploy)"
        ))
        if not dynatrace_ok:
            blocking.append(f"Dynatrace health is CRITICAL — deployment blocked")

        # Gate 6: SLO budget
        slo_ok = artifact.slo_budget_state not in (BudgetState.EXHAUSTED, BudgetState.CRITICAL)
        results.append(GateResult(
            "slo_budget",
            slo_ok,
            f"slo_budget_state={artifact.slo_budget_state.value}"
        ))
        if not slo_ok:
            blocking.append(f"SLO budget {artifact.slo_budget_state.value} — deployment blocked")

        # Gate 7: cost
        cost_ok = artifact.estimated_cost_delta_gbp <= artifact.cost_budget_gbp
        results.append(GateResult(
            "cost_budget",
            cost_ok,
            f"cost_delta=£{artifact.estimated_cost_delta_gbp:.0f} (budget ≤£{artifact.cost_budget_gbp:.0f})"
        ))
        if not cost_ok:
            warnings.append(
                f"Cost delta £{artifact.estimated_cost_delta_gbp:.0f} exceeds budget £{artifact.cost_budget_gbp:.0f}"
            )

        if blocking:
            decision = DeployDecision.BLOCK
        elif warnings:
            decision = DeployDecision.WARN_PROCEED
        else:
            decision = DeployDecision.PROCEED

        summary = (
            f"{artifact.service_name}@{artifact.version}: {decision.value} | "
            f"blocks={len(blocking)} warns={len(warnings)}"
        )

        return DeploymentGateReport(
            service_name=artifact.service_name,
            version=artifact.version,
            decision=decision,
            gate_results=results,
            blocking_failures=blocking,
            warnings=warnings,
            summary=summary,
        )


# ---------------------------------------------------------------------------
# 4. Incident Management Engine
# ---------------------------------------------------------------------------

@dataclass
class Incident:
    incident_id: str
    service_name: str
    severity: IncidentSeverity
    detected_at: float
    resolved_at: Optional[float] = None
    slo_impact_minutes: float = 0.0
    root_cause: str = ""


@dataclass
class IncidentReport:
    incident_id: str
    severity: IncidentSeverity
    mttd_minutes: Optional[float]      # mean time to detect
    mttr_minutes: Optional[float]      # mean time to resolve
    slo_budget_impact_minutes: float
    pir_required: bool
    pir_deadline_hours: int
    recommended_priority: str
    summary: str


class IncidentManagementEngine:
    """
    Classifies incidents by severity, computes MTTD/MTTR,
    assesses SLO budget impact, and schedules PIR actions.
    """

    PIR_THRESHOLDS = {
        IncidentSeverity.SEV1: 24,   # PIR within 24 hours
        IncidentSeverity.SEV2: 48,
        IncidentSeverity.SEV3: 168,  # 1 week
        IncidentSeverity.SEV4: 0,    # no PIR required
    }

    PRIORITY_MAP = {
        IncidentSeverity.SEV1: "P0 — immediate all-hands response",
        IncidentSeverity.SEV2: "P1 — senior SRE + on-call lead",
        IncidentSeverity.SEV3: "P2 — on-call SRE, next business hour",
        IncidentSeverity.SEV4: "P3 — ticket, resolve within sprint",
    }

    def report(self, incident: Incident, alert_fired_at: Optional[float] = None) -> IncidentReport:
        now = time.time()
        detected_at = alert_fired_at or incident.detected_at

        mttd_minutes = (incident.detected_at - detected_at) / 60 if alert_fired_at else None
        mttr_minutes = (
            (incident.resolved_at - incident.detected_at) / 60
            if incident.resolved_at else None
        )

        pir_deadline = self.PIR_THRESHOLDS[incident.severity]
        pir_required = pir_deadline > 0

        return IncidentReport(
            incident_id=incident.incident_id,
            severity=incident.severity,
            mttd_minutes=mttd_minutes,
            mttr_minutes=mttr_minutes,
            slo_budget_impact_minutes=incident.slo_impact_minutes,
            pir_required=pir_required,
            pir_deadline_hours=pir_deadline,
            recommended_priority=self.PRIORITY_MAP[incident.severity],
            summary=(
                f"[{incident.severity.value}] {incident.service_name} | "
                f"MTTR={f'{mttr_minutes:.0f}min' if mttr_minutes else 'ongoing'} | "
                f"SLO impact={incident.slo_impact_minutes:.1f}min | "
                f"PIR={'required in ' + str(pir_deadline) + 'h' if pir_required else 'not required'}"
            ),
        )
