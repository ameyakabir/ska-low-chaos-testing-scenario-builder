import json
from pathlib import Path

import pytest

from chaos.session import ObservationSession, SessionConfig, SessionFault

PRESETS = json.loads((Path(__file__).parent.parent / "config" / "session_scenarios.json").read_text())


def run(**kwargs):
    return ObservationSession(SessionConfig(**kwargs)).run()


@pytest.mark.parametrize("preset", PRESETS, ids=[p["name"] for p in PRESETS])
def test_every_preset_meets_its_declared_expectation(preset):
    result = ObservationSession(SessionConfig.from_dict(preset)).run()
    assert result["passed"], [c for c in result["checks"] if not c["passed"]]
    json.dumps(result)  # report must be JSON-exportable


def test_nominal_session_chains_real_state_into_abort():
    result = run(abort="after")
    tmc = [t["to"] for t in result["transitions"] if t["component"] == "TMC"]
    assert tmc == ["RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING", "ABORTING", "ABORTED"]
    assert result["final_states"] == {"TMC": "ABORTED", "CSP": "ABORTED", "SDP": "ABORTED", "MCCS": "AVAILABLE"}


def test_partial_abort_is_not_collapsed_into_success():
    result = run(abort="after", faults=[SessionFault("CSP", "Abort", "hang")])
    aborts = {b["component"]: b["status"] for b in result["branches"] if b["command"] == "Abort"}
    assert aborts == {"CSP": "TIMED_OUT", "SDP": "COMPLETED"}
    assert result["final_states"]["CSP"] == "ABORTING"
    assert result["final_states"]["SDP"] == "ABORTED"
    assert result["final_states"]["TMC"] == "FAULT"
    assert any(f.startswith("Partial Abort") for f in result["findings"])


@pytest.mark.parametrize("policy, expected", [("FAULT", "FAULT"), ("STUCK", "ABORTING")])
def test_tmc_final_state_follows_explicit_failure_policy(policy, expected):
    result = run(abort="after", tmc_failure_policy=policy, faults=[SessionFault("SDP", "Abort", "hang")])
    assert result["final_states"]["TMC"] == expected


@pytest.mark.parametrize("timeout_polls, expect_timeout", [(2, True), (3, False)])
def test_timeout_boundary(timeout_polls, expect_timeout):
    result = run(run_through="Configure", timeout_polls=timeout_polls,
                 faults=[SessionFault("CSP", "Configure", "delayed", delay_polls=3)])
    csp = next(b for b in result["branches"] if b["command"] == "Configure" and b["component"] == "CSP")
    assert (csp["status"] == "TIMED_OUT") is expect_timeout
    assert result["final_states"]["TMC"] == ("FAULT" if expect_timeout else "READY")


def test_late_completion_after_tmc_timeout_is_recorded():
    result = run(run_through="Configure", timeout_polls=2,
                 faults=[SessionFault("CSP", "Configure", "delayed", delay_polls=4)])
    kinds = [e["kind"] for e in result["timeline"]]
    assert kinds.index("TIMEOUT") < kinds.index("LATE_COMPLETION")
    assert result["final_states"]["CSP"] == "READY" and result["final_states"]["TMC"] == "FAULT"


def test_late_window_zero_does_not_observe_late_completion():
    result = run(run_through="Configure", timeout_polls=2, late_window_polls=0,
                 faults=[SessionFault("CSP", "Configure", "delayed", delay_polls=4)])
    assert all(e["kind"] != "LATE_COMPLETION" for e in result["timeline"])
    assert result["final_states"]["CSP"] == "CONFIGURING"


def test_abort_during_in_progress_command_aborts_the_in_flight_lrc():
    result = run(run_through="Configure", abort="during", abort_after_polls=1, timeout_polls=5,
                 faults=[SessionFault("CSP", "Configure", "delayed", delay_polls=4)])
    configure = next(c for c in result["commands"] if c["component"] == "CSP" and c["command"] == "Configure")
    assert configure["state"] == "ABORTED"
    assert result["final_states"]["TMC"] == "ABORTED"


