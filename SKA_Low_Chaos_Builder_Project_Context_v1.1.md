# SKA-Low Chaos Testing Scenario Builder — Project Context (v1.1)

**Last updated:** 15 December 2026  
**Current source version:** v1.1 + ADR state-diagram alignment  
**Previous stable version:** v1.0  
**Execution boundary:** simulation-only

## 1. Project purpose

A local Python + Streamlit application for designing, running and analysing deterministic SKA-Low resilience/chaos scenarios across simulated TMC, CSP, SDP and MCCS components.

Features include end-to-end observation lifecycle simulations, LRC execution and polling, fault injection, timed events and recovery, MCCS resource modelling, multiple/interleaved subarrays, parameter sweeps, scenario library, JSON/SQLite reporting, and a release profile mapped to the user's inspected SKA-Low 32.5.0 environment.

This is a simulator and learning/test-design aid, not a production control system.

## 2. Safety and scope boundaries

- Simulation is the only implemented execution mode.
- No real Tango, Kubernetes, TMC, CSP, SDP, MCCS or SKA infrastructure calls are made.
- Optional telmodel validation is local/offline payload validation only.
- Do not add a real adapter or fault injection against an SKA environment unless the user explicitly approves it and names an allow-listed test environment.
- Never silently change from simulation to a real execution mode.
- Dish and SKA-Mid are outside current scope.

## 3. Pinned release profile

The release profile is `ska-low-32.5.0`.

Pinned versions recorded in `chaos/release/profiles.py`:
- ska-low umbrella 32.5.0
- ska-tmc-low 2.18.4
- ska-csp-lmc-low 1.11.0
- ska-low-cbf 2.3.2
- ska-sdp 2.9.1
- ska-low-mccs 8.2.0
- ska-pst 3.0.0
- ska-tango-base Python 1.7.0 (chart 1.3.1)
- ska-control-model 1.3.0
- ska-telmodel 1.33.0
- pytango 10.3.1

The `simplified` release profile remains the default for backward compatibility. The pinned profile is selected explicitly with `SessionConfig.release_profile = "ska-low-32.5.0"`. The mapping document distinguishes match, pinned, approximated and not-modelled concepts. Do not describe approximated concepts as release-exact.

## 4. State diagram review and implementation (15 December 2026)

The user supplied `State Diagram.pdf` (one-page ADR-style obsState diagram). The v1.1 archive baseline was verified before changes: **224 tests passed**. The diagram review identified a useful distinction between the existing simplified / pinned release rules and the supplied ADR diagram.

A third, opt-in profile `adr-obsstate` was added in `chaos/release/profiles.py`; the existing `simplified` and `ska-low-32.5.0` profiles were not modified. It follows the page-1 obsState lifecycle: AssignResources from EMPTY only; Configure from IDLE/READY; Scan from READY; EndScan from SCANNING; End from READY only; ReleaseAllResources from IDLE only; Abort from RESOURCING/IDLE/CONFIGURING/READY/SCANNING; Restart from ABORTED/FAULT. Transitional and successful states follow the diagram. Automatic Scan end is disabled for this profile so EndScan is explicit.

`ObsReset` and `RESETTING` are disabled in this profile because the diagram greys them out and says the command is not implemented in AA0.5 and AA1. Configuring `recovery="obsreset"` with this profile raises a clear validation error. Use Abort/Restart for the recovery path represented in the diagram. The v1.1 pinned profile's ObsReset behaviour remains available and unchanged.

The outer `state=INIT/OFF/ON/FAULT` machine was deliberately not implemented: the diagram explicitly says its transitions are not definitive and advises consultation before changing them. The current app continues to represent `obsState` and the operational `adminMode`/`devState` gates as separate concepts. MCCS remains supported by the existing simulator model; the diagram itself does not specify MCCS-specific transitions.

New regression tests cover the ADR profile, EndScan/End/Release path, disabled ObsReset and preservation of pinned-profile rules. The Streamlit selector includes the new profile and removes ObsReset from the recovery choices when it is selected.

**Verification after change:** `python -m pytest -q` → **227 passed**. Streamlit UI was not launched in this build environment; verify locally on macOS.

## 5. Version history

- v0.2–v0.4: generic scenarios, TMC workflow and initial Abort/LRC simulation.
- v0.5: asynchronous LRC executor, end-to-end session, FAULT/STUCK policies, retry/restart and findings.
- v0.6: MCCS subarray/resource pool, AdminMode/DevState gates, leaf fan-out and sequential multi-subarray.
- v0.7: step-wise engine, interleaved subarrays, lifecycle commands, payload faults, library, sweeps and scoring.
- v0.8: pinned `ska-low-32.5.0` profile, release mapping, timed events, parallel sweeps, TMC-level LRC results and BADGER-mirroring presets.
- v0.9: optional telmodel validation, queue capacity/FIFO groundwork, CentralNode route trace and `readyToScan` gate.
- v1.0: ordinary worker + reserved Abort lane, outstanding-command capacity, cooperative abort requests, asynchronous drain and queue isolation by executor/device key.
- v1.1: ordered LRC lifecycle events, per-command queue-wait/execution/total durations, protocol-shaped simulator snapshots, command timelines, Abort barrier diagnostics and Abort edge-case regression tests.

