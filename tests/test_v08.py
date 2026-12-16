"""v0.8 tests: release profiles, timed events, interleaved sweeps, mapping doc, v0.8 presets."""
import json
from pathlib import Path

import pytest

from chaos.lrc.executor import Behaviour, SimClock, SimulatedLRCExecutor
from chaos.parallel import InterleavedCoordinator, ParallelRunConfig
from chaos.release import PROFILES, SKA_LOW_32_5_0
from chaos.release.mapping import STATUSES, mapping_markdown, mapping_rows
from chaos.scenarios.sweeps import run_interleaved_sweep, run_parameter_sweep
from chaos.session import ObservationSession, SessionConfig, SessionFault, TimedEvent

ROOT = Path(__file__).resolve().parents[1]
PINNED = SKA_LOW_32_5_0.key


def run(**kwargs):
    return ObservationSession(SessionConfig(**kwargs)).run()


def tmc_path(report):
    return [t["to"] for t in report["transitions"] if t["component"] == "TMC"]


def command(report, component, name):
    return next(c for c in report["commands"] if c["component"] == component and c["command"] == name)


# ---------------------------------------------------------------- presets
V08 = json.loads((ROOT / "config" / "v08_scenarios.json").read_text())


@pytest.mark.parametrize("preset", V08, ids=[p["name"] for p in V08])
def test_every_v08_preset_meets_its_expectations(preset):
    if preset["mode"] == "interleaved":
        report = InterleavedCoordinator(ParallelRunConfig.from_dict(preset["parallel"])).run()
    else:
        report = ObservationSession(SessionConfig.from_dict(preset["session"])).run()
    assert report["passed"], [c for c in report["checks"] if not c["passed"]]
    json.dumps(report)


# ---------------------------------------------------------------- release profile
def test_default_profile_is_simplified_and_unknown_profile_rejected():
    assert SessionConfig().release_profile == "simplified"
    assert set(PROFILES) == {"simplified", PINNED, "adr-obsstate"}
    with pytest.raises(ValueError):
        SessionConfig(release_profile="ska-low-99").validate()


def test_pinned_profile_command_ids_and_immediate_returns():
    report = run(release_profile=PINNED, abort="after")
    assign = command(report, "CSP", "AssignResources")
    stamp, seq, name = assign["command_id"].split("_")
    assert float(stamp) >= 1_800_000_000 and seq.isdigit() and name == "AssignResources"
    assert assign["immediate_return"] == ["QUEUED", assign["command_id"]]
    assert assign["result_code"] == "OK"
    assert command(report, "CSP", "Abort")["immediate_return"][0] == "STARTED"


def test_pinned_state_gate_is_not_allowed_at_execution_without_transitional_state():
    report = run(release_profile=PINNED, run_through="Configure", dev_states={"CSP": "OFF"})
    rec = command(report, "CSP", "AssignResources")
    assert rec["immediate_return"][0] == "QUEUED"
    assert rec["state"] == "REJECTED" and rec["result_code"] == "NOT_ALLOWED"
    assert "RESOURCING" not in [t["to"] for t in report["transitions"] if t["component"] == "CSP"]
    simplified = run(run_through="Configure", dev_states={"CSP": "OFF"})
    assert command(simplified, "CSP", "AssignResources")["immediate_return"][0] == "REJECTED"


def test_pinned_alarm_devstate_accepts_commands():
    assert run(release_profile=PINNED, run_through="Configure", dev_states={"CSP": "ALARM"})["final_states"]["TMC"] == "READY"
    assert run(run_through="Configure", dev_states={"CSP": "ALARM"})["final_states"]["TMC"] == "FAULT"


def test_pinned_end_from_idle_and_release_from_empty():
    for profile, expected in (("simplified", False), (PINNED, True)):
        session = ObservationSession(SessionConfig(release_profile=profile, run_through="AssignResources"))
        session.run()
        assert session.execute_lifecycle("End") is expected      # End allowed from IDLE only when pinned
    session = ObservationSession(SessionConfig(release_profile=PINNED, run_through="AssignResources"))
    session.run()
    assert session.execute_lifecycle("ReleaseAllResources") and session.states["TMC"] == "EMPTY"
    assert session.execute_lifecycle("ReleaseAllResources")       # EMPTY → EMPTY allowed when pinned


