"""Simulator-vs-release mapping for the pinned SKA-Low 32.5.0 profile (v0.8).

Each row compares one concept across the ``simplified`` profile, the
``ska-low-32.5.0`` profile and the real release, with a status and a source.
``mapping_markdown()`` renders the table that is checked in as
``docs/release_mapping_ska-low-32.5.0.md`` (a test keeps the two in sync).

Status values:
  match        – simulator already behaves like the release in both profiles
  pinned       – differs in ``simplified`` but the pinned profile follows the release
  approximated – modelled, but simpler than the release (explained in the row)
  not modelled – not represented in the simulator

Source prefixes: CM = ska-control-model 1.3.0, TB = ska-tango-base 1.7.0,
TM = ska-telmodel 1.33.0 (paths inside the wheels); BADGER = the
ska-sw-integration-testing-badger repository; UMB = ska-low 32.5.0 umbrella chart.
"""
from __future__ import annotations

from .profiles import SKA_LOW_32_5_0

STATUSES = ("match", "pinned", "approximated", "not modelled")

MAPPING: list[dict[str, str]] = [
    # ---------------------------------------------------------------- enums
    {"area": "Enums", "concept": "ObsState members",
     "simplified": "EMPTY…RESTARTING names", "pinned": "same names",
     "release": "IntEnum EMPTY=0 … RESTARTING=10", "status": "match",
     "source": "CM/obs_state.py:19-85"},
    {"area": "Enums", "concept": "LRC status labels",
     "simplified": "QUEUED, IN_PROGRESS, COMPLETED, FAILED, ABORTED, REJECTED, NOT_FOUND",
     "pinned": "same (subset of TaskStatus)",
     "release": "TaskStatus STAGING=0 … FAILED=7 (STAGING not modelled)", "status": "match",
     "source": "CM/task_status.py:12-48"},
    {"area": "Enums", "concept": "ResultCode on LRC results",
     "simplified": "result_code recorded (OK/FAILED/ABORTED/REJECTED)", "pinned": "adds NOT_ALLOWED",
     "release": "OK=0 STARTED=1 QUEUED=2 FAILED=3 UNKNOWN=4 REJECTED=5 NOT_ALLOWED=6 ABORTED=7",
     "status": "pinned", "source": "CM/result_code.py:12-36"},
    {"area": "Enums", "concept": "AdminMode",
     "simplified": "ONLINE, OFFLINE, ENGINEERING, NOT_FITTED", "pinned": "same",
     "release": "adds RESERVED=4", "status": "approximated",
     "source": "CM/admin_mode.py:27-87"},
    {"area": "Enums", "concept": "devState accepting commands",
     "simplified": "ON only", "pinned": "ON or ALARM",
     "release": "legacy SKASubarray: ON or ALARM; future API: ON", "status": "pinned",
     "source": "TB/subarray/subarray_interface.py (legacy is_allowed)"},
    # ---------------------------------------------------------------- obsState rules
    {"area": "obsState rules", "concept": "AssignResources / Configure / Scan / Abort / Restart allowed-from",
     "simplified": "as release", "pinned": "as release",
     "release": "Assign: EMPTY,IDLE · Configure: IDLE,READY · Scan: READY · "
                "Abort: RESOURCING,IDLE,CONFIGURING,READY,SCANNING,RESETTING · Restart: ABORTED,FAULT",
     "status": "match", "source": "TB/subarray/subarray_interface.py:243-1036"},
    {"area": "obsState rules", "concept": "End allowed-from",
     "simplified": "READY", "pinned": "IDLE, READY", "release": "IDLE, READY", "status": "pinned",
     "source": "TB/subarray/subarray_interface.py:780"},
    {"area": "obsState rules", "concept": "ReleaseAllResources allowed-from",
     "simplified": "IDLE", "pinned": "EMPTY, IDLE", "release": "EMPTY, IDLE", "status": "pinned",
     "source": "TB/subarray/subarray_interface.py:438"},
    {"area": "obsState rules", "concept": "EndScan / End transitional state",
     "simplified": "none", "pinned": "none", "release": "none (stays SCANNING/READY until component callback)",
     "status": "match", "source": "CM/obs_state.py:341-370"},
    {"area": "obsState rules", "concept": "ObsReset result",
     "simplified": "IDLE (leaf without resources cannot recover)",
     "pinned": "IDLE, or EMPTY for a leaf that never held resources; mixed result reported as failed recovery",
     "release": "RESETTING → IDLE; RESETTING_EMPTY → EMPTY", "status": "pinned",
     "source": "CM/obs_state.py:432-456"},
    {"area": "obsState rules", "concept": "ObsReset availability",
     "simplified": "available", "pinned": "available",
     "release": "legacy SKASubarray only (deprecated); not in ska_tango_base.future API",
     "status": "approximated", "source": "TB/subarray/subarray_device.py:44-48; TB/future/ (no ObsReset)"},
    {"area": "obsState rules", "concept": "Spontaneous leaf FAULT (component_obsfault)",
     "simplified": "timed event leaf_fault; TMC aggregates to FAULT (policy FAULT)", "pinned": "same",
     "release": "component_obsfault → FAULT from any state", "status": "approximated",
     "source": "CM/obs_state.py:237-265"},
    # ---------------------------------------------------------------- LRC
    {"area": "LRC", "concept": "Command ID format",
     "simplified": "sim-0001-csp-Configure", "pinned": "1800000000.300_0000000007_Abort (deterministic)",
     "release": "f\"{time.time()}_{uuid4().fields[-1]}_{command}\"", "status": "pinned",
     "source": "TB/utils.py:668"},
    {"area": "LRC", "concept": "Immediate return of a command",
     "simplified": "recorded", "pinned": "([QUEUED],[id]) / ([REJECTED],[msg]); Abort ([STARTED],[id])",
     "release": "same", "status": "pinned", "source": "TB/long_running_commands/mixin.py:762-772, 837-849"},
    {"area": "LRC", "concept": "Command not allowed in current state",
     "simplified": "REJECTED at submission, no transitional state",
     "pinned": "QUEUED, then REJECTED with ResultCode NOT_ALLOWED when it starts executing",
     "release": "is_allowed evaluated at execution → REJECTED (NOT_ALLOWED, msg)", "status": "pinned",
     "source": "TB/executor/executor.py:463-482"},
    {"area": "LRC", "concept": "CheckLongRunningCommandStatus",
     "simplified": "check_status(id) → TaskStatus name; NOT_FOUND for unknown id", "pinned": "same",
     "release": "returns TaskStatus name; NOT_FOUND for unknown id", "status": "match",
     "source": "TB/long_running_commands/mixin.py:866-893"},
    {"area": "LRC", "concept": "Abort of queued / running commands",
     "simplified": "owned in-flight LRCs → ABORTED immediately",
     "pinned": "queued work becomes ABORTED; running work is signalled and allowed to drain; Abort LRC waits for drain",
     "release": "queued tasks are marked ABORTED; running tasks receive abort event and may finish or raise TaskAborted; new submissions rejected until drained",
     "status": "approximated", "source": "TB/executor/executor.py:362-461, 507-629"},
    {"area": "LRC", "concept": "Input queue limits and worker lanes",
     "simplified": "unbounded", "pinned": "32 outstanding submissions per component; 1 ordinary worker; separate reserved Abort lane",
     "release": "max_queued_tasks=32; max_workers=1 by default; max_executing_tasks=max_workers+1 to accommodate Abort; queue counter includes submitted tasks until they finish",
     "status": "approximated", "source": "TB/executor/executor.py:78-152, 160-195, 308-342, 376-429"},
    {"area": "LRC", "concept": "Submission while abort is draining",
     "simplified": "not modelled", "pinned": "new submissions rejected with Queue is being aborted until running work drains",
     "release": "ThreadPoolExecutor shutdown rejects new submit() with REJECTED / Queue is being aborted until abort worker relaunches executor",
     "status": "approximated", "source": "TB/executor/executor.py:401-407, 437-503"},
    {"area": "LRC", "concept": "LRC attributes (lrcQueue / lrcExecuting / lrcFinished, v1 longRunningCommand*)",
     "simplified": "report fields only", "pinned": "report fields only",
     "release": "protocol v2 JSON attributes; v1 attributes deprecated since 1.2.0", "status": "not modelled",
     "source": "TB/long_running_commands/mixin.py:173-514"},
    # ---------------------------------------------------------------- TMC behaviour (BADGER)
    {"area": "TMC", "concept": "TMC-level LRC result",
     "simplified": "tmc_commands: [0, \"Command Completed\"] / FAILED / ABORTED",
     "pinned": "same; STUCK policy leaves the TMC LRC IN_PROGRESS with no result",
     "release": "longRunningCommandResult (command_id, '[0, \"Command Completed\"]') for every command incl. Abort",
     "status": "match", "source": "BADGER src/ska_sw_integration_testing_badger/ith/utils.py:118-123; commit d7a98b1c"},
    {"area": "TMC", "concept": "Scan end",
     "simplified": "stays SCANNING until EndScan", "pinned": "SCANNING → READY after scan_duration (EndScan skipped)",
     "release": "ScanDurationEnabled: SCANNING → READY after duration (ADR-132); EndScan also supported",
     "status": "pinned", "source": "BADGER main_operational_flow.feature:122-134; charts/ska-low-sw-test/values.yaml:213"},
    {"area": "TMC", "concept": "TMC timeouts",
     "simplified": "timeout_polls (one budget)", "pinned": "timeout_polls + abort_timeout_polls; presets use 70 / 60 polls of 1 s",
     "release": "SubarrayNode CommandTimeOutDefault 70 s, AbortCommandTimeOut 60 s; leaf nodes 50 s; CentralNode 80 s",
     "status": "approximated", "source": "BADGER charts/ska-low-sw-test/values.yaml:204-235"},
    {"area": "TMC", "concept": "Assign / Release routing",
     "simplified": "sent to the subarray", "pinned": "simulated CentralNode route recorded before resource fan-out",
     "release": "AssignResources and ReleaseResources(release_all) go to the CentralNode",
     "status": "approximated", "source": "BADGER src/.../ith/telescope.py:525-533; tests/conftest.py:1188-1195"},
    {"area": "TMC", "concept": "Recovery path used in tests",
     "simplified": "retry / restart / obsreset", "pinned": "retry / restart / obsreset",
     "release": "Abort → Restart; ObsReset never used in Low tests", "status": "approximated",
     "source": "BADGER tests/low_new (no ObsReset); abort_restart_empty.feature:4-11"},
    {"area": "TMC", "concept": "MCCS controller OFF then Configure",
     "simplified": "timed dev_state event → MCCS REJECTED → TMC FAULT",
     "pinned": "MCCS NOT_ALLOWED at execution → TMC FAULT → Restart (preset)",
     "release": "TMC subarray obsState FAULT within 100 s; teardown MCCS On + Restart → EMPTY",
     "status": "match", "source": "BADGER tests/low_new/features/mccs_fault_injection.feature:3-10"},
    {"area": "TMC", "concept": "Shared station / aperture across subarrays",
     "simplified": "MCCS rejects the second allocation", "pinned": "shared (both subarrays reach IDLE)",
     "release": "both subarrays RESOURCING → IDLE", "status": "pinned",
     "source": "BADGER tests/low_new/features/two_subarrays.feature:62-74"},
    {"area": "TMC", "concept": "Partial-subsystem observation (MCCS-only)",
     "simplified": "observing_subsystems", "pinned": "observing_subsystems",
     "release": "TMC and MCCS configure/scan; CSP and SDP never leave IDLE", "status": "match",
     "source": "BADGER tests/low_new/features/two_subarrays.feature:99-117"},
    {"area": "TMC", "concept": "Device FQDNs",
     "simplified": "component names only", "pinned": "listed in profile.device_fqdns (for a future read-only adapter)",
     "release": "low-tmc/subarray/NN, low-csp/subarray/NN, low-sdp/subarray/NN, low-mccs/subarray/NN, leaf nodes",
     "status": "not modelled", "source": "BADGER tests/ith_config.yaml:43-76"},
    # ---------------------------------------------------------------- payloads
    {"area": "Payloads", "concept": "Payload shapes and schema URIs",
     "simplified": "placeholder sim-payload/0.1",
     "pinned": "BADGER 1-aperture-1-station shapes: assign 4.0, configure 4.0, scan 4.2 (trimmed)",
     "release": "BADGER uses assign 4.0 / configure 4.0 / scan 4.2; ska-low notebook assign 4.3 / configure 6.0; "
                "telmodel latest assign 4.3, configure 6.0, scan 4.1", "status": "approximated",
     "source": "BADGER tests/low_new/data/1-aperture-1-station; TM/tmc/examples/"},
    {"area": "Payloads", "concept": "Payload validation",
     "simplified": "placeholder leaf rules",
     "pinned": "TMC-level reject (interface, subarray_id, scan_id, scan_duration) + leaf rules + cross-payload scan_type",
     "release": "ska_telmodel.schema.validate (offline, strictness 1); optional adapter runs when package is installed",
     "status": "approximated", "source": "TM/schema.py:305-372; TM/tmc/schema.py"},
    {"area": "Payloads", "concept": "CSP receive addresses",
     "simplified": "rule on csp.receive_addresses in the Configure payload",
     "pinned": "no rule (TMC does not send them)",
     "release": "TMC does not send receive addresses to CSP; no 'Receive addresses' failure test found in BADGER / ska-low",
     "status": "pinned", "source": "TM/csp/low_csp_schema_for_oso_tmc.py:56-61"},
    {"area": "Payloads", "concept": "Invalid CBF firmware in Configure",
     "simplified": "not modelled", "pinned": "CSP Configure FAILED → CSP FAULT",
     "release": "CSP subarray FAULT within 65 s", "status": "pinned",
     "source": "ska-low tests/functional/test_unhappy_path.py:124-136"},
    # ---------------------------------------------------------------- not modelled
    {"area": "Scope", "concept": "Component-specific TMC / CSP / SDP / MCCS behaviour",
     "simplified": "generic leaf model", "pinned": "generic leaf model",
     "release": "TMC-low 2.18.4, CSP-LMC-low 1.11.0, SDP 2.9.1, MCCS 8.2.0 (BADGER HEAD pins TMC-low 2.19.0-rc.2)",
     "status": "approximated", "source": "UMB charts/ska-low/Chart.yaml; BADGER charts/ska-low-sw-test/Chart.yaml:33-34"},
    {"area": "Scope", "concept": "readyToScan gate (quality monitor)",
     "simplified": "not modelled", "pinned": "configurable beam_locked_percent threshold gates Scan; default 80%",
     "release": "tests wait for readyToScan == True (beam_locked_percent == 100) before Scan", "status": "approximated",
     "source": "BADGER tests/conftest.py:1037-1060; values.yaml:261"},
    {"area": "Scope", "concept": "ReleaseResources (partial)",
     "simplified": "not modelled", "pinned": "not modelled",
     "release": "allowed EMPTY,IDLE; partial release not implemented for Low in telmodel 3.0",
     "status": "not modelled", "source": "TB/subarray/subarray_interface.py:341; TM/tmc/schema.py:493-534"},
]


