import json
from pathlib import Path
import pytest

from chaos.session import ObservationSession, SessionConfig, SessionFault
from chaos.multi_subarray import MultiSubarrayConfig, MultiSubarrayCoordinator
from chaos.subsystems import AdminMode, DevState, MCCSResourceConflictError
from chaos.subsystems.mccs import MCCSResourcePool

V06_PRESETS = json.loads((Path(__file__).parent.parent / "config" / "v06_scenarios.json").read_text())


@pytest.mark.parametrize("preset", V06_PRESETS, ids=[p["name"] for p in V06_PRESETS])
def test_every_v06_preset_passes(preset):
    if preset["mode"] == "single_mccs":
        res = ObservationSession(SessionConfig.from_dict(preset["session"])).run()
    else:
        res = MultiSubarrayCoordinator(MultiSubarrayConfig.from_dict(preset["multi"])).run()
    assert res["passed"], [c for c in res["checks"] if not c["passed"]]
    json.dumps(res)


def test_mccs_full_subarray_lifecycle_and_resource_release_on_restart():
    cfg = SessionConfig(
        subarray_id="subarray-01",
        run_through="Configure",
        abort="none",
        mccs_mode="subarray",
        mccs_stations=[1, 2, 3],
        mccs_beams=[1, 2],
        tmc_failure_policy="FAULT",
        recovery="restart",
        faults=[SessionFault("MCCS", "Configure", "fail")],
        expected_tmc_final="EMPTY",
        expected_recovered=True,
    )
    res = ObservationSession(cfg).run()
    assert res["passed"]
    assert res["final_states"] == {"TMC": "EMPTY", "CSP": "EMPTY", "SDP": "EMPTY", "MCCS": "EMPTY"}
    assert res["mccs_details"]["allocated"] is None


def test_mccs_admin_mode_offline_rejects_assign_resources():
    cfg = SessionConfig(
        run_through="AssignResources",
        mccs_mode="subarray",
        admin_modes={"MCCS": "OFFLINE"},
        tmc_failure_policy="FAULT",
    )
    res = ObservationSession(cfg).run()
    assert res["final_states"]["TMC"] == "FAULT"
    assert res["final_states"]["MCCS"] == "EMPTY"
    mccs_branch = next(b for b in res["branches"] if b["component"] == "MCCS")
    assert mccs_branch["status"] == "REJECTED"


def test_csp_dev_state_fault_rejects_configure():
    cfg = SessionConfig(
        run_through="Configure",
        mccs_mode="subarray",
        dev_states={"CSP": "FAULT"},
        tmc_failure_policy="FAULT",
    )
    res = ObservationSession(cfg).run()
    assert res["final_states"]["TMC"] == "FAULT"
    csp_branch = next(b for b in res["branches"] if b["component"] == "CSP" and b["command"] == "AssignResources")
    assert csp_branch["status"] == "REJECTED"


def test_leaf_node_fanout_propagates_subbranch_failure_to_parent():
    cfg = SessionConfig(
        run_through="Configure",
        mccs_mode="subarray",
        leaf_node_fanout=True,
        tmc_failure_policy="FAULT",
        faults=[SessionFault("MCCS_BEAM", "Configure", "fail")],
    )
    res = ObservationSession(cfg).run()
    assert res["final_states"]["MCCS_BEAM"] == "FAULT"
    assert res["final_states"]["MCCS"] == "FAULT"
    assert res["final_states"]["TMC"] == "FAULT"
    assert res["final_states"]["CSP"] == "READY"
    assert res["final_states"]["SDP"] == "READY"


def test_parallel_subarrays_fault_isolation():
    mc = MultiSubarrayConfig(
        name="Isolation check",
        subarrays=[
            SessionConfig(
                subarray_id="subarray-01",
                run_through="Scan",
                abort="after",
                mccs_mode="subarray",
                mccs_stations=[1, 2],
                mccs_beams=[1],
                faults=[SessionFault("CSP", "Abort", "hang")],
                expected_tmc_final="FAULT",
            ),
            SessionConfig(
                subarray_id="subarray-02",
                run_through="Scan",
                abort="after",
                mccs_mode="subarray",
                mccs_stations=[3, 4],
                mccs_beams=[2],
                expected_tmc_final="ABORTED",
            ),
        ],
    )
    res = MultiSubarrayCoordinator(mc).run()
    assert res["passed"]
    assert res["subarrays"]["subarray-01"]["final_states"]["TMC"] == "FAULT"
    assert res["subarrays"]["subarray-02"]["final_states"]["TMC"] == "ABORTED"
    assert res["subarrays"]["subarray-02"]["final_states"]["MCCS"] == "ABORTED"


def test_parallel_subarrays_mccs_station_contention():
    mc = MultiSubarrayConfig(
        name="Station contention",
        subarrays=[
            SessionConfig(
                subarray_id="subarray-01",
                run_through="Configure",
                mccs_mode="subarray",
                mccs_stations=[1, 2],
                mccs_beams=[1],
                expected_tmc_final="READY",
            ),
            SessionConfig(
                subarray_id="subarray-02",
                run_through="AssignResources",
                mccs_mode="subarray",
                mccs_stations=[2, 5],
                mccs_beams=[2],
                expected_tmc_final="FAULT",
            ),
        ],
    )
    res = MultiSubarrayCoordinator(mc).run()
    assert res["passed"]
    assert res["subarrays"]["subarray-01"]["final_states"]["TMC"] == "READY"
    assert res["subarrays"]["subarray-02"]["final_states"]["TMC"] == "FAULT"
    s2_mccs = next(b for b in res["subarrays"]["subarray-02"]["branches"] if b["component"] == "MCCS")
    assert s2_mccs["status"] == "REJECTED"


def test_mccs_resource_pool_direct_conflict():
    pool = MCCSResourcePool(total_stations=4, total_beams=4)
    pool.allocate("sub-1", [1, 2], [1])
    with pytest.raises(MCCSResourceConflictError):
        pool.allocate("sub-2", [2, 3], [2])
    pool.release("sub-1")
    alloc = pool.allocate("sub-2", [2, 3], [2])
    assert alloc.station_ids == [2, 3]


def test_multi_subarray_validation_errors():
    with pytest.raises(ValueError):
        MultiSubarrayConfig(subarrays=[SessionConfig(subarray_id="sub-1")]).validate()
    with pytest.raises(ValueError):
        MultiSubarrayConfig(subarrays=[
            SessionConfig(subarray_id="sub-1"),
            SessionConfig(subarray_id="sub-1"),
        ]).validate()
