"""v1.1 LRC observability and Abort reliability regression tests."""

import pytest

from chaos.lrc.executor import (ABORTED, COMPLETED, FAILED, IN_PROGRESS, QUEUED, REJECTED,
                                Behaviour, SimClock, SimulatedLRCExecutor)
from chaos.session import ObservationSession, SessionConfig

def test_fifo_promotion_and_lifecycle_event_order_are_deterministic():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=8, max_executing=1)
    first = executor.submit("CSP", "First", Behaviour(delay_polls=2))
    second = executor.submit("CSP", "Second", Behaviour(delay_polls=2))
    third = executor.submit("CSP", "Third", Behaviour(delay_polls=1))
    assert [first.state, second.state, third.state] == [IN_PROGRESS, QUEUED, QUEUED]

    executor.tick()
    assert second.state == QUEUED
    executor.tick()
    assert first.state == COMPLETED
    assert second.state == IN_PROGRESS
    executor.tick()
    executor.tick()
    assert second.state == COMPLETED
    assert third.state == IN_PROGRESS
    executor.tick()
    assert third.state == COMPLETED

    starts = [e["command_id"] for e in executor.lifecycle_events if e["event"] == "started"]
    assert starts == [first.command_id, second.command_id, third.command_id]
    assert [e["sequence"] for e in executor.lifecycle_events] == list(
        range(1, len(executor.lifecycle_events) + 1))


def test_command_timing_metrics_and_protocol_snapshot_are_exposed():
    executor = SimulatedLRCExecutor(SimClock(250), queue_enabled=True,
                                    max_queued=4, max_executing=1)
    first = executor.submit("SDP", "Configure", Behaviour(delay_polls=2))
    waiting = executor.submit("SDP", "Scan", Behaviour(delay_polls=1))
    executor.tick()
    executor.tick()
    executor.tick()

    first_data = first.to_dict()
    waiting_data = waiting.to_dict()
    assert first_data["queue_wait_ms"] == 0
    assert first_data["execution_duration_ms"] == 500
    assert first_data["total_duration_ms"] == 500
    assert waiting_data["queue_wait_ms"] == 500
    assert waiting_data["execution_duration_ms"] == 250
    snap = executor.protocol_snapshot()
    assert snap["simulator_only"] is True
    assert snap["lrcQueue"] == []
    assert snap["lrcExecuting"] == []
    assert {r["command_id"] for r in snap["lrcFinished"]} == {first.command_id, waiting.command_id}
    assert executor.command_timeline(waiting.command_id)[0]["event"] == "submitted"


def test_repeated_abort_commands_keep_barrier_until_all_abort_lrcs_finish():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=8, max_executing=1)
    running = executor.submit("CSP", "Configure", Behaviour(delay_polls=3))
    abort_one = executor.submit("CSP", "Abort", Behaviour(delay_polls=1))
    abort_two = executor.submit("CSP", "Abort", Behaviour(delay_polls=2))
    assert running.abort_requested
    assert abort_one.state == IN_PROGRESS and abort_two.state == IN_PROGRESS
    executor.tick()
    assert running.state == IN_PROGRESS
    assert abort_one.state == IN_PROGRESS and abort_two.state == IN_PROGRESS
    executor.tick()
    assert running.state == IN_PROGRESS
    executor.tick()
    assert running.state == COMPLETED
    assert abort_one.state == COMPLETED
    assert abort_two.state == COMPLETED
    assert executor.queue_snapshot()["aborting_components"] == 0
    barrier_events = [e["event"] for e in executor.lifecycle_events
                      if e["event"].startswith("abort_barrier_")]
    assert barrier_events.count("abort_barrier_started") == 1
    assert "abort_barrier_reentered" in barrier_events
    assert barrier_events[-1] == "abort_barrier_released"


def test_abort_failure_does_not_release_barrier_before_running_work_drains():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=8, max_executing=1)
    running = executor.submit("SDP", "Configure", Behaviour(delay_polls=3))
    abort = executor.submit("SDP", "Abort", Behaviour(outcome="fail"))
    executor.tick()
    assert abort.state == IN_PROGRESS
    assert executor.queue_snapshot()["aborting_components"] == 1
    executor.tick()
    assert abort.state == IN_PROGRESS
    assert running.state == IN_PROGRESS
    assert executor.queue_snapshot()["aborting_components"] == 1
    executor.tick()
    assert running.state == COMPLETED
    assert abort.state == FAILED
    assert executor.queue_snapshot()["aborting_components"] == 0


def test_abort_hang_keeps_barrier_and_rejects_new_submissions():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=8, max_executing=1)
    running = executor.submit("MCCS", "Configure", Behaviour(outcome="hang"))
    abort = executor.submit("MCCS", "Abort", Behaviour(outcome="hang"))
    executor.tick()
    assert running.state == IN_PROGRESS and abort.state == IN_PROGRESS
    assert executor.queue_snapshot()["aborting_components"] == 1
    rejected = executor.submit("MCCS", "Scan", Behaviour())
    assert rejected.state == REJECTED
    assert rejected.message == "Queue is being aborted"


def test_non_cooperative_running_task_finishes_normally_after_abort_request():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=8, max_executing=1)
    running = executor.submit("CSP", "Configure",
                              Behaviour(delay_polls=2, abort_response="complete"))
    abort = executor.submit("CSP", "Abort", Behaviour())
    assert running.abort_requested
    executor.tick()
    assert running.state == IN_PROGRESS
    executor.tick()
    assert running.state == COMPLETED
    assert abort.state == COMPLETED


