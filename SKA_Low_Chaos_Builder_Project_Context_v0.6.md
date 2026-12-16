# SKA-Low Chaos Testing Scenario Builder — Project Context (to v0.6)

**Document purpose:** Handover/context file for continuing this project in a future AI-assistant conversation.
**Last updated:** 2 December 2026
**Current project version:** v0.6
**Supersedes:** `SKA_Low_Chaos_Builder_Project_Context (1).md` (which covered v0.1–v0.4)
**Current status:** v0.6 source inspected directly. `python -m pytest -q` → **81 passed** on Python 3.14 (macOS). The README still says "80 passed" — see §10 (housekeeping).

---

## 1. Project goal

A local, simulation-first **SKA-Low Chaos Testing Scenario Builder** (Python + Streamlit) for designing and running controlled resilience experiments across SKA-Low subsystem workflows: **TMC, CSP, SDP and MCCS**.

The longer-term aim is to make it useful for SKA-Low integration testing and BADGER-style analysis: command execution, state transitions, failure propagation, Abort behaviour, recovery and, eventually, controlled integration with real Tango/Kubernetes test environments.

**Scope:** SKA-Low only. Dish and SKA-Mid are explicitly deferred.

## 2. Environment and working context

- Development machine: local Mac (Python 3.10+ required; tested on 3.14).
- Frontend: Streamlit. Language: Python. Dependencies: `streamlit>=1.50,<2.0`, `pandas>=2.0,<4.0`, `pytest>=8.0,<9.0`.
- Strategy: simulation first; real Tango/Kubernetes integration later and only behind safety gates.
- Each version lives in its own folder (`ska-low-chaos-builder-v0.2` … `-v0.6`) with ZIP backups. The project is **not** under git version control yet.
- The user has hands-on SKA integration/BADGER testing experience with TMC, CSP, SDP and MCCS workflows and failures (see §9).

## 3. Version history (summary)

| Version | Theme | Main additions |
|---|---|---|
| v0.1 | Foundation | Streamlit + Python app; CSP communication-failure scenario |
| v0.2 | Scenario library | 4 generic templates (CSP Assign comms failure, CSP Configure timeout, SDP comms loss, MCCS unavailable); generic `READY/BUSY/FAULT` states; impact analysis; detection/fault/recovery timings; JSON export; SQLite history |
| v0.3 | Workflow | TMC AssignResources → Configure → Scan; CSP/SDP obsState transitions; MCCS as prerequisite; fault injection per stage; validation checks |
| v0.4 | LRC + Abort | `chaos/lrc/abort.py`: seeded `SCANNING` start, TMC Abort fan-out to CSP/SDP, command IDs, polling, partial-success aggregation (17 tests) |
| v0.5 | End-to-end session | `chaos/session/observation.py` + `chaos/lrc/executor.py`: one shared session runs Assign → Configure → Scan → Abort → recovery on a simulated clock; async LRC executor; failure policies; retry/restart recovery; 12 presets |
| v0.6 | MCCS + gates + parallel | Full MCCS subarray branch; AdminMode/DevState gates; leaf-node sub-branch fan-out; multi-subarray coordinator with shared MCCS resource pool; 6 presets; v0.6 UI section (81 tests) |

All earlier features (v0.2 generic scenarios, v0.3 workflow, v0.4 seeded Abort) remain available in the UI.

## 4. Current v0.6 architecture

```text
ska-low-chaos-builder-v0.6/
├── app.py                          # Streamlit UI (≈500 lines, 5 sections + history)
├── requirements.txt
├── README.md
├── config/
│   ├── scenarios.json              # v0.2 generic templates (4)
│   ├── session_scenarios.json      # v0.5 session presets (12)
│   └── v06_scenarios.json          # v0.6 presets (4 single-subarray + 2 multi-subarray)
├── chaos/
│   ├── models.py, events.py, fault_manager.py, orchestrator.py, storage.py, reporting.py
│   ├── adapters/                   # base.py, simulator.py (in-process link simulation)
│   ├── workflows/ska_low.py        # v0.3 Assign/Configure/Scan workflow
│   ├── lrc/
│   │   ├── abort.py                # v0.4 seeded Abort simulator (legacy)
│   │   └── executor.py             # v0.5 async LRC executor + SimClock
│   ├── session/observation.py      # v0.5/v0.6 end-to-end session engine (core)
│   ├── subsystems/mccs.py          # v0.6 MCCS model, AdminMode/DevState, resource pool
│   └── multi_subarray/coordinator.py  # v0.6 multi-subarray runner
├── data/experiments.db             # SQLite history
└── tests/
    ├── test_orchestrator.py, test_ska_low_workflow.py   # v0.2/v0.3
    ├── test_abort_lrc.py                                 # v0.4
    ├── test_lrc_executor.py, test_observation_session.py # v0.5
    └── test_v06_mccs_and_parallel.py                     # v0.6
```

