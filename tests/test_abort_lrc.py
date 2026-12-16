import pytest

from chaos.lrc.abort import AbortFault, AbortWorkflowSimulator


def test_abort_success_fans_out_to_csp_and_sdp_and_completes_tmc():
    result = AbortWorkflowSimulator().run(AbortFault(target="NONE", outcome="success"))
    assert result["passed"]
    assert result["final_states"]["CSP"] == "ABORTED"
    assert result["final_states"]["SDP"] == "ABORTED"
    assert result["final_states"]["TMC"] == "ABORTED"
    assert result["commands"]["CSP"]["command"] == "Abort"
    assert result["commands"]["SDP"]["command"] == "Abort"
    assert result["metrics"]["total_polls"] == 2


def test_csp_abort_timeout_does_not_hide_sdp_success_and_faults_tmc():
    result = AbortWorkflowSimulator(max_polls=4).run(
        AbortFault(target="CSP", outcome="timeout", poll_limit=3)
    )
    assert not result["passed"]
    assert result["commands"]["CSP"]["state"] == "FAILED"
    assert result["commands"]["CSP"]["poll_count"] == 3
    assert result["commands"]["SDP"]["state"] == "ABORTED"
    assert result["final_states"]["CSP"] == "FAULT"
    assert result["final_states"]["SDP"] == "ABORTED"
    assert result["final_states"]["TMC"] == "FAULT"


def test_sdp_unavailable_is_recorded_as_independent_branch_failure():
    result = AbortWorkflowSimulator().run(AbortFault(target="SDP", outcome="unavailable"))
    assert result["commands"]["CSP"]["state"] == "ABORTED"
    assert result["commands"]["SDP"]["state"] == "FAILED"
    assert result["final_states"]["TMC"] == "FAULT"
    assert "SDP" in result["metrics"]["failed_components"]


@pytest.mark.parametrize("fault", [
    AbortFault(target="TMC"),
    AbortFault(target="CSP", outcome="bogus"),
    AbortFault(target="SDP", poll_limit=0),
])
def test_invalid_abort_fault_is_rejected(fault):
    with pytest.raises(ValueError):
        AbortWorkflowSimulator().run(fault)


def test_zero_max_polls_is_rejected():
    with pytest.raises(ValueError):
        AbortWorkflowSimulator(max_polls=0)