## 6. v1.1 implementation details

### 5.1 Main code

- `chaos/lrc/executor.py` — `SimulatedLRCExecutor`, `LRCCommand`, `SimClock`, queueing, abort handling, lifecycle events and diagnostic snapshots.
- `chaos/session/observation.py` — end-to-end session; embeds v1.1 LRC diagnostics in reports.
- `chaos/parallel/coordinator.py` — interleaved multi-subarray sessions; emits shared executor diagnostics.
- `chaos/release/profiles.py` — pinned release metadata and source references.
- `ui/v08.py` — existing release UI plus v1.1 command timing and lifecycle diagnostics.
- `tests/test_v10.py` — v1.0 queue and Abort regression tests.
- `tests/test_v11.py` — v1.1 lifecycle, timing, FIFO, Abort edge-case and report diagnostics tests.

### 5.2 Ordered lifecycle events

Each event has a monotonic `sequence`, simulated timestamp (`sim_time_ms`), event type, command ID, logical component, executor key, command and details.

Events include:
- `submitted`
- `queued`
- `started`
- `abort_requested`
- `terminal`
- `abort_started`
- `abort_barrier_started`
- `abort_barrier_reentered`
- `abort_barrier_released`

`command_timeline(command_id)` returns the event history for one command. `lifecycle_snapshot()` returns the executor-wide or executor-key-filtered event list.

### 5.3 Per-command timing

`LRCCommand.to_dict()` now includes:
- `submitted_at_ms`
- `started_at_ms`
- `completed_at_ms`
- `queue_wait_ms` — start minus submit, or null if never started
- `execution_duration_ms` — terminal minus start, or null if not both exist
- `total_duration_ms` — terminal minus submit, or null if not terminal

All values use simulated time. No wall-clock duration is inferred.

### 5.4 Protocol-shaped simulator snapshots

`protocol_snapshot()` exposes:
- `lrcQueue`: commands currently waiting in the simulator queue
- `lrcExecuting`: commands currently executing, including the reserved Abort command
- `lrcFinished`: terminal command records
- `simulator_only: true`

These are report structures only. They are **not** Tango protocol-v2 attributes and are not evidence that the real device exposes attributes with these names.

### 5.5 Abort correctness and edge cases

The regression suite covers:
- FIFO promotion and monotonic lifecycle-event ordering.
- Queue wait, execution and total duration calculations.
- Repeated Abort commands and barrier retention until all work and Abort LRCs drain.
- Abort failure and NOT_ALLOWED outcomes; the barrier remains active until ordinary running work drains.
- Abort hang and a running task that never drains; the barrier remains active and new submissions are rejected.
- Cooperative abort (`abort_response="aborted"`) and non-cooperative completion (`abort_response="complete"`).
- Isolation of Abort and lifecycle events across executor keys/subarrays.
- Observation report inclusion of diagnostics and command timelines.

The simulator remains deterministic and does not model real thread scheduling. Abort semantics remain a source-informed approximation.

## 7. v1.1 tests and verification

The v1.1 archive was extracted and tested in the build environment on 3 December 2026.

Command:
```bash
python -m pytest -q
```

Observed result:
```text
224 passed in 0.40s
```

Python compilation check:
```bash
python -m compileall -q chaos ui app.py
```

This completed successfully.

**UI verification limitation:** Streamlit is not installed in the build environment, so a Streamlit/AppTest smoke test was not run. The user must launch the application locally on macOS and confirm the v1.1 diagnostics render correctly.

## 8. Run v1.1 locally on macOS

Extract the v1.1 archive into a new directory (do not overwrite v1.0):

```bash
unzip ska-low-chaos-builder-v1.1.zip
cd ska-low-chaos-builder-v1.1

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -r requirements.txt
python -m pytest -q
python -m streamlit run app.py
```

Open `http://localhost:8501`.

Optional SKAO package validation, only if the user has a configured SKAO package index:
```bash
pip install -r requirements-skao.txt
```
This optional dependency is not required to run the simulator.

## 9. Local v1.1 acceptance checklist