Streamlit UI sections (in order): Scenario builder (v0.2) → SKA-Low observation workflow (v0.3) → LRC · Abort propagation (v0.4) → End-to-end observation session (v0.5) → v0.6 MCCS & Parallel Subarrays → Recent experiment history.

## 5. v0.5 — LRC executor and end-to-end session (implemented)

### 5.1 LRC executor (`chaos/lrc/executor.py`)

- `SimClock`: simulated milliseconds; one `tick()` = one poll interval. No wall-clock sleeping.
- `SimulatedLRCExecutor.submit()` creates an `LRCCommand` with a deterministic ID such as `sim-0003-csp-Configure`.
- Lifecycle: `QUEUED → IN_PROGRESS → COMPLETED | FAILED | ABORTED`, or `REJECTED` at submission. `check_status()` is a `CheckLongRunningCommandStatus`-*style* poll (also returns `NOT_FOUND`).
- Injected behaviours: `success`, `delayed` (N ticks), `hang` (never resolves unless aborted), `fail`, `reject`, `unavailable` (raises `CommunicationError` = simulated `ConnectionFailed / TRANSIENT_ConnectFailed`; no command ID).
- Progress is driven by the clock, not by polling, so a command can complete **after TMC stops polling** (late completion).

### 5.2 Observation session (`chaos/session/observation.py`)

`SessionConfig` key fields: `run_through` (AssignResources/Configure/Scan), `abort` (`none`/`after`/`during`), `abort_after_polls`, `timeout_polls` (TMC per-branch budget), `late_window_polls`, `tmc_failure_policy` (`FAULT`/`STUCK`), `recovery` (`none`/`retry`/`restart`), `max_retries`, `faults[]` (target, command, outcome, delay_polls, clears_after_attempts), `expected_tmc_final`, `expected_recovered`.

Simplified obsState rules (not release-exact):

| Command | Accepted from | Transitional | Success state |
|---|---|---|---|
| AssignResources | EMPTY, IDLE | RESOURCING | IDLE |
| Configure | IDLE, READY | CONFIGURING | READY |
| Scan | READY | — | SCANNING |
| Abort | RESOURCING, IDLE, CONFIGURING, READY, SCANNING | ABORTING | ABORTED |
| Restart | ABORTED, FAULT | RESTARTING | EMPTY |

- Leaf `FAILED` → leaf `FAULT`. `TIMED_OUT` → leaf stays transitional with LRC still `IN_PROGRESS`. `COMMUNICATION_FAILED` → leaf state untouched. Wrong-state command → `REJECTED`.
- TMC reaches the success state only if **every** branch is `COMPLETED`; otherwise follows the failure policy (`FAULT`, or `STUCK` = stays `CONFIGURING`/`ABORTING`).
- Abort during an in-flight command marks owned in-progress LRCs `ABORTED` before the Abort fan-out.
- Recovery: `retry` re-issues the failed command to failed branches (only if TMC is not `FAULT` and leaf state allows); `restart` aborts if needed, then Restarts leaves in `ABORTED`/`FAULT` back to `EMPTY`. Recovery time measured on the simulated clock.
- Report: timeline (COMMAND/POLL/TRANSITION/TIMEOUT/FAULT/LATE_COMPLETION/RECOVERY/INFO), transitions, branches, LRC records with history, checks (expected vs actual TMC state, recovery outcome, TMC/leaf consistency, every LRC logged), findings (partial success, late completion, hung LRCs, state mismatch) and metrics. Saved to SQLite and exportable as JSON.

### 5.3 v0.5 presets (`config/session_scenarios.json`)

