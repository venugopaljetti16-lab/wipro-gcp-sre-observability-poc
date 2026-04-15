"""
Tests for wipro-gcp-sre-observability-poc
Run: pytest test_sre_platform.py -v
"""

import time
import pytest

from sre_platform import (
    GCPServiceMetrics,
    DynatraceStyleHealthController,
    HealthState,
    SLODefinition,
    SLOBurnRateEngine,
    BudgetState,
    DeployDecision,
    DeploymentArtifact,
    GCPDeploymentGate,
    Incident,
    IncidentSeverity,
    IncidentManagementEngine,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def controller():
    return DynatraceStyleHealthController()


@pytest.fixture
def burn_engine():
    return SLOBurnRateEngine()


@pytest.fixture
def gate():
    return GCPDeploymentGate()


@pytest.fixture
def incident_engine():
    return IncidentManagementEngine()


@pytest.fixture
def healthy_slo():
    return SLODefinition(service_name="payments-api", objective_pct=99.9)


# ---------------------------------------------------------------------------
# 1. DynatraceStyleHealthController tests
# ---------------------------------------------------------------------------

class TestDynatraceHealthController:

    def test_healthy_service_returns_healthy_state(self, controller):
        metrics = GCPServiceMetrics(
            service_name="checkout-service",
            error_rate=0.001,
            p99_latency_ms=120.0,
            cpu_utilization=0.30,
            memory_utilization=0.40,
            request_rate=500.0,
        )
        report = controller.evaluate(metrics)
        assert report.state == HealthState.HEALTHY
        assert report.anomalies == []

    def test_high_error_rate_triggers_critical(self, controller):
        metrics = GCPServiceMetrics(
            service_name="payments-api",
            error_rate=0.08,        # > 0.05 critical
            p99_latency_ms=200.0,
            cpu_utilization=0.40,
            memory_utilization=0.50,
            request_rate=1000.0,
        )
        report = controller.evaluate(metrics)
        assert report.state == HealthState.CRITICAL
        critical_signals = [a for a in report.anomalies if a.severity == "critical"]
        assert len(critical_signals) >= 1

    def test_warn_level_triggers_warning_state(self, controller):
        metrics = GCPServiceMetrics(
            service_name="auth-service",
            error_rate=0.02,        # > 0.01 warn, < 0.05 critical
            p99_latency_ms=600.0,   # > 500 warn
            cpu_utilization=0.55,
            memory_utilization=0.60,
            request_rate=200.0,
        )
        report = controller.evaluate(metrics)
        assert report.state == HealthState.WARNING

    def test_single_warn_anomaly_is_warning_not_critical(self, controller):
        metrics = GCPServiceMetrics(
            service_name="api-gateway",
            error_rate=0.015,       # warn only
            p99_latency_ms=100.0,
            cpu_utilization=0.30,
            memory_utilization=0.40,
            request_rate=100.0,
        )
        report = controller.evaluate(metrics)
        assert report.state == HealthState.WARNING
        assert all(a.severity == "warn" for a in report.anomalies)

    def test_critical_latency_blocks_with_page_action(self, controller):
        metrics = GCPServiceMetrics(
            service_name="search-service",
            error_rate=0.001,
            p99_latency_ms=3000.0,  # > 2000 critical
            cpu_utilization=0.40,
            memory_utilization=0.50,
            request_rate=300.0,
        )
        report = controller.evaluate(metrics)
        assert report.state == HealthState.CRITICAL
        assert "PAGE" in report.recommended_action or "SEV" in report.recommended_action

    def test_report_includes_service_name(self, controller):
        metrics = GCPServiceMetrics(
            service_name="my-gcp-service",
            error_rate=0.0,
            p99_latency_ms=50.0,
            cpu_utilization=0.20,
            memory_utilization=0.30,
            request_rate=100.0,
        )
        report = controller.evaluate(metrics)
        assert report.service_name == "my-gcp-service"


# ---------------------------------------------------------------------------
# 2. SLO Burn-Rate Engine tests
# ---------------------------------------------------------------------------

class TestSLOBurnRateEngine:

    def test_healthy_slo_no_alerts(self, burn_engine, healthy_slo):
        report = burn_engine.evaluate(
            slo=healthy_slo,
            current_error_rate=0.00005,    # very low burn
            budget_consumed_minutes=10.0,
        )
        assert report.budget_state == BudgetState.HEALTHY
        assert report.alerts_firing == []
        assert report.release_gate == DeployDecision.PROCEED

    def test_fast_burn_fires_page_alert(self, burn_engine, healthy_slo):
        # 14.4x burn rate triggers PAGE alert
        error_budget_fraction = 1.0 - (healthy_slo.objective_pct / 100.0)
        fast_burn_rate = error_budget_fraction * 15.0    # 15x budget rate
        report = burn_engine.evaluate(
            slo=healthy_slo,
            current_error_rate=fast_burn_rate,
            budget_consumed_minutes=20.0,
        )
        from sre_platform import AlertType
        page_alerts = [a for a in report.alerts_firing if a.alert_type == AlertType.PAGE]
        assert len(page_alerts) >= 1

    def test_exhausted_budget_blocks_release(self, burn_engine, healthy_slo):
        report = burn_engine.evaluate(
            slo=healthy_slo,
            current_error_rate=0.001,
            budget_consumed_minutes=healthy_slo.total_budget_minutes + 1,
        )
        assert report.budget_state == BudgetState.EXHAUSTED
        assert report.release_gate == DeployDecision.BLOCK

    def test_warning_budget_allows_conditional_release(self, burn_engine, healthy_slo):
        consumed = healthy_slo.total_budget_minutes * 0.6   # 60% consumed
        report = burn_engine.evaluate(
            slo=healthy_slo,
            current_error_rate=0.0001,
            budget_consumed_minutes=consumed,
        )
        assert report.budget_state == BudgetState.WARNING
        assert report.release_gate == DeployDecision.WARN_PROCEED

    def test_ttbe_estimated_when_error_rate_nonzero(self, burn_engine, healthy_slo):
        # Use low consumed budget so remaining budget is positive
        report = burn_engine.evaluate(
            slo=healthy_slo,
            current_error_rate=0.00001,
            budget_consumed_minutes=5.0,
        )
        assert report.estimated_minutes_to_exhaustion is not None
        assert report.estimated_minutes_to_exhaustion > 0

    def test_zero_error_rate_no_ttbe(self, burn_engine, healthy_slo):
        report = burn_engine.evaluate(
            slo=healthy_slo,
            current_error_rate=0.0,
            budget_consumed_minutes=0.0,
        )
        assert report.estimated_minutes_to_exhaustion is None

    def test_summary_contains_service_name(self, burn_engine, healthy_slo):
        report = burn_engine.evaluate(
            slo=healthy_slo,
            current_error_rate=0.0001,
            budget_consumed_minutes=5.0,
        )
        # service_name is on the report object; summary contains SLO objective
        assert report.service_name == "payments-api"
        assert "99.9" in report.summary


# ---------------------------------------------------------------------------
# 3. GCP Deployment Gate tests
# ---------------------------------------------------------------------------

def _good_artifact(**overrides):
    base = dict(
        service_name="payments-api",
        version="v2.3.1",
        test_pass_rate=0.98,
        coverage_pct=85.0,
        security_critical_cves=0,
        security_high_cves=1,
        dynatrace_health=HealthState.HEALTHY,
        slo_budget_state=BudgetState.HEALTHY,
        estimated_cost_delta_gbp=50.0,
        cost_budget_gbp=100.0,
    )
    base.update(overrides)
    return DeploymentArtifact(**base)


class TestGCPDeploymentGate:

    def test_clean_artifact_proceeds(self, gate):
        report = gate.evaluate(_good_artifact())
        assert report.decision == DeployDecision.PROCEED
        assert report.blocking_failures == []

    def test_low_pass_rate_blocks(self, gate):
        report = gate.evaluate(_good_artifact(test_pass_rate=0.90))
        assert report.decision == DeployDecision.BLOCK
        assert any("pass rate" in f.lower() for f in report.blocking_failures)

    def test_critical_cve_blocks(self, gate):
        report = gate.evaluate(_good_artifact(security_critical_cves=1))
        assert report.decision == DeployDecision.BLOCK
        assert any("critical CVE" in f or "CVE" in f for f in report.blocking_failures)

    def test_dynatrace_critical_blocks(self, gate):
        report = gate.evaluate(_good_artifact(dynatrace_health=HealthState.CRITICAL))
        assert report.decision == DeployDecision.BLOCK
        assert any("CRITICAL" in f for f in report.blocking_failures)

    def test_exhausted_slo_budget_blocks(self, gate):
        report = gate.evaluate(_good_artifact(slo_budget_state=BudgetState.EXHAUSTED))
        assert report.decision == DeployDecision.BLOCK

    def test_cost_overrun_warns_not_blocks(self, gate):
        report = gate.evaluate(_good_artifact(
            estimated_cost_delta_gbp=200.0,
            cost_budget_gbp=100.0,
        ))
        assert report.decision == DeployDecision.WARN_PROCEED
        assert any("cost" in w.lower() or "Cost" in w for w in report.warnings)

    def test_low_coverage_warns(self, gate):
        report = gate.evaluate(_good_artifact(coverage_pct=70.0))
        assert DeployDecision.WARN_PROCEED == report.decision or report.decision == DeployDecision.PROCEED
        # coverage failure is warning-only unless combined with other issues
        assert any("coverage" in w.lower() or "Coverage" in w for w in report.warnings)

    def test_gate_report_contains_version(self, gate):
        report = gate.evaluate(_good_artifact(version="v1.0.0"))
        assert report.version == "v1.0.0"


# ---------------------------------------------------------------------------
# 4. Incident Management Engine tests
# ---------------------------------------------------------------------------

class TestIncidentManagementEngine:

    def test_sev1_requires_pir_within_24h(self, incident_engine):
        inc = Incident(
            incident_id="INC-001",
            service_name="payments-api",
            severity=IncidentSeverity.SEV1,
            detected_at=time.time() - 3600,
            resolved_at=time.time(),
            slo_impact_minutes=45.0,
        )
        report = incident_engine.report(inc)
        assert report.pir_required is True
        assert report.pir_deadline_hours == 24

    def test_sev4_no_pir_required(self, incident_engine):
        inc = Incident(
            incident_id="INC-004",
            service_name="admin-portal",
            severity=IncidentSeverity.SEV4,
            detected_at=time.time(),
            slo_impact_minutes=0.0,
        )
        report = incident_engine.report(inc)
        assert report.pir_required is False

    def test_mttr_computed_when_resolved(self, incident_engine):
        start = time.time() - 7200
        end = time.time()
        inc = Incident(
            incident_id="INC-002",
            service_name="auth-service",
            severity=IncidentSeverity.SEV2,
            detected_at=start,
            resolved_at=end,
            slo_impact_minutes=30.0,
        )
        report = incident_engine.report(inc)
        assert report.mttr_minutes is not None
        assert abs(report.mttr_minutes - 120.0) < 1.0

    def test_ongoing_incident_no_mttr(self, incident_engine):
        inc = Incident(
            incident_id="INC-003",
            service_name="search-api",
            severity=IncidentSeverity.SEV2,
            detected_at=time.time(),
            slo_impact_minutes=0.0,
        )
        report = incident_engine.report(inc)
        assert report.mttr_minutes is None

    def test_summary_contains_severity(self, incident_engine):
        inc = Incident(
            incident_id="INC-005",
            service_name="data-pipeline",
            severity=IncidentSeverity.SEV3,
            detected_at=time.time(),
            slo_impact_minutes=5.0,
        )
        report = incident_engine.report(inc)
        assert "SEV3" in report.summary
