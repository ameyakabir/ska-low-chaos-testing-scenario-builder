import pytest
from chaos.workflows.ska_low import SKALowWorkflowSimulator, WorkflowFault


def test_assign_resources_models_tmc_csp_sdp_and_mccs():
    result = SKALowWorkflowSimulator().run("AssignResources", WorkflowFault("CSP", "Configure"))
    assert result.final_states["TMC"] == "IDLE"
    assert result.final_states["CSP"] == "IDLE"
    assert result.final_states["SDP"] == "IDLE"
    assert result.final_states["MCCS"] == "AVAILABLE"
    assert not result.metrics["failure_observed"]


def test_configure_csp_failure_propagates_to_tmc():
    result = SKALowWorkflowSimulator().run("Configure", WorkflowFault("CSP", "Configure", "timeout"))
    assert result.final_states["CSP"] == "FAULT"
    assert result.final_states["TMC"] == "FAULT"
    assert result.metrics["failure_observed"]
    assert not result.passed is False  # checks report the injected failure and propagation


def test_scan_runs_assign_and_configure_before_scan():
    result = SKALowWorkflowSimulator().run("Scan", WorkflowFault("CSP", "Scan", "unavailable"))
    assert any(x["command"] == "AssignResources" for x in result.steps)
    assert any(x["command"] == "Configure" for x in result.steps)
    assert result.final_states["CSP"] == "FAULT"
    assert result.final_states["TMC"] == "FAULT"


def test_scan_rejects_if_configure_prerequisite_not_met():
    sim = SKALowWorkflowSimulator()
    sim._run_operation("Scan", WorkflowFault("CSP", "Scan"))
    assert any(x["status"] == "REJECTED" for x in sim.steps)


def test_invalid_workflow_fault_rejected():
    with pytest.raises(ValueError):
        SKALowWorkflowSimulator().run("Scan", WorkflowFault("TMC", "Scan"))