def test_pinned_obsreset_mixed_leaves_is_a_failed_recovery_with_finding():
    report = run(release_profile=PINNED, run_through="AssignResources", recovery="obsreset",
                 faults=[SessionFault("CSP", "AssignResources", "fail")])
    assert report["final_states"]["CSP"] == "EMPTY" and report["final_states"]["SDP"] == "IDLE"
    assert report["metrics"]["recovery_status"] == "failed"
    assert any("ObsReset left leaves inconsistent" in f for f in report["findings"])


def test_pinned_obsreset_all_unresourced_returns_to_empty():
    report = run(release_profile=PINNED, run_through="AssignResources", recovery="obsreset",
                 faults=[SessionFault("CSP", "AssignResources", "fail"), SessionFault("SDP", "AssignResources", "fail")])
    assert report["final_states"]["TMC"] == "EMPTY" and report["metrics"]["recovery_status"] == "recovered"


def test_executor_not_allowed_and_result_codes():
    ex = SimulatedLRCExecutor(SimClock(100), id_style="tango")
    na = ex.submit("CSP", "Configure", Behaviour("not_allowed", reason="nope"))
    ok = ex.submit("SDP", "Configure", Behaviour("success"))
    ex.tick()
    assert (na.state, na.result_code, na.message) == ("REJECTED", "NOT_ALLOWED", "nope")
    assert ok.result_code == "OK"
    assert ex.check_status("missing")["status"] == "NOT_FOUND"
    with pytest.raises(ValueError):
        SimulatedLRCExecutor(SimClock(100), id_style="uuid")


def test_interleaved_run_requires_single_profile():
    with pytest.raises(ValueError):
        ParallelRunConfig([SessionConfig(subarray_id="a"), SessionConfig(subarray_id="b", release_profile=PINNED)]).validate()


# ---------------------------------------------------------------- timed events
def test_abort_event_mid_scan():
    report = run(scan_duration_polls=8, events=[TimedEvent(6, "abort")])
    assert tmc_path(report)[-3:] == ["SCANNING", "ABORTING", "ABORTED"]
    abort_at = next(e["sim_time_ms"] for e in report["timeline"] if e["kind"] == "EVENT")
    assert abort_at == 600
    assert any(e["message"] == "Abort requested during scan" for e in report["timeline"])


def test_abort_event_interrupts_in_flight_command():
    report = run(run_through="Configure", timeout_polls=6, events=[TimedEvent(2, "abort")],
                 faults=[SessionFault("CSP", "Configure", "delayed", delay_polls=5)])
    assert command(report, "CSP", "Configure")["state"] == "ABORTED"
    assert report["final_states"]["TMC"] == "ABORTED"


def test_comm_loss_makes_polls_unreachable_and_restore_recovers():
    lost = run(run_through="Configure", timeout_polls=3, events=[TimedEvent(1, "comm_loss", "CSP")])
    assert any("ConnectionFailed (communication lost)" in e["message"] for e in lost["timeline"])
    assert lost["final_states"]["TMC"] == "FAULT"
    restored = run(run_through="Configure", timeout_polls=4, events=[TimedEvent(1, "comm_loss", "CSP"),
                                                                     TimedEvent(3, "comm_restore", "CSP")])
    assert restored["final_states"]["TMC"] == "READY"


def test_comm_loss_before_submission_is_communication_failed():
    report = run(run_through="Configure", events=[TimedEvent(0, "comm_loss", "SDP")])
    sdp = next(b for b in report["branches"] if b["component"] == "SDP")
    assert sdp["status"] == "COMMUNICATION_FAILED"


def test_leaf_fault_is_aggregated_by_tmc_and_beats_same_tick_completion():
    sweep = run_parameter_sweep(SessionConfig(scan_duration_polls=6, events=[TimedEvent(1, "leaf_fault", "SDP")]),
                                {"events.0.at_poll": [0, 1, 2, 3, 5, 20]})
    assert [r["tmc_final"] for r in sweep["results"]] == ["FAULT"] * 5 + ["SCANNING"]
    stuck = run(scan_duration_polls=4, tmc_failure_policy="STUCK", events=[TimedEvent(4, "leaf_fault", "SDP")])
    assert stuck["final_states"]["TMC"] == "SCANNING"
    assert any("went FAULT spontaneously" in f for f in stuck["findings"])


def test_admin_and_dev_state_events_gate_later_commands():
    off = run(run_through="Configure", mccs_mode="subarray", events=[TimedEvent(1, "admin_mode", "MCCS", "OFFLINE")])
    assert next(b for b in off["branches"] if b["component"] == "MCCS" and b["command"] == "Configure")["status"] == "REJECTED"
    dev = run(run_through="Configure", events=[TimedEvent(1, "dev_state", "SDP", "OFF")])
    assert dev["final_states"]["TMC"] == "FAULT"


