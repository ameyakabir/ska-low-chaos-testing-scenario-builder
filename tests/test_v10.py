from chaos.lrc.executor import (ABORTED, COMPLETED, FAILED, IN_PROGRESS, QUEUED, REJECTED,
                                Behaviour, SimClock, SimulatedLRCExecutor)


def test_abort_command_uses_reserved_lane_and_waits_for_running_work():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=32, max_executing=1)
    running = executor.submit("CSP", "Configure", Behaviour(delay_polls=3))
    waiting = executor.submit("CSP", "Scan", Behaviour())
    abort = executor.submit("CSP", "Abort", Behaviour())

    assert running.state == IN_PROGRESS
    assert running.abort_requested
    assert waiting.state == ABORTED
    assert abort.state == IN_PROGRESS
    assert executor.queue_snapshot()["executing"] == 1
    assert executor.queue_snapshot()["abort_commands"] == 1

    executor.tick()
    executor.tick()
    assert running.state == IN_PROGRESS
    assert abort.state == IN_PROGRESS
    executor.tick()
    assert running.state == COMPLETED
    assert abort.state == COMPLETED
    assert executor.queue_snapshot()["aborting_components"] == 0


def test_abort_drain_is_scoped_to_device_instance_not_logical_component():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=32, max_executing=1)
    slow = executor.submit("CSP", "Configure", Behaviour(delay_polls=4),
                           queue_key="subarray-02:CSP")
    fast = executor.submit("CSP", "Configure", Behaviour(),
                           queue_key="subarray-01:CSP")
    abort = executor.submit("CSP", "Abort", Behaviour(), queue_key="subarray-01:CSP")

    assert slow.state == IN_PROGRESS
    assert fast.state == IN_PROGRESS
    assert abort.state == IN_PROGRESS
    executor.tick()
    assert fast.state == COMPLETED
    assert abort.state == COMPLETED
    assert slow.state == IN_PROGRESS
    assert slow.abort_requested is False


def test_queue_abort_rejects_submissions_until_abort_lrc_finishes():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=32, max_executing=1)
    running = executor.submit("SDP", "Configure", Behaviour(delay_polls=2))
    abort = executor.submit("SDP", "Abort", Behaviour(delay_polls=2))
    during = executor.submit("SDP", "Scan", Behaviour())
    assert running.abort_requested
    assert during.state == REJECTED
    executor.tick()
    assert running.state == IN_PROGRESS and abort.state == IN_PROGRESS
    executor.tick()
    assert running.state == COMPLETED and abort.state == COMPLETED
    after = executor.submit("SDP", "Scan", Behaviour())
    assert after.state == IN_PROGRESS


def test_queue_limits_are_independent_per_executor_key():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=1, max_executing=1)
    a = executor.submit("CSP", "Configure", Behaviour(outcome="hang"), queue_key="sa1:CSP")
    b = executor.submit("CSP", "Configure", Behaviour(outcome="hang"), queue_key="sa2:CSP")
    assert a.state == IN_PROGRESS
    assert b.state == IN_PROGRESS
    assert executor.queue_snapshot()["components"]["sa1:CSP"]["outstanding"] == 1
    assert executor.queue_snapshot()["components"]["sa2:CSP"]["outstanding"] == 1


def test_running_task_can_cooperatively_finish_as_aborted():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=32, max_executing=1)
    running = executor.submit("CSP", "Configure",
                              Behaviour(delay_polls=2, abort_response="aborted"))
    abort = executor.submit("CSP", "Abort", Behaviour())
    assert running.abort_requested
    executor.tick()
    assert running.state == IN_PROGRESS and abort.state == IN_PROGRESS
    executor.tick()
    assert running.state == ABORTED
    assert abort.state == COMPLETED


def test_default_queue_accepts_32_outstanding_and_rejects_33rd():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=32, max_executing=1)
    records = [executor.submit("MCCS", f"Command{i}", Behaviour(outcome="hang"))
               for i in range(32)]
    overflow = executor.submit("MCCS", "Command32", Behaviour())
    assert all(record.state in {IN_PROGRESS, QUEUED} for record in records)
    assert sum(record.state == IN_PROGRESS for record in records) == 1
    assert sum(record.state == QUEUED for record in records) == 31
    assert overflow.state == REJECTED
    assert executor.queue_snapshot()["components"]["MCCS"]["outstanding"] == 32


def test_non_positive_queue_capacity_normalises_to_one():
    executor = SimulatedLRCExecutor(SimClock(100), queue_enabled=True,
                                    max_queued=0, max_executing=1)
    assert executor.max_queued == 1
    first = executor.submit("SDP", "First", Behaviour(outcome="hang"))
    second = executor.submit("SDP", "Second", Behaviour())
    assert first.state == IN_PROGRESS
    assert second.state == REJECTED

