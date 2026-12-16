import pytest

from chaos.lrc.executor import (ABORTED, COMPLETED, FAILED, IN_PROGRESS, NOT_FOUND, REJECTED, Behaviour,
                                CommunicationError, SimClock, SimulatedLRCExecutor)


@pytest.fixture
def executor():
    return SimulatedLRCExecutor(SimClock(poll_interval_ms=100))


def test_success_lifecycle_queued_in_progress_completed(executor):
    cmd = executor.submit("CSP", "Configure", Behaviour("success"))
    assert executor.check_status(cmd.command_id)["status"] == IN_PROGRESS
    executor.tick()
    assert executor.check_status(cmd.command_id)["status"] == COMPLETED
    assert [h["to"] for h in cmd.history] == ["QUEUED", IN_PROGRESS, COMPLETED]
    assert cmd.completed_at_ms == 100


def test_delayed_command_is_pending_until_its_boundary(executor):
    cmd = executor.submit("SDP", "Configure", Behaviour("delayed", delay_polls=3))
    for _ in range(2):
        executor.tick()
        assert executor.check_status(cmd.command_id)["status"] == IN_PROGRESS
    executor.tick()  # exactly on the boundary
    assert executor.check_status(cmd.command_id)["status"] == COMPLETED


def test_fail_resolves_failed(executor):
    cmd = executor.submit("CSP", "Configure", Behaviour("fail"))
    executor.tick()
    assert executor.check_status(cmd.command_id)["status"] == FAILED


def test_hang_never_resolves_but_can_be_aborted(executor):
    cmd = executor.submit("CSP", "Abort", Behaviour("hang"))
    for _ in range(50):
        executor.tick()
    assert executor.check_status(cmd.command_id)["status"] == IN_PROGRESS
    assert executor.abort(cmd.command_id, "test")
    assert executor.check_status(cmd.command_id)["status"] == ABORTED
    assert not executor.abort(cmd.command_id, "already terminal")


def test_reject_is_terminal_at_submission(executor):
    cmd = executor.submit("SDP", "Scan", Behaviour("reject", reason="not allowed"))
    assert cmd.state == REJECTED and cmd.message == "not allowed"


def test_unavailable_raises_and_issues_no_command_id(executor):
    with pytest.raises(CommunicationError, match="ConnectionFailed"):
        executor.submit("CSP", "Abort", Behaviour("unavailable"))
    assert executor.commands == {}


def test_progress_is_clock_driven_not_poll_driven(executor):
    # A command keeps running when nobody polls it: this enables late completion.
    cmd = executor.submit("CSP", "Configure", Behaviour("delayed", delay_polls=2))
    executor.tick()
    executor.tick()
    assert cmd.state == COMPLETED and cmd.poll_count == 0


def test_poll_counts_and_unknown_ids(executor):
    cmd = executor.submit("CSP", "Configure", Behaviour("success"))
    executor.check_status(cmd.command_id)
    executor.check_status(cmd.command_id)
    assert cmd.poll_count == 2
    assert executor.check_status("does-not-exist")["status"] == NOT_FOUND


def test_command_ids_are_unique_and_deterministic():
    ids = []
    for _ in range(2):
        ex = SimulatedLRCExecutor(SimClock(100))
        ids.append([ex.submit(c, "Abort", Behaviour()).command_id for c in ("CSP", "SDP")])
    assert ids[0] == ids[1]
    assert len(set(ids[0])) == 2


@pytest.mark.parametrize("behaviour", [Behaviour("bogus"), Behaviour("success", delay_polls=0)])
def test_invalid_behaviour_rejected(executor, behaviour):
    with pytest.raises(ValueError):
        executor.submit("CSP", "Configure", behaviour)


def test_clock_rejects_non_positive_interval():
    with pytest.raises(ValueError):
        SimClock(0)