1. Nominal Assign → Configure → Scan → Abort (expect `ABORTED`)
2. CSP Configure failure → TMC `FAULT`
3. CSP Configure failure → TMC stuck `CONFIGURING`
4. SDP Configure failure → Restart recovery (expect `EMPTY`, recovered)
5. CSP Abort timeout, SDP Abort succeeds (expect `FAULT`)
6. SDP Abort timeout → TMC stuck `ABORTING`
7. Both downstream Aborts time out (expect `FAULT`)
8. TMC→CSP communication loss during Abort → retry recovers (expect `ABORTED`)
9. Late CSP Configure completion after TMC timeout (expect `FAULT`)
10. Abort during slow CSP Configure (expect `ABORTED`)
11. MCCS unavailable during AssignResources (expect `FAULT`)
12. Delayed CSP Abort completes late → Restart recovery (expect `EMPTY`)

## 6. v0.6 — MCCS subarray, operational gates, fan-out, parallel subarrays (implemented)

### 6.1 Full MCCS subarray branch (`mccs_mode="subarray"`)

- MCCS becomes a third LRC branch alongside CSP and SDP, following the same obsState table (`EMPTY → RESOURCING → IDLE → CONFIGURING → READY → SCANNING → ABORTING → ABORTED → RESTARTING → EMPTY`).
- `MCCSSubarrayModel` requests stations (`mccs_stations`, default `[1, 2]`) and subarray beams (`mccs_beams`, default `[1]`) from an `MCCSResourcePool` on AssignResources; resources are released on successful Restart.
- `mccs_mode="prerequisite"` (default) keeps the v0.5 behaviour: MCCS is only an availability check for AssignResources/Configure, supporting `fail`/`unavailable` only.

### 6.2 Tango-style operational gates

- Per-component `admin_modes` (`ONLINE`, `OFFLINE`, `ENGINEERING`, `NOT_FITTED`) and `dev_states` (`ON`, `OFF`, `FAULT`, `DISABLE`, `UNKNOWN`).
- Commands are accepted only when adminMode is `ONLINE`/`ENGINEERING`; devState must be `ON` except for Abort/Restart. Gate failure → `REJECTED` with a reason. Applies to TMC too.
- Entering obsState `FAULT` sets devState `FAULT`; returning to `EMPTY` after Restart resets it to `ON`.

### 6.3 Leaf-node sub-branch fan-out (`leaf_node_fanout=True`)

- CSP/SDP/MCCS commands are sent to `CSP_LEAF`, `SDP_LEAF`, `MCCS_BEAM`; parent subarray states are synced from the sub-branch state after each fan-out. Faults can target sub-branches directly.
- Note: this is a single sub-branch per parent (a proxy layer), **not** multiple leaf devices per subsystem.

### 6.4 Parallel subarrays (`chaos/multi_subarray/coordinator.py`)

