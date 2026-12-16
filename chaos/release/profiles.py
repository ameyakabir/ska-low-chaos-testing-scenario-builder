"""Release profiles: the rule tables the session engine runs under (v0.8).

``simplified``
    The v0.5–v0.7 teaching rules. Default, so every existing scenario behaves as before.

``ska-low-32.5.0``
    Rules taken from the packages locked by the ska-low 32.5.0 umbrella
    (ska-tango-base 1.7.0, ska-control-model 1.3.0). Each rule cites its source file
    in the wheel. This pins *base-class* semantics; component-specific behaviour of
    TMC-low 2.18.4, CSP-LMC-low 1.11.0, SDP 2.9.1 and MCCS 8.2.0 is only reflected
    where noted in ``chaos.release.mapping``.

Paths are relative to the installed wheels: ``TB`` = ``ska_tango_base`` 1.7.0,
``CM`` = ``ska_control_model`` 1.3.0.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# ska-control-model 1.3.0 enum values (CM/obs_state.py:19-85, task_status.py:12-48,
# result_code.py:12-36). The simulator uses the member *names*.
OBS_STATE = {"EMPTY": 0, "RESOURCING": 1, "IDLE": 2, "CONFIGURING": 3, "READY": 4, "SCANNING": 5,
             "ABORTING": 6, "ABORTED": 7, "RESETTING": 8, "FAULT": 9, "RESTARTING": 10}
TASK_STATUS = {"STAGING": 0, "QUEUED": 1, "IN_PROGRESS": 2, "ABORTED": 3, "NOT_FOUND": 4,
               "COMPLETED": 5, "REJECTED": 6, "FAILED": 7}
RESULT_CODE = {"OK": 0, "STARTED": 1, "QUEUED": 2, "FAILED": 3, "UNKNOWN": 4, "REJECTED": 5,
               "NOT_ALLOWED": 6, "ABORTED": 7}
ADMIN_MODE = {"ONLINE": 0, "OFFLINE": 1, "ENGINEERING": 2, "NOT_FITTED": 3, "RESERVED": 4}


@dataclass(frozen=True)
class ReleaseProfile:
    key: str
    title: str
    versions: dict[str, str]
    allowed_from: dict[str, frozenset[str]]
    transitional: dict[str, str | None]
    target: dict[str, str]
    # ObsReset of a leaf that never held resources returns it to EMPTY (RESETTING_EMPTY → EMPTY)
    obsreset_unresourced_to_empty: bool
    # State-gated rejection: "submit" = refused before a command ID exists (simplified);
    # "execute" = queued, then REJECTED at execution with ResultCode.NOT_ALLOWED (tango-base LRC)
    state_gate: str
    command_id_style: str          # "sim" | "tango"
    devstate_accepting: frozenset[str]
    # Scan ends by itself after its duration: SCANNING → READY without EndScan (ADR-132)
    scan_auto_end: bool = False
    # MCCS rejects a station/aperture already allocated to another subarray
    mccs_exclusive_stations: bool = True
    # Result message TMC reports for a successful command (TMC-level LRC)
    tmc_ok_message: str = "Command Completed"
    abort_messages: dict[str, str] = field(default_factory=dict)
    device_fqdns: dict[str, str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)


_SIMPLIFIED_ALLOWED = {
    "AssignResources": {"EMPTY", "IDLE"},
    "Configure": {"IDLE", "READY"},
    "Scan": {"READY"},
    "EndScan": {"SCANNING"},
    "End": {"READY"},
    "ReleaseAllResources": {"IDLE"},
    "Abort": {"RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING", "RESETTING"},
    "ObsReset": {"ABORTED", "FAULT"},
    "Restart": {"ABORTED", "FAULT"},
}
_TRANSITIONAL = {"AssignResources": "RESOURCING", "Configure": "CONFIGURING", "Scan": None, "EndScan": None,
                 "End": None, "ReleaseAllResources": "RESOURCING", "Abort": "ABORTING",
                 "ObsReset": "RESETTING", "Restart": "RESTARTING"}
_TARGET = {"AssignResources": "IDLE", "Configure": "READY", "Scan": "SCANNING", "EndScan": "READY",
           "End": "IDLE", "ReleaseAllResources": "EMPTY", "Abort": "ABORTED", "ObsReset": "IDLE",
           "Restart": "EMPTY"}

SIMPLIFIED = ReleaseProfile(
    key="simplified",
    title="Simplified teaching rules (v0.5–v0.7)",
    versions={},
    allowed_from={k: frozenset(v) for k, v in _SIMPLIFIED_ALLOWED.items()},
    transitional=dict(_TRANSITIONAL),
    target=dict(_TARGET),
    obsreset_unresourced_to_empty=False,
    state_gate="submit",
    command_id_style="sim",
    devstate_accepting=frozenset({"ON"}),
    abort_messages={"in_flight": "Aborted by subarray Abort"},
)

SKA_LOW_32_5_0 = ReleaseProfile(
    key="ska-low-32.5.0",
    title="SKA-Low 32.5.0 (ska-tango-base 1.7.0, ska-control-model 1.3.0)",
    versions={
        "ska-low umbrella": "32.5.0",
        "ska-tmc-low": "2.18.4",
        "ska-csp-lmc-low": "1.11.0",
        "ska-low-cbf": "2.3.2",
        "ska-sdp": "2.9.1",
        "ska-low-mccs": "8.2.0",
        "ska-pst": "3.0.0",
        "ska-tango-base (chart)": "1.3.1",
        "ska-tango-base (python)": "1.7.0",
        "ska-control-model": "1.3.0",
        "ska-telmodel": "1.33.0",
        "pytango": "10.3.1",
    },
    allowed_from={**{k: frozenset(v) for k, v in _SIMPLIFIED_ALLOWED.items()},
                  # TB/subarray/subarray_interface.py is_*_allowed
                  "End": frozenset({"IDLE", "READY"}),
                  "ReleaseAllResources": frozenset({"EMPTY", "IDLE"})},
    transitional=dict(_TRANSITIONAL),
    target=dict(_TARGET),
    obsreset_unresourced_to_empty=True,
    state_gate="execute",
    command_id_style="tango",
    devstate_accepting=frozenset({"ON", "ALARM"}),
    scan_auto_end=True,
    mccs_exclusive_stations=False,
    tmc_ok_message="Command Completed",
    abort_messages={"in_flight": "Command has been aborted", "abort_ok": "Abort completed OK"},
    # BADGER tests/ith_config.yaml:43-76 and tests/low/.../constant.py:121-153 (NN = 01, 02, ...)
    device_fqdns={
        "TMC central node": "low-tmc/central-node/0",
        "TMC subarray node": "low-tmc/subarray/{NN}",
        "TMC subarray quality monitor": "low-tmc/subarray-quality-monitor/{NN}",
        "CSP subarray leaf node": "low-tmc/subarray-leaf-node-csp/{NN}",
        "SDP subarray leaf node": "low-tmc/subarray-leaf-node-sdp/{NN}",
        "MCCS subarray leaf node": "low-tmc/subarray-leaf-node-mccs/{NN}",
        "CSP controller / subarray": "low-csp/control/0 · low-csp/subarray/{NN}",
        "SDP controller / subarray": "low-sdp/control/0 · low-sdp/subarray/{NN}",
        "MCCS controller / subarray": "low-mccs/control/control · low-mccs/subarray/{NN}",
    },
    sources={
        "obsState enum": "CM/obs_state.py:19-85",
        "obsState machine": "CM/obs_state.py:217-477",
        "TaskStatus enum": "CM/task_status.py:12-48",
        "ResultCode enum": "CM/result_code.py:12-36",
        "AdminMode enum": "CM/admin_mode.py:27-87",
        "is_allowed (legacy SKASubarray)": "TB/subarray/subarray_interface.py:243-1036",
        "devState gate ON/ALARM": "TB/subarray/subarray_interface.py (legacy is_allowed)",
        "NOT_ALLOWED at execution": "TB/executor/executor.py:463-482",
        "command ID format": "TB/utils.py:668",
        "immediate return ([ResultCode],[id|msg])": "TB/long_running_commands/mixin.py:762-772",
        "CheckLongRunningCommandStatus": "TB/long_running_commands/mixin.py:866-893",
        "Abort semantics / messages": "TB/executor/executor.py:362-461",
        "queue limits (32 outstanding, 1 worker + reserved Abort slot)":
            "TB/executor/executor.py:78-152, 308-339",
        "ObsReset → EMPTY when unresourced": "CM/obs_state.py:432-456",
        "TMC LRC result [0, \"Command Completed\"] (incl. Abort)": "BADGER src/.../ith/utils.py:118-123 (commit d7a98b1c)",
        "Scan auto-ends after duration (ADR-132)": "BADGER tests/low_new/features/main_operational_flow.feature:122-134",
        "Shared station/aperture across subarrays": "BADGER tests/low_new/features/two_subarrays.feature:62-74",
        "TMC timeouts (subarray 70 s, Abort 60 s, leaf 50 s)": "BADGER charts/ska-low-sw-test/values.yaml:204-235",
    },
)

# ADR-derived profile: follows the supplied obsState diagram on page 1 without
# treating its INIT/OFF/ON device-state sketch as definitive. It is intentionally
# separate from the pinned 32.5.0 profile because the ADR itself warns that its
# transitions may differ from deployed implementations.
_ADR_ALLOWED = {
    **{k: frozenset(v) for k, v in SKA_LOW_32_5_0.allowed_from.items()},
    "AssignResources": frozenset({"EMPTY"}),
    "End": frozenset({"READY"}),
    "ReleaseAllResources": frozenset({"IDLE"}),
    # The supplied diagram greys out ObsReset/RESETTING and says it is not
    # implemented in AA0.5 and AA1.
    "ObsReset": frozenset(),
    "Abort": frozenset({"RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING"}),
}
ADR_OBSSTATE = ReleaseProfile(
    **{
        **SKA_LOW_32_5_0.__dict__,
        "key": "adr-obsstate",
        "title": "ADR obsState diagram (diagram-aligned simulation; not release-pinned)",
        "allowed_from": _ADR_ALLOWED,
        "scan_auto_end": False,
        "sources": {
            **SKA_LOW_32_5_0.sources,
            "obsState transition reference": "User-provided State Diagram.pdf, page 1",
            "scope note": "INIT/OFF/ON transitions are explicitly non-definitive in the supplied ADR",
            "ObsReset note": "Greyed out / not implemented in AA0.5 and AA1 per supplied diagram",
        },
    }
)

PROFILES: dict[str, ReleaseProfile] = {p.key: p for p in (SIMPLIFIED, SKA_LOW_32_5_0, ADR_OBSSTATE)}
DEFAULT_PROFILE = SIMPLIFIED.key


def get_profile(key: str) -> ReleaseProfile:
    try:
        return PROFILES[key]
    except KeyError:
        raise ValueError(f"release_profile must be one of {', '.join(PROFILES)}") from None
