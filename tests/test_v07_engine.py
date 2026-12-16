"""v0.7 tests: step-wise engine, lifecycle commands, payloads, interleaving, scoring,
sweeps, scenario library and preset regression across every preset file."""
import json
from pathlib import Path

import pytest

from chaos.multi_subarray import MultiSubarrayConfig, MultiSubarrayCoordinator
from chaos.parallel import InterleavedCoordinator, ParallelRunConfig
from chaos.scenarios import ScenarioRepository, resilience_score, run_parameter_sweep
from chaos.session import ObservationSession, SessionConfig, SessionFault
from chaos.session.payloads import effective_payloads, first_violation

ROOT = Path(__file__).resolve().parents[1]


def run(**kwargs):
    return ObservationSession(SessionConfig(**kwargs)).run()


def tmc_path(report):
    return [t["to"] for t in report["transitions"] if t["component"] == "TMC"]


def strip(timeline):
    return [(e["sim_time_ms"], e["subarray_id"], e["kind"], e["component"], e["message"]) for e in timeline]


# ---------------------------------------------------------------- preset regression
def _load_presets():
    out = []
    for filename in ("session_scenarios.json", "v06_scenarios.json", "v07_scenarios.json"):
        for preset in json.loads((ROOT / "config" / filename).read_text()):
            out.append(pytest.param(preset, id=f"{filename}::{preset['name']}"))
    return out


@pytest.mark.parametrize("preset", _load_presets())
def test_every_preset_in_every_file_meets_its_expectations(preset):
    mode = preset.get("mode")
    if mode == "interleaved":
        report = InterleavedCoordinator(ParallelRunConfig.from_dict(preset["parallel"])).run()
    elif mode == "parallel":
        report = MultiSubarrayCoordinator(MultiSubarrayConfig.from_dict(preset["multi"])).run()
    else:
        report = ObservationSession(SessionConfig.from_dict(preset.get("session", preset))).run()
    assert report["passed"], [c for c in report["checks"] if not c["passed"]]
    assert 0 <= report["resilience"]["score"] <= 100
    json.dumps(report)


# ---------------------------------------------------------------- step-wise engine
def test_steps_generator_matches_run():
    cfg = dict(abort="after", recovery="restart", faults=[SessionFault("CSP", "Abort", "delayed", delay_polls=5)])
    standalone = run(**cfg)
    session = ObservationSession(SessionConfig(**cfg))
    yields = 0
    gen = session.steps()
    while True:
        try:
            next(gen)
        except StopIteration as stop:
            stepped = stop.value
            break
        yields += 1
        session.executor.tick()
    assert strip(stepped["timeline"]) == strip(standalone["timeline"])
    assert yields == session.clock.ticks and session.report is stepped


def test_start_offset_and_scan_duration_advance_the_clock():
    base = run(run_through="Scan")
    delayed = run(run_through="Scan", start_after_polls=2, scan_duration_polls=4)
    assert delayed["metrics"]["simulated_duration_ms"] - base["metrics"]["simulated_duration_ms"] == 6 * 100


# ---------------------------------------------------------------- lifecycle
def test_full_lifecycle_uses_ska_tango_base_style_states():
    report = run(run_through="ReleaseAllResources", mccs_mode="subarray")
    assert tmc_path(report) == ["RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING",
                                "READY", "IDLE", "RESOURCING", "EMPTY"]
    assert report["completed_stages"] == ["AssignResources", "Configure", "Scan", "EndScan", "End",
                                          "ReleaseAllResources"]
    assert report["mccs_details"]["allocated"] is None
    assert not {"ENDING", "ENDING_SCAN", "RELEASING"} & {t["to"] for t in report["transitions"]}


def test_obsreset_rejected_at_tmc_outside_aborted_or_fault():
    session = ObservationSession(SessionConfig(run_through="Configure"))
    session.run()
    assert session.execute_lifecycle("ObsReset") is False
    assert session.states["TMC"] == "READY"


def test_obsreset_cannot_recover_failure_during_assign_resources():
    report = run(run_through="AssignResources", recovery="obsreset",
                 faults=[SessionFault("CSP", "AssignResources", "reject")])
    assert report["metrics"]["recovery_status"] == "failed"
    assert report["final_states"]["TMC"] == "FAULT"


def test_obsreset_clears_device_fault_so_leaf_accepts_commands_again():
    session = ObservationSession(SessionConfig(run_through="Configure", recovery="obsreset",
                                               faults=[SessionFault("CSP", "Configure", "fail", clears_after_attempts=1)]))
    session.run()
    assert session.states["TMC"] == "IDLE"
    assert session.dev_states["CSP"].value == "ON"
    ok, _ = session._drive(session._run_stage("Configure", None))
    assert ok and session.states["TMC"] == "READY"


