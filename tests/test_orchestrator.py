import pytest
from chaos.models import FaultSpec, Scenario
from chaos.orchestrator import ScenarioOrchestrator


def make_scenario(mode="unavailable", latency=2500, timeout=1000,
                  source="TMC", target="CSP", operation="AssignResources"):
    return Scenario(
        scenario_id="test-scenario",
        name="Test scenario",
        description="Test simulated failure and recovery",
        source_subsystem=source,
        target_subsystem=target,
        operation=operation,
        fault=FaultSpec(source, target, mode, latency, timeout),
    )


def test_csp_communication_failure_has_state_history_and_recovery():
    result = ScenarioOrchestrator().run(make_scenario())
    assert result.passed
    assert result.request_results["baseline"]["success"]
    assert not result.request_results["faulted"]["success"]
    assert result.request_results["recovery"]["success"]
    assert result.state_history[0]["states"]["TMC"] == "READY"
    assert result.state_history[2]["states"]["TMC"] == "FAULT"
    assert result.state_history[3]["states"]["TMC"] == "READY"


def test_latency_below_timeout_is_not_a_failure_injection():
    result = ScenarioOrchestrator().run(make_scenario("latency", 500, 1000))
    assert result.request_results["faulted"]["success"]
    assert not result.passed


def test_sdp_communication_loss_template_path():
    result = ScenarioOrchestrator().run(
        make_scenario("unavailable", source="TMC", target="SDP", operation="Configure")
    )
    assert result.passed
    assert result.impact_analysis["communication_path"] == "TMC -> SDP"


def test_invalid_fault_mode_rejected():
    with pytest.raises(ValueError):
        ScenarioOrchestrator().run(make_scenario("partition"))


def test_same_source_and_target_rejected():
    with pytest.raises(ValueError):
        ScenarioOrchestrator().run(make_scenario(source="CSP", target="CSP"))