def test_unfired_events_are_reported():
    report = run(run_through="AssignResources", events=[TimedEvent(50, "abort")])
    assert report["metrics"]["timed_events_fired"] == 0 and report["metrics"]["timed_events_pending"] == 1
    assert report["final_states"]["TMC"] == "IDLE"


@pytest.mark.parametrize("event", [
    TimedEvent(-1, "abort"), TimedEvent(1, "explode"), TimedEvent(1, "comm_loss", None),
    TimedEvent(1, "comm_loss", "TMC"), TimedEvent(1, "admin_mode", "CSP", "SLEEPY"),
    TimedEvent(1, "dev_state", "CSP", None),
])
def test_invalid_events_rejected(event):
    with pytest.raises(ValueError):
        SessionConfig(events=[event]).validate()


def test_leaf_fault_on_mccs_requires_subarray_mode():
    with pytest.raises(ValueError):
        SessionConfig(events=[TimedEvent(1, "leaf_fault", "MCCS")]).validate()
    SessionConfig(mccs_mode="subarray", events=[TimedEvent(1, "leaf_fault", "MCCS")]).validate()


# ---------------------------------------------------------------- interleaved sweeps
def _v07_parallel(fragment):
    presets = json.loads((ROOT / "config" / "v07_scenarios.json").read_text())
    return ParallelRunConfig.from_dict(next(p for p in presets if fragment in p["name"])["parallel"])


def test_interleaved_sweep_finds_race_window():
    sweep = run_interleaved_sweep(_v07_parallel("subarray-01 wins"), {"subarrays.0.start_after_polls": [0, 1, 2]})
    assert [r["TMC[subarray-01]"] for r in sweep["results"]] == ["SCANNING", "FAULT", "FAULT"]
    b = sweep["boundaries"][0]
    assert (b["from_value"], b["to_value"]) == (0, 1)
    assert b["outcome_from"] == "subarray-01=SCANNING, subarray-02=FAULT"


def test_interleaved_sweep_nested_fault_path_and_top_level():
    sweep = run_interleaved_sweep(_v07_parallel("still configuring"),
                                  {"subarrays.1.faults.0.delay_polls": [2, 6], "timeout_polls": [5, 8]})
    finals = {(r["subarrays.1.faults.0.delay_polls"], r["timeout_polls"]): r["TMC[subarray-02]"] for r in sweep["results"]}
    assert finals == {(2, 5): "READY", (2, 8): "READY", (6, 5): "FAULT", (6, 8): "READY"}


@pytest.mark.parametrize("params", [
    {"subarrays.5.start_after_polls": [1]}, {"subarrays": [[]]}, {"subarrays.0": [{}]},
    {"subarrays.0.nonsense": [1]},
])
def test_interleaved_sweep_rejects_bad_paths(params):
    with pytest.raises(ValueError):
        run_interleaved_sweep(_v07_parallel("subarray-01 wins"), params)


def test_session_sweep_over_event_and_profile():
    sweep = run_parameter_sweep(SessionConfig(run_through="AssignResources", recovery="obsreset",
                                              faults=[SessionFault("CSP", "AssignResources", "reject"),
                                                      SessionFault("SDP", "AssignResources", "fail")]),
                                {"release_profile": ["simplified", PINNED]})
    # simplified: SDP resets to IDLE but CSP (never resourced) stays EMPTY → failed;
    # pinned: unresourced SDP resets to EMPTY, matching CSP → TMC EMPTY, recovered.
    assert [r["recovery_status"] for r in sweep["results"]] == ["failed", "recovered"]


# ---------------------------------------------------------------- mapping
def test_mapping_rows_are_well_formed_and_doc_in_sync():
    rows = mapping_rows()
    assert rows and all(r["status"] in STATUSES and r["source"] for r in rows)
    doc = ROOT / "docs" / "release_mapping_ska-low-32.5.0.md"
    assert doc.read_text(encoding="utf-8") == mapping_markdown(), \
        "Regenerate: python -c 'from chaos.release.mapping import mapping_markdown; print(mapping_markdown(), end=\"\")'"