def test_obsreset_aborts_hung_in_flight_lrc():
    report = run(run_through="EndScan", recovery="obsreset", faults=[SessionFault("CSP", "EndScan", "hang")])
    endscan = next(c for c in report["commands"] if c["component"] == "CSP" and c["command"] == "EndScan")
    assert endscan["state"] == "ABORTED"
    assert report["final_states"]["TMC"] == "IDLE"


# ---------------------------------------------------------------- payloads
def test_receive_addresses_empty_fails_csp_configure_with_realistic_message():
    report = run(run_through="Configure", payload_validation=True,
                 payload_overrides={"Configure": {"csp": {"receive_addresses": []}}})
    csp = next(c for c in report["commands"] if c["component"] == "CSP" and c["command"] == "Configure")
    assert csp["state"] == "FAILED" and "Receive addresses is empty" in csp["message"]
    assert report["final_states"]["SDP"] == "READY"
    assert any(e["kind"] == "PAYLOAD" for e in report["timeline"])
    assert report["payloads"]["violations"][0]["component"] == "CSP"


def test_payload_reject_outcome_and_leaf_node_mapping():
    report = run(run_through="Configure", payload_validation=True, mccs_mode="subarray", leaf_node_fanout=True,
                 payload_overrides={"Configure": {"sdp": {"scan_type": ""}}})
    sdp = next(b for b in report["branches"] if b["component"] == "SDP_LEAF" and b["command"] == "Configure")
    assert sdp["status"] == "REJECTED"


def test_payload_overrides_ignored_when_validation_off():
    report = run(run_through="Configure", payload_overrides={"Configure": {"csp": {"receive_addresses": []}}})
    assert report["final_states"]["TMC"] == "READY"
    assert report["payloads"] == {"validation": False}


def test_injected_fault_takes_precedence_over_payload_rule():
    report = run(run_through="Configure", payload_validation=True,
                 payload_overrides={"Configure": {"csp": {"receive_addresses": []}}},
                 faults=[SessionFault("CSP", "Configure", "unavailable")])
    csp = next(b for b in report["branches"] if b["component"] == "CSP" and b["command"] == "Configure")
    assert csp["status"] == "COMMUNICATION_FAILED"


def test_default_payloads_are_valid_and_unknown_override_rejected():
    payloads = effective_payloads({})
    assert all(first_violation(cmd, comp, payloads) is None
               for cmd in payloads for comp in ("CSP", "SDP", "MCCS"))
    with pytest.raises(ValueError):
        SessionConfig(payload_overrides={"Abort": {}}).validate()


# ---------------------------------------------------------------- interleaving
def _preset(name_fragment):
    presets = json.loads((ROOT / "config" / "v07_scenarios.json").read_text())
    return next(p for p in presets if name_fragment in p["name"])


def test_abort_lands_inside_peer_configure_on_the_shared_clock():
    report = InterleavedCoordinator(ParallelRunConfig.from_dict(_preset("while subarray-02 is still configuring")["parallel"])).run()
    tl = report["timeline"]
    submit = next(i for i, e in enumerate(tl) if e["subarray_id"] == "subarray-02"
                  and e["component"] == "CSP" and e["message"] == "Configure submitted")
    done = next(i for i, e in enumerate(tl) if e["subarray_id"] == "subarray-02"
                and e["component"] == "CSP" and e["kind"] == "TRANSITION" and e["message"].endswith("READY"))
    aborting = next(i for i, e in enumerate(tl) if e["subarray_id"] == "subarray-01"
                    and e["component"] == "TMC" and e["message"].endswith("ABORTING"))
    assert submit < aborting < done
    assert [e["global_seq"] for e in tl] == list(range(1, len(tl) + 1))


def test_race_winner_is_decided_by_start_offset():
    report = InterleavedCoordinator(ParallelRunConfig.from_dict(_preset("race reversed")["parallel"])).run()
    assert any("already allocated to subarray-02" in e["message"] for e in report["timeline"])
    assert report["mccs_pool"]["allocated_stations"][2] == "subarray-02"


def test_hung_lrc_in_one_subarray_survives_peer_abort():
    report = InterleavedCoordinator(ParallelRunConfig.from_dict(_preset("hung LRC in subarray-01")["parallel"])).run()
    hung = next(c for c in report["subarrays"]["subarray-01"]["commands"] if c["command"] == "Configure"
                and c["component"] == "CSP")
    assert hung["state"] == "IN_PROGRESS"
    assert next(c for c in report["checks"] if c["name"].startswith("No subarray aborted"))["passed"]


def test_interleaved_run_is_deterministic_and_timeout_override_applies():
    cfg = _preset("Abort subarray-01 while")["parallel"]
    a = InterleavedCoordinator(ParallelRunConfig.from_dict(cfg)).run()
    b = InterleavedCoordinator(ParallelRunConfig.from_dict(cfg)).run()
    assert strip(a["timeline"]) == strip(b["timeline"])
    tight = InterleavedCoordinator(ParallelRunConfig.from_dict({**cfg, "timeout_polls": 2})).run()
    assert tight["subarrays"]["subarray-02"]["final_states"]["TMC"] == "FAULT"


