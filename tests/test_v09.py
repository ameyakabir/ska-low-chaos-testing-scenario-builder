from chaos.lrc.executor import (ABORTED, COMPLETED, IN_PROGRESS, QUEUED, REJECTED, Behaviour,
                                SimClock, SimulatedLRCExecutor)
from chaos.release.telmodel_validation import validate_pinned_payloads


def test_release_queue_limits_and_fifo_execution():
    clock = SimClock(100)
    executor = SimulatedLRCExecutor(clock, queue_enabled=True, max_queued=32, max_executing=1)
    records = [executor.submit("CSP", f"Cmd{i}", Behaviour(delay_polls=2)) for i in range(4)]
    assert [r.state for r in records] == [IN_PROGRESS, QUEUED, QUEUED, QUEUED]
    assert executor.queue_snapshot()["queued"] == 3
    assert executor.queue_snapshot()["executing"] == 1
    for _ in range(8):
        executor.tick()
    assert all(r.state == COMPLETED for r in records)
    start_times = [next(h["sim_time_ms"] for h in r.history if h["to"] == IN_PROGRESS) for r in records]
    assert start_times == [0, 200, 400, 600]


def test_queue_capacity_counts_running_and_waiting_submissions():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True, max_queued=2, max_executing=1)
    running = executor.submit("CSP", "Running", Behaviour(outcome="hang"))
    waiting = executor.submit("CSP", "Waiting", Behaviour(outcome="hang"))
    overflow = executor.submit("CSP", "Overflow", Behaviour())
    assert running.state == IN_PROGRESS
    assert waiting.state == QUEUED
    assert overflow.state == REJECTED
    assert "maximum of 2" in overflow.message


def test_abort_marks_waiters_aborted_signals_running_and_blocks_new_work():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True, max_queued=32, max_executing=1)
    running = executor.submit("CSP", "Running", Behaviour(delay_polls=2))
    waiting = executor.submit("CSP", "Waiting", Behaviour())
    outcome = executor.begin_abort("CSP")
    assert outcome == {"aborted_queued": 1, "abort_requested_running": 1}
    assert waiting.state == ABORTED
    assert running.state == IN_PROGRESS and running.abort_requested
    rejected = executor.submit("CSP", "DuringAbort", Behaviour())
    assert rejected.state == REJECTED
    assert rejected.message == "Queue is being aborted"
    executor.tick()
    executor.tick()
    assert running.state == COMPLETED
    accepted = executor.submit("CSP", "AfterAbort", Behaviour())
    assert accepted.state == IN_PROGRESS


def test_optional_telmodel_validation_degrades_gracefully_when_absent(monkeypatch):
    import builtins
    real_import = builtins.__import__
    def guarded(name, *args, **kwargs):
        if name.startswith("ska_telmodel"):
            raise ImportError("not installed in test environment")
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    result = validate_pinned_payloads({"Scan": {"scan_id": 1}})
    assert result["available"] is False
    assert result["results"] == []


def test_pinned_scan_is_gated_by_ready_to_scan_quality_monitor():
    from chaos.session.observation import ObservationSession, SessionConfig
    report = ObservationSession(SessionConfig(
        release_profile="ska-low-32.5.0", run_through="Scan",
        beam_locked_percent=65.0, ready_to_scan_threshold=80.0)).run()
    assert report["final_states"]["TMC"] == "READY"
    assert any(e["kind"] == "QUALITY_GATE" or "readyToScan is false" in e["message"]
               for e in report["timeline"])
    assert not any(b["command"] == "Scan" for b in report["branches"])


def test_assign_and_release_are_recorded_as_central_node_routes():
    from chaos.session.observation import ObservationSession, SessionConfig
    report = ObservationSession(SessionConfig(
        release_profile="ska-low-32.5.0", run_through="ReleaseAllResources")).run()
    routed = [e for e in report["timeline"] if e["kind"] == "CENTRAL_NODE_ROUTE"]
    assert [e["details"]["command"] for e in routed] == ["AssignResources", "ReleaseAllResources"]
    assert all(e["component"] == "low-tmc/central-node/0" for e in routed)