def test_abort_barrier_and_lifecycle_events_are_isolated_by_executor_key():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=8, max_executing=1)
    peer = executor.submit("CSP", "Configure", Behaviour(outcome="hang"),
                           queue_key="subarray-02:CSP")
    local = executor.submit("CSP", "Configure", Behaviour(delay_polls=2),
                            queue_key="subarray-01:CSP")
    abort = executor.submit("CSP", "Abort", Behaviour(), queue_key="subarray-01:CSP")
    executor.tick()
    assert local.state == IN_PROGRESS and abort.state == IN_PROGRESS
    executor.tick()
    assert local.state == COMPLETED and abort.state == COMPLETED
    assert peer.state == IN_PROGRESS and not peer.abort_requested
    assert not any(e["event"] == "abort_requested" and e["executor_key"] == "subarray-02:CSP"
                   for e in executor.lifecycle_events)


def test_abort_not_allowed_outcome_is_reported_after_running_work_drains():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=8, max_executing=1)
    running = executor.submit("CSP", "Configure", Behaviour(delay_polls=2))
    abort = executor.submit("CSP", "Abort", Behaviour(outcome="not_allowed"))
    executor.tick()
    assert abort.state == IN_PROGRESS
    assert running.state == IN_PROGRESS
    executor.tick()
    assert running.state == COMPLETED
    assert abort.state == REJECTED
    assert abort.result_code == "NOT_ALLOWED"
    assert executor.queue_snapshot()["aborting_components"] == 0


def test_observation_report_contains_v11_lrc_diagnostics():
    report = ObservationSession(SessionConfig(
        name="v1.1 diagnostics smoke", release_profile="ska-low-32.5.0",
        run_through="Configure",
    )).run()
    diagnostics = report["lrc_diagnostics"]
    assert diagnostics["simulator_only"] is True
    assert diagnostics["lifecycle"]["event_count"] > 0
    assert set(diagnostics["protocol_snapshot"]) == {
        "simulator_only", "executor_key", "lrcQueue", "lrcExecuting", "lrcFinished"
    }
    assert set(diagnostics["command_timelines"]) == {
        command["command_id"] for command in report["commands"]
    }
    assert report["metrics"]["lrc_lifecycle_events"] == diagnostics["lifecycle"]["event_count"]


def test_adr_obsstate_profile_matches_supplied_diagram_without_changing_pinned_profile():
    from chaos.release import ADR_OBSSTATE, SKA_LOW_32_5_0

    adr = ADR_OBSSTATE
    assert adr.allowed_from["AssignResources"] == frozenset({"EMPTY"})
    assert adr.allowed_from["End"] == frozenset({"READY"})
    assert adr.allowed_from["ReleaseAllResources"] == frozenset({"IDLE"})
    assert adr.allowed_from["ObsReset"] == frozenset()
    assert adr.scan_auto_end is False
    # Keep the previously modelled 32.5.0 rules independent from the ADR view.
    assert SKA_LOW_32_5_0.allowed_from["AssignResources"] == frozenset({"EMPTY", "IDLE"})
    assert SKA_LOW_32_5_0.allowed_from["End"] == frozenset({"IDLE", "READY"})


def test_adr_obsstate_lifecycle_path_and_end_scan_transition():
    cfg = SessionConfig(release_profile="adr-obsstate", run_through="AssignResources")
    session = ObservationSession(cfg)
    report = session.run()
    assert report["final_states"]["TMC"] == "IDLE"

    # Configure and Scan are normal stages; drive a fresh session through Scan.
    scanned = ObservationSession(SessionConfig(release_profile="adr-obsstate", run_through="Scan")).run()
    assert scanned["final_states"]["TMC"] == "SCANNING"
    assert "EndScan" not in [c["command"] for c in scanned["tmc_commands"]]
    after_scan = ObservationSession(SessionConfig(release_profile="adr-obsstate", run_through="Scan"))
    after_scan.run()
    assert after_scan.execute_lifecycle("EndScan") is True
    assert after_scan.states["TMC"] == "READY"

    assert session.execute_lifecycle("End") is False  # End is not allowed from IDLE in ADR profile
    ready = ObservationSession(SessionConfig(release_profile="adr-obsstate", run_through="Configure"))
    ready.run()
    assert ready.states["TMC"] == "READY"
    assert ready.execute_lifecycle("End") is True
    assert ready.states["TMC"] == "IDLE"
    assert ready.execute_lifecycle("ReleaseAllResources") is True
    assert ready.states["TMC"] == "EMPTY"


def test_adr_obsstate_disables_obsreset_and_requires_explicit_restart_recovery():
    with pytest.raises(ValueError, match="ObsReset recovery is not supported"):
        SessionConfig(release_profile="adr-obsstate", recovery="obsreset").validate()
    session = ObservationSession(SessionConfig(release_profile="adr-obsstate", run_through="AssignResources"))
    session.run()
    assert session.execute_lifecycle("ObsReset") is False


def test_adr_obsstate_restart_accepts_aborted_state():
    session = ObservationSession(SessionConfig(
        release_profile="adr-obsstate", run_through="Scan", abort="after"
    ))
    report = session.run()
    assert report["final_states"]["TMC"] == "ABORTED"
    assert session._drive(session._restart()) is True
    assert session.states["TMC"] == "EMPTY"


def test_adr_obsstate_restart_recovers_a_fatal_leaf_fault():
    from chaos.session import TimedEvent

    report = ObservationSession(SessionConfig(
        release_profile="adr-obsstate", run_through="AssignResources", recovery="restart",
        events=[TimedEvent(at_poll=1, action="leaf_fault", target="CSP")],
    )).run()
    assert report["metrics"]["recovery_status"] == "recovered"
    assert report["final_states"]["TMC"] == "EMPTY"
    assert report["final_states"]["CSP"] == "EMPTY"