# ---------------------------------------------------------------- BADGER-derived TMC behaviour (pinned)
def test_tmc_lrc_results_command_completed_and_stuck_has_no_result():
    ok = run(release_profile=PINNED, abort="after")
    assert all(c["result"] == [0, "Command Completed"] for c in ok["tmc_commands"])
    assert [c["command"] for c in ok["tmc_commands"]] == ["AssignResources", "Configure", "Scan", "Abort"]
    assert ok["tmc_commands"][-1]["immediate_return"][0] == "STARTED"
    stuck = run(release_profile=PINNED, run_through="Configure", tmc_failure_policy="STUCK",
                faults=[SessionFault("CSP", "Configure", "fail")])
    assert stuck["tmc_commands"][-1]["status"] == "IN_PROGRESS" and stuck["tmc_commands"][-1]["result"] is None
    failed = run(release_profile=PINNED, run_through="Configure", faults=[SessionFault("CSP", "Configure", "fail")])
    assert failed["tmc_commands"][-1]["result"][0] == 3   # ResultCode.FAILED


def test_scan_auto_ends_only_under_pinned_profile():
    pinned = run(release_profile=PINNED, run_through="EndScan", scan_duration_polls=3)
    assert tmc_path(pinned)[-2:] == ["SCANNING", "READY"]
    assert "EndScan" not in [c["command"] for c in pinned["tmc_commands"]]
    simplified = run(run_through="EndScan", scan_duration_polls=3)
    assert "EndScan" in [c["command"] for c in simplified["tmc_commands"]]


def test_observing_subsystems_and_validation():
    report = run(release_profile=PINNED, mccs_mode="subarray", observing_subsystems=["MCCS"], run_through="Scan")
    assert (report["final_states"]["CSP"], report["final_states"]["SDP"], report["final_states"]["MCCS"]) == \
        ("IDLE", "IDLE", "SCANNING")
    assert report["passed"]
    with pytest.raises(ValueError):
        SessionConfig(observing_subsystems=["MCCS"]).validate()     # MCCS not a branch in prerequisite mode
    with pytest.raises(ValueError):
        SessionConfig(observing_subsystems=[]).validate()


def test_shared_station_pinned_vs_exclusive_simplified():
    def pair(profile):
        mk = lambda sid: SessionConfig(subarray_id=sid, release_profile=profile, mccs_mode="subarray",  # noqa: E731
                                       mccs_stations=[1], mccs_beams=[1], run_through="AssignResources")
        return InterleavedCoordinator(ParallelRunConfig([mk("subarray-01"), mk("subarray-02")])).run()
    pinned, simplified = pair(PINNED), pair("simplified")
    assert {s["final_states"]["TMC"] for s in pinned["subarrays"].values()} == {"IDLE"}
    assert pinned["mccs_pool"]["shared_stations"] == {1: ["subarray-02"]}
    assert simplified["subarrays"]["subarray-02"]["final_states"]["TMC"] == "FAULT"


def test_abort_timeout_budget_is_separate():
    slow_abort = [SessionFault("SDP", "Abort", "delayed", delay_polls=3)]
    assert run(abort="after", timeout_polls=5, abort_timeout_polls=2, faults=slow_abort)["final_states"]["TMC"] == "FAULT"
    assert run(abort="after", timeout_polls=5, faults=slow_abort)["final_states"]["TMC"] == "ABORTED"


def test_pinned_payload_rules():
    bad_iface = run(release_profile=PINNED, run_through="Configure", payload_validation=True,
                    payload_overrides={"Configure": {"interface": "https://schema.skao.int/ska-mid-tmc-configure/4.0"}})
    assert bad_iface["final_states"]["TMC"] == "IDLE"
    assert bad_iface["tmc_commands"][-1]["immediate_return"][0] == "REJECTED"
    assert not [b for b in bad_iface["branches"] if b["command"] == "Configure"]   # never fanned out
    firmware = run(release_profile=PINNED, run_through="Configure", payload_validation=True,
                   payload_overrides={"Configure": {"csp": {"lowcbf": {"vis": {"fsp": {"firmware": "i_am_not_a_version"}}}}}})
    assert firmware["final_states"]["CSP"] == "FAULT"
    clean = run(release_profile=PINNED, run_through="Scan", payload_validation=True, mccs_mode="subarray")
    assert clean["final_states"]["TMC"] == "SCANNING" and clean["payloads"]["violations"] == []
    # the simplified receive-address rule does not exist in the pinned payload set
    recv = run(release_profile=PINNED, run_through="Configure", payload_validation=True,
               payload_overrides={"Configure": {"csp": {"receive_addresses": []}}})
    assert recv["final_states"]["TMC"] == "READY"


def test_profile_lists_device_fqdns_for_future_adapter():
    assert SKA_LOW_32_5_0.device_fqdns["TMC subarray node"] == "low-tmc/subarray/{NN}"
