# Simulator vs SKA-Low 32.5.0 release mapping

Generated from `chaos/release/mapping.py` (do not edit by hand; `tests/test_v08.py` checks it is in sync).

**Profile:** `ska-low-32.5.0` — SKA-Low 32.5.0 (ska-tango-base 1.7.0, ska-control-model 1.3.0)

| Component | Version |
|---|---|
| ska-low umbrella | 32.5.0 |
| ska-tmc-low | 2.18.4 |
| ska-csp-lmc-low | 1.11.0 |
| ska-low-cbf | 2.3.2 |
| ska-sdp | 2.9.1 |
| ska-low-mccs | 8.2.0 |
| ska-pst | 3.0.0 |
| ska-tango-base (chart) | 1.3.1 |
| ska-tango-base (python) | 1.7.0 |
| ska-control-model | 1.3.0 |
| ska-telmodel | 1.33.0 |
| pytango | 10.3.1 |

**Status counts:** match: 8, pinned: 12, approximated: 13, not modelled: 3

| Area | Concept | simplified | ska-low-32.5.0 profile | Release | Status | Source |
|---|---|---|---|---|---|---|
| Enums | ObsState members | EMPTY…RESTARTING names | same names | IntEnum EMPTY=0 … RESTARTING=10 | match | CM/obs_state.py:19-85 |
| Enums | LRC status labels | QUEUED, IN_PROGRESS, COMPLETED, FAILED, ABORTED, REJECTED, NOT_FOUND | same (subset of TaskStatus) | TaskStatus STAGING=0 … FAILED=7 (STAGING not modelled) | match | CM/task_status.py:12-48 |
| Enums | ResultCode on LRC results | result_code recorded (OK/FAILED/ABORTED/REJECTED) | adds NOT_ALLOWED | OK=0 STARTED=1 QUEUED=2 FAILED=3 UNKNOWN=4 REJECTED=5 NOT_ALLOWED=6 ABORTED=7 | pinned | CM/result_code.py:12-36 |
| Enums | AdminMode | ONLINE, OFFLINE, ENGINEERING, NOT_FITTED | same | adds RESERVED=4 | approximated | CM/admin_mode.py:27-87 |
| Enums | devState accepting commands | ON only | ON or ALARM | legacy SKASubarray: ON or ALARM; future API: ON | pinned | TB/subarray/subarray_interface.py (legacy is_allowed) |
| obsState rules | AssignResources / Configure / Scan / Abort / Restart allowed-from | as release | as release | Assign: EMPTY,IDLE · Configure: IDLE,READY · Scan: READY · Abort: RESOURCING,IDLE,CONFIGURING,READY,SCANNING,RESETTING · Restart: ABORTED,FAULT | match | TB/subarray/subarray_interface.py:243-1036 |
| obsState rules | End allowed-from | READY | IDLE, READY | IDLE, READY | pinned | TB/subarray/subarray_interface.py:780 |
| obsState rules | ReleaseAllResources allowed-from | IDLE | EMPTY, IDLE | EMPTY, IDLE | pinned | TB/subarray/subarray_interface.py:438 |
| obsState rules | EndScan / End transitional state | none | none | none (stays SCANNING/READY until component callback) | match | CM/obs_state.py:341-370 |
| obsState rules | ObsReset result | IDLE (leaf without resources cannot recover) | IDLE, or EMPTY for a leaf that never held resources; mixed result reported as failed recovery | RESETTING → IDLE; RESETTING_EMPTY → EMPTY | pinned | CM/obs_state.py:432-456 |
| obsState rules | ObsReset availability | available | available | legacy SKASubarray only (deprecated); not in ska_tango_base.future API | approximated | TB/subarray/subarray_device.py:44-48; TB/future/ (no ObsReset) |
| obsState rules | Spontaneous leaf FAULT (component_obsfault) | timed event leaf_fault; TMC aggregates to FAULT (policy FAULT) | same | component_obsfault → FAULT from any state | approximated | CM/obs_state.py:237-265 |
| LRC | Command ID format | sim-0001-csp-Configure | 1800000000.300_0000000007_Abort (deterministic) | f"{time.time()}_{uuid4().fields[-1]}_{command}" | pinned | TB/utils.py:668 |
| LRC | Immediate return of a command | recorded | ([QUEUED],[id]) / ([REJECTED],[msg]); Abort ([STARTED],[id]) | same | pinned | TB/long_running_commands/mixin.py:762-772, 837-849 |
| LRC | Command not allowed in current state | REJECTED at submission, no transitional state | QUEUED, then REJECTED with ResultCode NOT_ALLOWED when it starts executing | is_allowed evaluated at execution → REJECTED (NOT_ALLOWED, msg) | pinned | TB/executor/executor.py:463-482 |
| LRC | CheckLongRunningCommandStatus | check_status(id) → TaskStatus name; NOT_FOUND for unknown id | same | returns TaskStatus name; NOT_FOUND for unknown id | match | TB/long_running_commands/mixin.py:866-893 |
| LRC | Abort of queued / running commands | owned in-flight LRCs → ABORTED immediately | queued work becomes ABORTED; running work is signalled and allowed to drain; Abort LRC waits for drain | queued tasks are marked ABORTED; running tasks receive abort event and may finish or raise TaskAborted; new submissions rejected until drained | approximated | TB/executor/executor.py:362-461, 507-629 |
| LRC | Input queue limits and worker lanes | unbounded | 32 outstanding submissions per component; 1 ordinary worker; separate reserved Abort lane | max_queued_tasks=32; max_workers=1 by default; max_executing_tasks=max_workers+1 to accommodate Abort; queue counter includes submitted tasks until they finish | approximated | TB/executor/executor.py:78-152, 160-195, 308-342, 376-429 |
| LRC | Submission while abort is draining | not modelled | new submissions rejected with Queue is being aborted until running work drains | ThreadPoolExecutor shutdown rejects new submit() with REJECTED / Queue is being aborted until abort worker relaunches executor | approximated | TB/executor/executor.py:401-407, 437-503 |
| LRC | LRC attributes (lrcQueue / lrcExecuting / lrcFinished, v1 longRunningCommand*) | report fields only | report fields only | protocol v2 JSON attributes; v1 attributes deprecated since 1.2.0 | not modelled | TB/long_running_commands/mixin.py:173-514 |
| TMC | TMC-level LRC result | tmc_commands: [0, "Command Completed"] / FAILED / ABORTED | same; STUCK policy leaves the TMC LRC IN_PROGRESS with no result | longRunningCommandResult (command_id, '[0, "Command Completed"]') for every command incl. Abort | match | BADGER src/ska_sw_integration_testing_badger/ith/utils.py:118-123; commit d7a98b1c |
| TMC | Scan end | stays SCANNING until EndScan | SCANNING → READY after scan_duration (EndScan skipped) | ScanDurationEnabled: SCANNING → READY after duration (ADR-132); EndScan also supported | pinned | BADGER main_operational_flow.feature:122-134; charts/ska-low-sw-test/values.yaml:213 |
| TMC | TMC timeouts | timeout_polls (one budget) | timeout_polls + abort_timeout_polls; presets use 70 / 60 polls of 1 s | SubarrayNode CommandTimeOutDefault 70 s, AbortCommandTimeOut 60 s; leaf nodes 50 s; CentralNode 80 s | approximated | BADGER charts/ska-low-sw-test/values.yaml:204-235 |
| TMC | Assign / Release routing | sent to the subarray | simulated CentralNode route recorded before resource fan-out | AssignResources and ReleaseResources(release_all) go to the CentralNode | approximated | BADGER src/.../ith/telescope.py:525-533; tests/conftest.py:1188-1195 |
| TMC | Recovery path used in tests | retry / restart / obsreset | retry / restart / obsreset | Abort → Restart; ObsReset never used in Low tests | approximated | BADGER tests/low_new (no ObsReset); abort_restart_empty.feature:4-11 |
| TMC | MCCS controller OFF then Configure | timed dev_state event → MCCS REJECTED → TMC FAULT | MCCS NOT_ALLOWED at execution → TMC FAULT → Restart (preset) | TMC subarray obsState FAULT within 100 s; teardown MCCS On + Restart → EMPTY | match | BADGER tests/low_new/features/mccs_fault_injection.feature:3-10 |
| TMC | Shared station / aperture across subarrays | MCCS rejects the second allocation | shared (both subarrays reach IDLE) | both subarrays RESOURCING → IDLE | pinned | BADGER tests/low_new/features/two_subarrays.feature:62-74 |
| TMC | Partial-subsystem observation (MCCS-only) | observing_subsystems | observing_subsystems | TMC and MCCS configure/scan; CSP and SDP never leave IDLE | match | BADGER tests/low_new/features/two_subarrays.feature:99-117 |
| TMC | Device FQDNs | component names only | listed in profile.device_fqdns (for a future read-only adapter) | low-tmc/subarray/NN, low-csp/subarray/NN, low-sdp/subarray/NN, low-mccs/subarray/NN, leaf nodes | not modelled | BADGER tests/ith_config.yaml:43-76 |
| Payloads | Payload shapes and schema URIs | placeholder sim-payload/0.1 | BADGER 1-aperture-1-station shapes: assign 4.0, configure 4.0, scan 4.2 (trimmed) | BADGER uses assign 4.0 / configure 4.0 / scan 4.2; ska-low notebook assign 4.3 / configure 6.0; telmodel latest assign 4.3, configure 6.0, scan 4.1 | approximated | BADGER tests/low_new/data/1-aperture-1-station; TM/tmc/examples/ |
| Payloads | Payload validation | placeholder leaf rules | TMC-level reject (interface, subarray_id, scan_id, scan_duration) + leaf rules + cross-payload scan_type | ska_telmodel.schema.validate (offline, strictness 1); optional adapter runs when package is installed | approximated | TM/schema.py:305-372; TM/tmc/schema.py |
| Payloads | CSP receive addresses | rule on csp.receive_addresses in the Configure payload | no rule (TMC does not send them) | TMC does not send receive addresses to CSP; no 'Receive addresses' failure test found in BADGER / ska-low | pinned | TM/csp/low_csp_schema_for_oso_tmc.py:56-61 |
| Payloads | Invalid CBF firmware in Configure | not modelled | CSP Configure FAILED → CSP FAULT | CSP subarray FAULT within 65 s | pinned | ska-low tests/functional/test_unhappy_path.py:124-136 |
| Scope | Component-specific TMC / CSP / SDP / MCCS behaviour | generic leaf model | generic leaf model | TMC-low 2.18.4, CSP-LMC-low 1.11.0, SDP 2.9.1, MCCS 8.2.0 (BADGER HEAD pins TMC-low 2.19.0-rc.2) | approximated | UMB charts/ska-low/Chart.yaml; BADGER charts/ska-low-sw-test/Chart.yaml:33-34 |
| Scope | readyToScan gate (quality monitor) | not modelled | configurable beam_locked_percent threshold gates Scan; default 80% | tests wait for readyToScan == True (beam_locked_percent == 100) before Scan | approximated | BADGER tests/conftest.py:1037-1060; values.yaml:261 |
| Scope | ReleaseResources (partial) | not modelled | not modelled | allowed EMPTY,IDLE; partial release not implemented for Low in telmodel 3.0 | not modelled | TB/subarray/subarray_interface.py:341; TM/tmc/schema.py:493-534 |

Source prefixes: CM = ska-control-model 1.3.0, TB = ska-tango-base 1.7.0, TM = ska-telmodel 1.33.0 (paths inside the wheels); BADGER = ska-sw-integration-testing-badger; UMB = ska-low umbrella chart.