1. `python -m pytest -q` passes (build baseline: 224).
2. `python -m streamlit run app.py` launches without errors.
3. Existing v0.8/v0.9 tabs and functionality remain accessible.
4. All 12 v0.8 presets still run.
5. Command timing columns display sensible queue wait, execution and total durations.
6. Lifecycle events are ordered and timestamps are monotonic.
7. FIFO promotion is visible in the event trace.
8. Repeated Abort, failure, hang and NOT_ALLOWED cases behave as expected.
9. A running task that never drains keeps the Abort barrier active and blocks new submissions.
10. Parallel subarray diagnostics remain isolated by executor key.
11. JSON report/history/export and custom scenario library still work.

If any step fails, capture the full traceback and exact UI actions. Fix regressions before beginning v1.2.

## 10. Recommended v1.2 roadmap

Proceed incrementally and evidence-first.

### Priority 1 — Source-backed Abort semantics
- Inspect the pinned `ska-tango-base==1.7.0` source and compare exact abort/relaunch sequencing, callback completion, queue counter changes and shutdown interaction.
- Distinguish the API-level `TaskExecutor` behaviour from `TaskExecutorComponentManager` wrappers.
- Record any differences between the current simulator and the pinned implementation.
- Do not claim release-exact behaviour where source evidence is incomplete.

### Priority 2 — Queue diagnostics and export
- Add optional CSV export for lifecycle events and command timings.
- Add per-executor-key queue trend summaries across a run.
- Add a compact queue/Abort timeline view for parallel subarray runs.
- Preserve JSON compatibility and all prior report fields.

### Priority 3 — Queue and Abort model refinements
- Test concurrent submissions at capacity boundaries and command rejection races in deterministic event order.
- Test repeated Abort after partial drain, Abort after completion, and Abort while a prior Abort is still draining.
- Model shutdown/restart only if supported by the pinned source and clearly label the abstraction.

### Priority 4 — UI and CI
- Add Streamlit AppTest smoke tests for core tabs, presets and diagnostics.
- Add CI for pytest and UI smoke tests where dependencies are available.
- Keep the optional telmodel validation path separate from the default test environment.

### Priority 5 — readyToScan and CentralNode
- Refine only with pinned source and BADGER evidence.
- Keep the current 80% readiness threshold labelled as an approximation until exact conditions are confirmed.
- CentralNode remains a route trace, not a full state machine, until source-backed command/state flow is available.

## 11. Known gaps

- Component-specific TMC-low, CSP-LMC, SDP and MCCS behaviour is still approximated by generic leaf models.
- Optional real `ska_telmodel.schema.validate` has not been verified in an environment with the SKAO dependency installed.
- Protocol-v2 Tango LRC attributes are not implemented; v1.1 protocol-shaped snapshots are simulator-only reports.
- Queue and Abort semantics remain a deterministic simulation approximation.
- CentralNode is a route trace, not a full state machine.
- `readyToScan` uses configurable `beam_locked_percent`; the default threshold of 80% remains an approximation.
- No read-only Tango adapter exists.
- No real SKA fault injection exists.
- No Dish or SKA-Mid support.

## 12. New-chat continuation prompt

Start a new chat and attach:
- `ska-low-chaos-builder-v1.1.zip`
- this context file (`SKA_Low_Chaos_Builder_Project_Context_v1.1.md`)

Then paste:

> Continue the SKA-Low Chaos Testing Scenario Builder from the attached updated v1.1 source ZIP and project context. The ADR state-diagram profile `adr-obsstate` is new; preserve it and keep `simplified` and `ska-low-32.5.0` unchanged. First inspect the source tree and run `python -m pytest -q`; the observed build baseline is 224 passed. Do not assume the Streamlit UI has been verified; help me run it locally and resolve any issue first. Preserve all v0.2–v1.1 behaviour and keep the project simulation-only. For v1.2, inspect the pinned ska-tango-base 1.7.0 source and compare exact Abort/relaunch sequencing, callbacks, queue counter changes and shutdown interaction. Distinguish TaskExecutor from TaskExecutorComponentManager behaviour. Add CSV export and per-executor queue trend summaries only after preserving JSON compatibility. Add tests for concurrent submissions at capacity boundaries, repeated Abort during drain, Abort after completion and shutdown/restart only where source-backed. Add Streamlit AppTest/CI where dependencies permit. Refine readyToScan and CentralNode only with source-backed evidence. Do not add a real Tango/Kubernetes/SKA adapter or real fault injection unless I explicitly approve it and name an allow-listed test environment.

## 13. Files required for the next chat

Required:
- `ska-low-chaos-builder-v1.1.zip`
- `SKA_Low_Chaos_Builder_Project_Context_v1.1.md`

Optional:
- Mac terminal output from `python -m pytest -q`.
- Screenshot or full traceback if Streamlit fails.
- Relevant excerpts from pinned `ska-tango-base==1.7.0` or BADGER checkout.
