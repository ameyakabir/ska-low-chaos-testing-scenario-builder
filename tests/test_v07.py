import json
from pathlib import Path

import pytest

from chaos.session import ObservationSession, SessionConfig, SessionFault
from chaos.session.lifecycle import LifecycleSimulator
from chaos.multi_subarray import MultiSubarrayConfig, MultiSubarrayCoordinator
from chaos.parallel import InterleavedCoordinator, ParallelRunConfig
from chaos.scenarios import ScenarioRepository, resilience_score, run_parameter_sweep

ROOT=Path(__file__).resolve().parents[1]


def test_interleaved_runner_uses_shared_ticks_and_isolates_subarrays():
    a=SessionConfig(subarray_id="sa-01",mccs_mode="subarray",mccs_stations=[1,2],mccs_beams=[1])
    b=SessionConfig(subarray_id="sa-02",mccs_mode="subarray",mccs_stations=[3,4],mccs_beams=[2])
    report=InterleavedCoordinator(ParallelRunConfig([a,b])).run()
    polls=[e for e in report["timeline"] if e["kind"]=="POLL"]
    assert report["metrics"]["ticks"] >= 1
    assert len({e["global_tick"] for e in polls}) >= 1
    assert report["subarrays"]["sa-01"]["final_states"]["TMC"]=="SCANNING"
    assert report["subarrays"]["sa-02"]["final_states"]["TMC"]=="SCANNING"


def test_interleaved_mccs_race_is_deterministic():
    a=SessionConfig(subarray_id="sa-01",run_through="AssignResources",mccs_mode="subarray",mccs_stations=[1],mccs_beams=[1])
    b=SessionConfig(subarray_id="sa-02",run_through="AssignResources",mccs_mode="subarray",mccs_stations=[1],mccs_beams=[1])
    report=InterleavedCoordinator(ParallelRunConfig([a,b])).run()
    assert report["subarrays"]["sa-01"]["final_states"]["TMC"]=="IDLE"
    assert report["subarrays"]["sa-02"]["final_states"]["TMC"]=="FAULT"
    assert any("already allocated" in str(e) for e in report["timeline"])


@pytest.mark.parametrize("command,start,target",[("ObsReset","ABORTED","IDLE"),("End","READY","IDLE"),("EndScan","SCANNING","READY"),("ReleaseAllResources","IDLE","EMPTY")])
def test_lifecycle_commands(command,start,target):
    sim=LifecycleSimulator(states={k:start for k in ("TMC","CSP","SDP","MCCS")},resources_allocated=True)
    result=sim.execute(command)
    assert result["passed"]
    assert set(result["after"].values())=={target}


def test_lifecycle_rejects_wrong_state():
    sim=LifecycleSimulator()
    assert not sim.execute("End")["accepted"]


def test_session_obsreset_recovery_strategy():
    cfg=SessionConfig(run_through="Configure",recovery="obsreset",faults=[SessionFault(target="CSP",command="Configure",outcome="fail")])
    session=ObservationSession(cfg); session.run()
    assert session.states["TMC"]=="IDLE"


def test_custom_scenario_save_load(tmp_path):
    repo=ScenarioRepository(tmp_path/"custom.json")
    cfg=SessionConfig(name="saved",run_through="Configure")
    repo.save("saved",{**cfg.__dict__,"faults":[]})
    assert repo.load("saved").run_through=="Configure"


def test_parameter_sweep_and_score():
    cfg=SessionConfig(run_through="Configure",faults=[SessionFault(target="CSP",command="Configure",outcome="delayed",delay_polls=3)])
    sweep=run_parameter_sweep(cfg,{"timeout_polls":[1,3]})
    assert sweep["count"]==2
    report=ObservationSession(cfg).run(); score=resilience_score(report)
    assert 0 <= score["score"] <= 100
    assert score["method"]


def test_all_v05_and_v06_presets_declared_expectations_pass():
    for filename in ("config/session_scenarios.json","config/v06_scenarios.json"):
        presets=json.loads((ROOT/filename).read_text())
        for preset in presets:
            config=preset.get("config",preset)
            if "subarrays" in config:
                report=MultiSubarrayCoordinator(MultiSubarrayConfig.from_dict(config)).run()
            else:
                report=ObservationSession(SessionConfig.from_dict(config)).run()
            assert report["passed"], preset.get("name")


def test_v02_generic_scenario_library_loads():
    presets=json.loads((ROOT/"config/scenarios.json").read_text())
    assert len(presets)==4
    assert all(p.get("scenario_id") and p.get("operation") for p in presets)


def test_lifecycle_sequence_on_observation_session():
    session=ObservationSession(SessionConfig(run_through="Scan",mccs_mode="subarray"))
    session.run()
    assert session.execute_lifecycle("EndScan")
    assert session.states["TMC"]=="READY"
    assert session.execute_lifecycle("End")
    assert session.states["TMC"]=="IDLE"
    assert session.execute_lifecycle("ReleaseAllResources")
    assert session.states["TMC"]=="EMPTY"
    assert session.mccs_subarray.allocation is None


def test_abort_one_subarray_while_peer_configures():
    slow=SessionConfig(subarray_id="sa-abort",run_through="Configure",abort="during",abort_after_polls=1,
        faults=[SessionFault(target="CSP",command="Configure",outcome="delayed",delay_polls=4)])
    peer=SessionConfig(subarray_id="sa-peer",run_through="Configure")
    report=InterleavedCoordinator(ParallelRunConfig([slow,peer])).run()
    assert report["subarrays"]["sa-abort"]["final_states"]["TMC"]=="ABORTED"
    assert report["subarrays"]["sa-peer"]["final_states"]["TMC"]=="READY"
    assert any(e["subarray_id"]=="sa-peer" and e["kind"]=="POLL" for e in report["timeline"])
    assert any(e["subarray_id"]=="sa-abort" and e["message"]=="Abort requested during Configure" for e in report["timeline"])


def test_hung_shared_executor_command_times_out_without_blocking_peer():
    hanging=SessionConfig(subarray_id="sa-hang",run_through="Configure",
        faults=[SessionFault(target="CSP",command="Configure",outcome="hang")])
    peer=SessionConfig(subarray_id="sa-ok",run_through="Configure")
    report=InterleavedCoordinator(ParallelRunConfig([hanging,peer],timeout_polls=2)).run()
    assert report["subarrays"]["sa-hang"]["final_states"]["TMC"]=="FAULT"
    assert report["subarrays"]["sa-ok"]["final_states"]["TMC"]=="READY"
    assert any("timed out" in finding for finding in report["subarrays"]["sa-hang"]["findings"])