- `MultiSubarrayConfig` (≥2 subarrays, unique `subarray_id`s) runs each `ObservationSession` with a **shared** `SimClock`, `SimulatedLRCExecutor` and `MCCSResourcePool`.
- Combined report: per-subarray reports, merged timeline sorted by sim time with `global_seq`, prefixed checks/findings, MCCS pool snapshot, aggregate metrics.
- Tests fault isolation (one subarray's fault/hang does not corrupt the other) and station/beam contention (`MCCSResourceConflictError` → `REJECTED` AssignResources on the contending subarray).
- **Important limitation:** subarrays run **sequentially** on the shared clock (subarray-01 completes, then subarray-02 starts). Commands are not interleaved tick-by-tick, so true concurrency races are not yet modelled.

### 6.5 v0.6 presets (`config/v06_scenarios.json`)

1. 3-branch full MCCS subarray: nominal Assign → Configure → Scan → Abort (expect `ABORTED`)
2. MCCS subarray Configure timeout → TMC `FAULT` (CSP & SDP `READY`)
3. MCCS adminMode `OFFLINE` blocks AssignResources (expect `FAULT`)
4. Leaf-node fan-out: `CSP_LEAF` Configure fail → Restart recovery (expect `EMPTY`, recovered)
5. Parallel: fault isolation — subarray-01 Abort hang (`FAULT`) vs subarray-02 nominal (`ABORTED`)
6. Parallel: MCCS station contention — subarray-01 `SCANNING`, subarray-02 AssignResources rejected (`FAULT`)

## 7. Run and test

```bash
cd ska-low-chaos-builder-v0.6
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt

python -m pytest -q             # expected: 81 passed
python -m streamlit run app.py  # http://localhost:8501
```

Keep each version in its own folder and keep a ZIP backup before replacing anything.

## 8. Known simplifications and gaps in v0.6

- obsStates, LRC status labels and "allowed from" sets are generic, informed by ska-tango-base — **not** release-exact Tango `TaskStatus`/`ResultCode` values or device contracts.
- No `ObsReset`, `ReleaseResources`/`ReleaseAllResources`, `End`, `EndScan` commands; Scan has no duration/end.
- Parallel subarrays run sequentially, not interleaved (§6.4).
- Leaf-node fan-out is one proxy sub-branch per subsystem, not real per-device fan-out (e.g. multiple CSP/PST/beam devices).
- No JSON schema validation of AssignResources/Configure/Scan payloads (e.g. CSP "Receive addresses is empty" is reproduced only as an injected `fail`).
- `simulationMode` is not modelled; adminMode/devState are static per run except for FAULT transitions.
- v0.4 `chaos/lrc/abort.py` and v0.3 `workflows/ska_low.py` overlap with the v0.5/v0.6 session engine; they are kept for backwards compatibility.
- No real Tango, Kubernetes, CSP, SDP, MCCS or other SKA infrastructure calls. No interface/schema versions are pinned.

## 9. Real-world testing context guiding scenarios

From prior BADGER/integration testing (use as inspiration for reproducible simulated scenarios, not as proof that every release behaves the same):

- TMC subarray stuck `CONFIGURING` when CSP Configure fails (✅ preset 3).
- CSP Configure failure "Receive addresses is empty" (⚠️ only as generic `fail`; schema-level reproduction pending).
- Downstream Abort timeouts with TMC stuck `ABORTING` or going `FAULT` (✅ presets 5–7).
- PyTango `ConnectionFailed` / `TRANSIENT_ConnectFailed` (✅ `unavailable` outcome).
- `simulationMode` and `AdminMode` interactions (⚠️ adminMode done; simulationMode pending).
- Undefined CSP subarray database/configuration in simulation environments (❌ not yet modelled).
- Parallel subarray execution and expected vs actual state mismatches (⚠️ sequential only).

## 10. Next steps

### 10.1 v0.6.1 — Housekeeping (small, do first)

1. Put the project under git (`git init`, `.gitignore` for `.venv/`, `data/*.db`, caches), tag v0.6, and stop relying on per-version folder copies.
2. README fixes: expected test count `81 passed`; project-structure tree still shows `v0.5` and omits `subsystems/`, `multi_subarray/` and `v06_scenarios.json`; "Not yet modelled" list still names features v0.6 implemented.
3. Add a test that loads every preset in all three scenario JSON files and asserts its declared expectations pass (regression guard).
4. Split `app.py` into per-section modules (e.g. `ui/`) — it is ≈500 lines and growing per version.

### 10.2 v0.7 — Concurrency, scenario authoring and resilience scoring

**A. True interleaved parallel subarrays**
- Refactor `ObservationSession` into a step-wise state machine (generator or explicit step API) so the coordinator advances all subarrays one tick at a time.
- Scenarios: simultaneous AssignResources racing for the same MCCS station; Abort on subarray-01 while subarray-02 is configuring; shared-executor hangs.

**B. Missing lifecycle commands**
- `ObsReset` (from `ABORTED`/`FAULT` → `IDLE`), `ReleaseAllResources` (`IDLE` → `EMPTY`), `End` (`READY` → `IDLE`), `EndScan` (`SCANNING` → `READY`), plus scan duration.
- Add a recovery strategy `obsreset` alongside `retry` and `restart`.

**C. Scenario authoring and parameter sweeps**
- UI form to build/save/load custom `SessionConfig` / `MultiSubarrayConfig` presets to JSON.
- Sweep runner: vary e.g. `timeout_polls`, `delay_polls`, `clears_after_attempts` across ranges and tabulate outcomes (where does TMC flip from `READY` to `FAULT`?).

**D. Resilience scoring**
- Per-run score from: final-state correctness, recovery success, recovery time, partial-success/late-completion/hung findings, state mismatches. Show trend in history.

**E. Payload/schema-level faults (simulated)**
- Minimal AssignResources/Configure JSON payloads with simulated validation (e.g. empty receive addresses → CSP Configure `REJECTED`/`FAILED` with a realistic message). Schema versions remain placeholders until a release is pinned.

**v0.7 acceptance criteria**
1. Two subarrays can be advanced tick-by-tick with interleaved timeline events, and a deterministic race test exists.
2. ObsReset/End/EndScan/ReleaseAllResources follow the documented simplified table and have unit tests.
3. A user can author, save and re-run a custom scenario from the UI.
4. A parameter sweep produces a results table and JSON export.
5. Every run gets a documented resilience score.
6. All v0.2–v0.6 tests and presets still pass.

### 10.3 Later roadmap (unchanged in direction)

- **v0.8:** pin a specific SKA-Low release (Helm chart/umbrella versions); verify TMC/CSP/SDP/MCCS command interfaces, obsState enums, LRC `TaskStatus`/`ResultCode`, device FQDNs and schema versions; then a **read-only** Tango adapter (device discovery, state/obsState/adminMode reads, health checks) against an explicitly allow-listed test namespace.
- **v0.9:** controlled fault injection in an isolated SKA test environment with allowlists, operator approval, bounded fault duration, audit logs, health checks and guaranteed cleanup/rollback.
- **v1.0:** stable scenario library, documentation, reports and packaging.

## 11. Safety and integration rules

- Simulation is the only implemented execution mode in v0.6.
- Never connect the application to production SKA infrastructure.
- A real adapter must be a separate, explicit implementation; never silently switch from simulation to real mode.
- Before any real fault injection: environment/target allowlists, explicit operator approval, bounded fault duration, audit logging, health checks, guaranteed cleanup.
- Prefer read-only discovery and health checks before any command execution.
- Keep the simulation deterministic and unit-testable.
- Do not label simplified states or workflows as official SKA contracts without checking the exact release documentation.

## 12. SKA interface references consulted

1. TMC SubarrayNode Low public API — https://ska-telescope.gitlab.io/ska-tmc/ska-tmc-subarraynode/developer_guide/api/public_api/low_subarray_node.html
2. SKA Tango Base Subarray Interface — https://developer.skao.int/projects/ska-tango-base/en/stable/api/subarray-interface.html
3. SDP Subarray Device — https://developer.skao.int/projects/ska-sdp-lmc/en/latest/sdp-subarray.html
4. SDP integration: accessing Tango — https://developer.skao.int/projects/ska-sdp-integration/en/latest/operation/itango.html
5. TMC Low Configure workflow — https://ska-telescope.gitlab.io/ska-tmc/ska-tmc-subarraynode/knowledge_base/commands/low/configure_command.html

Still to consult before v0.8: ska-tango-base LRC documentation (`TaskStatus`, `ResultCode`, `CheckLongRunningCommandStatus`) and the MCCS subarray/station/subarray-beam device docs for the pinned release.

## 13. Prompt for continuing in a new conversation

Attach this file and the latest project ZIP (`ska-low-chaos-builder-v0.6.zip`), then use:

> Continue the SKA-Low Chaos Testing Scenario Builder project using the attached v0.6 context file and source ZIP. First inspect the actual codebase and compare it with the context document; do not assume roadmap items are implemented. v0.6 runs on my Mac with 81 tests passing. Do the v0.6.1 housekeeping (git, README fixes, preset regression test, app.py split), then plan and implement v0.7: interleaved tick-by-tick parallel subarrays, ObsReset/End/EndScan/ReleaseAllResources, scenario authoring with save/load, parameter sweeps and resilience scoring. Keep it simulation-only, preserve all v0.2–v0.6 functionality, add tests, update the README, and provide a versioned ZIP with install instructions. Do not call any behaviour release-accurate without checking the pinned SKA-Low release documentation.

---

**Current baseline:** v0.6 source; 81 tests passing locally.
**Next action:** v0.6.1 housekeeping, then v0.7 (interleaved concurrency, lifecycle commands, authoring, sweeps, scoring).