def test_communication_loss_leaves_target_state_untouched():
    result = run(abort="after", faults=[SessionFault("SDP", "Abort", "unavailable")])
    sdp = next(b for b in result["branches"] if b["command"] == "Abort" and b["component"] == "SDP")
    assert sdp["status"] == "COMMUNICATION_FAILED" and sdp["command_id"] is None
    assert result["final_states"]["SDP"] == "SCANNING"


def test_abort_rejected_by_tmc_in_fault():
    result = run(run_through="Configure", abort="after", faults=[SessionFault("CSP", "Configure", "fail")])
    assert any("Abort rejected" in e["message"] for e in result["timeline"])
    assert result["final_states"]["TMC"] == "FAULT"


def test_retry_not_permitted_when_tmc_is_fault():
    result = run(abort="after", tmc_failure_policy="FAULT", recovery="retry",
                 faults=[SessionFault("CSP", "Abort", "unavailable", clears_after_attempts=1)])
    assert result["metrics"]["recovery_status"] == "failed"
    assert result["metrics"]["retries_used"] == 0


def test_retry_exhausts_budget_when_fault_persists():
    result = run(abort="after", tmc_failure_policy="STUCK", recovery="retry", max_retries=2,
                 faults=[SessionFault("CSP", "Abort", "unavailable")])
    assert result["metrics"]["retries_used"] == 2
    assert result["metrics"]["recovery_status"] == "failed"
    assert result["final_states"]["TMC"] == "ABORTING"


def test_recovery_time_is_measured_on_the_simulated_clock():
    result = run(abort="after", tmc_failure_policy="STUCK", recovery="retry", poll_interval_ms=250,
                 faults=[SessionFault("CSP", "Abort", "unavailable", clears_after_attempts=1)])
    assert result["metrics"]["recovery_status"] == "recovered"
    assert result["metrics"]["recovery_time_ms"] == 250  # one retry poll


def test_no_recovery_when_nothing_failed():
    result = run(abort="after", recovery="restart")
    assert result["metrics"]["recovery_status"] == "not_required"
    assert result["final_states"]["TMC"] == "ABORTED"


def test_timeline_contains_every_command_poll_timeout_and_fault():
    result = run(abort="after", faults=[SessionFault("CSP", "Abort", "hang")])
    kinds = {e["kind"] for e in result["timeline"]}
    assert {"COMMAND", "POLL", "TIMEOUT", "FAULT", "TRANSITION"} <= kinds
    logged = {e["details"].get("command_id") for e in result["timeline"]}
    assert all(c["command_id"] in logged for c in result["commands"])
    times = [e["sim_time_ms"] for e in result["timeline"]]
    assert times == sorted(times)


def test_session_is_deterministic():
    cfg = dict(abort="after", recovery="restart", faults=[SessionFault("CSP", "Abort", "delayed", delay_polls=5)])
    a, b = run(**cfg), run(**cfg)
    strip = lambda r: [(e["sim_time_ms"], e["kind"], e["component"], e["message"]) for e in r["timeline"]]
    assert strip(a) == strip(b)


@pytest.mark.parametrize("kwargs", [
    {"run_through": "Abort"}, {"abort": "sometimes"}, {"tmc_failure_policy": "IGNORE"},
    {"recovery": "reboot"}, {"timeout_polls": 0}, {"late_window_polls": -1},
    {"faults": [SessionFault("TMC", "Configure", "fail")]},
    {"faults": [SessionFault("CSP", "Configure", "explode")]},
    {"faults": [SessionFault("MCCS", "Scan", "fail")]},
])
def test_invalid_config_rejected(kwargs):
    with pytest.raises(ValueError):
        SessionConfig(**kwargs).validate()