# ---------------------------------------------------------------- scoring
def test_score_separates_resilience_from_expectation():
    nominal = run(abort="after")
    stuck = run(run_through="Configure", tmc_failure_policy="STUCK", faults=[SessionFault("CSP", "Configure", "fail")],
                expected_tmc_final="CONFIGURING")
    fault = run(run_through="Configure", faults=[SessionFault("CSP", "Configure", "fail")])
    assert nominal["resilience"]["score"] == 100
    assert stuck["passed"] and stuck["resilience"]["expectation_met"]
    assert stuck["resilience"]["score"] < fault["resilience"]["score"] < nominal["resilience"]["score"]
    assert set(nominal["resilience"]["components"]) == {"outcome", "recovery", "consistency", "hygiene"}


def test_multi_subarray_score_and_legacy_fallback():
    report = InterleavedCoordinator(ParallelRunConfig.from_dict(_preset("subarray-01 wins")["parallel"])).run()
    per = report["resilience"]["per_subarray"]
    assert set(per) == {"subarray-01", "subarray-02"}
    assert report["resilience"]["min_score"] == min(p["score"] for p in per.values())
    legacy = resilience_score({"passed": True, "checks": [{"passed": True}, {"passed": False}]})
    assert legacy["score"] == 50 and "check pass rate" in legacy["method"]


# ---------------------------------------------------------------- sweeps
def test_sweep_over_fault_field_finds_timeout_boundary():
    base = SessionConfig(run_through="Configure", timeout_polls=3,
                         faults=[SessionFault("CSP", "Configure", "delayed", delay_polls=1)])
    sweep = run_parameter_sweep(base, {"faults.0.delay_polls": [1, 2, 3, 4, 5]})
    assert [r["tmc_final"] for r in sweep["results"]] == ["READY", "READY", "READY", "FAULT", "FAULT"]
    assert sweep["boundaries"] == [{"parameter": "faults.0.delay_polls", "from_value": 3, "to_value": 4,
                                    "tmc_final_from": "READY", "tmc_final_to": "FAULT"}]
    assert sweep["summary"]["tmc_final_counts"] == {"READY": 3, "FAULT": 2}


def test_sweep_cartesian_product_and_payload_path():
    base = SessionConfig(run_through="Configure", payload_validation=True)
    sweep = run_parameter_sweep(base, {
        "payload_overrides.Configure.csp.receive_addresses": [["a:1"], []],
        "tmc_failure_policy": ["FAULT", "STUCK"]})
    finals = {(tuple(r["payload_overrides.Configure.csp.receive_addresses"]), r["tmc_failure_policy"]): r["tmc_final"]
              for r in sweep["results"]}
    assert finals == {(("a:1",), "FAULT"): "READY", (("a:1",), "STUCK"): "READY",
                      ((), "FAULT"): "FAULT", ((), "STUCK"): "CONFIGURING"}


@pytest.mark.parametrize("params", [
    {"faults.3.delay_polls": [1]}, {"nonsense": [1]}, {"faults": [[]]}, {"timeout_polls": []},
])
def test_sweep_rejects_bad_parameters(params):
    with pytest.raises(ValueError):
        run_parameter_sweep(SessionConfig(faults=[SessionFault()]), params)


def test_sweep_limit_and_invalid_values_reported_per_row():
    with pytest.raises(ValueError):
        run_parameter_sweep(SessionConfig(), {"timeout_polls": list(range(1, 30)), "max_retries": list(range(30))})
    sweep = run_parameter_sweep(SessionConfig(), {"timeout_polls": [0, 2]})
    assert sweep["results"][0]["error"] and not sweep["passed"]
    assert sweep["results"][1]["tmc_final"] == "SCANNING"


# ---------------------------------------------------------------- scenario library
def test_repository_session_and_parallel_round_trip_and_delete(tmp_path):
    repo = ScenarioRepository(tmp_path / "lib.json")
    repo.save("one", {"run_through": "Configure"})
    repo.save("two", _preset("subarray-01 wins")["parallel"], kind="parallel")
    assert repo.names() == ["one", "two"] and repo.names("parallel") == ["two"]
    assert repo.load("one").run_through == "Configure"
    assert len(repo.load_parallel("two").subarrays) == 2
    with pytest.raises(ValueError):
        repo.load("two")
    repo.delete("one")
    assert repo.names() == ["two"]
    with pytest.raises(KeyError):
        repo.delete("one")


def test_repository_rejects_invalid_and_reads_legacy_entries(tmp_path):
    path = tmp_path / "lib.json"
    path.write_text(json.dumps({"old": {"name": "old", "config": {"run_through": "Scan"}}}))
    repo = ScenarioRepository(path)
    assert repo.load("old").run_through == "Scan"
    with pytest.raises(ValueError):
        repo.save("bad", {"run_through": "Explode"})
    with pytest.raises(ValueError):
        repo.save("bad", {"subarrays": []}, kind="parallel")
    assert repo.names() == ["old"]