def mapping_rows(status: str | None = None) -> list[dict[str, str]]:
    return [dict(r) for r in MAPPING if status is None or r["status"] == status]


def status_counts() -> dict[str, int]:
    return {s: sum(r["status"] == s for r in MAPPING) for s in STATUSES}


def mapping_markdown() -> str:
    p = SKA_LOW_32_5_0
    lines = [
        "# Simulator vs SKA-Low 32.5.0 release mapping",
        "",
        "Generated from `chaos/release/mapping.py` (do not edit by hand; `tests/test_v08.py` checks it is in sync).",
        "",
        f"**Profile:** `{p.key}` — {p.title}",
        "",
        "| Component | Version |", "|---|---|",
        *[f"| {k} | {v} |" for k, v in p.versions.items()],
        "",
        "**Status counts:** " + ", ".join(f"{k}: {v}" for k, v in status_counts().items()),
        "",
        "| Area | Concept | simplified | ska-low-32.5.0 profile | Release | Status | Source |",
        "|---|---|---|---|---|---|---|",
    ]
    esc = lambda t: str(t).replace("|", "\\|")  # noqa: E731
    for r in MAPPING:
        lines.append("| " + " | ".join(esc(r[k]) for k in
                                         ("area", "concept", "simplified", "pinned", "release", "status", "source")) + " |")
    lines += ["", "Source prefixes: CM = ska-control-model 1.3.0, TB = ska-tango-base 1.7.0, TM = ska-telmodel 1.33.0 "
                  "(paths inside the wheels); BADGER = ska-sw-integration-testing-badger; UMB = ska-low umbrella chart.",
              ""]
    return "\n".join(lines)
