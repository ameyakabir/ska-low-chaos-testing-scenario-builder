# SKA-Low Chaos Testing Scenario Builder — Project Context (to v0.7)

**Document purpose:** Handover/context file for continuing this project in a future AI-assistant conversation.
**Last updated:** 2 December 2026
**Current project version:** v0.7 (complete)
**Supersedes:** the earlier v0.7 context (first-pass v0.7) and `SKA_Low_Chaos_Builder_Project_Context_v0.6.md`
**Status:** `python -m pytest -q` → **152 passed** (Python 3.14, macOS). Headless Streamlit `AppTest` smoke test ran every v0.7 preset, the builders, library, sweeps and all v0.2–v0.6 sections without errors.

## 1. Goal and boundaries

A local Python + Streamlit, simulation-first scenario builder for SKA-Low TMC, CSP, SDP and MCCS resilience experiments. Dish and SKA-Mid are out of scope. No real Tango, Kubernetes or SKA infrastructure calls are implemented.

## 2. How v0.7 was built (history)

1. A **first-pass v0.7** was committed on 2 Dec 2026 (git tag `v0.7`, 96 tests). It included:
   - a separate, simplified interleaved runner;
   - an atomic `LifecycleSimulator` with invented obsStates (`ENDING`, `ENDING_SCAN`, `RELEASING`);
   - check-rate scoring;
   - sweeps over 5 fixed fields;
   - a basic scenario repository;
   - the `ui/` split.
2. **v0.7 completion** (this document) builds on that commit and finishes what its own notes listed as next work. These changes are **in the working tree, uncommitted**, so they can be reviewed with `git diff v0.7`.

## 3. Version history (summary)

| Version | Main additions |
|---|---|
| v0.2 | 4 generic templates, generic READY/BUSY/FAULT states, impact analysis, JSON export, SQLite history |
| v0.3 | TMC Assign → Configure → Scan workflow; MCCS prerequisite |
| v0.4 | Seeded Abort LRC simulator (`chaos/lrc/abort.py`) |
| v0.5 | Async LRC executor + `SimClock`; end-to-end session (Assign → Configure → Scan → Abort → recovery); FAULT/STUCK policies; retry/restart; 12 presets |
| v0.6 | Full MCCS subarray branch + resource pool; AdminMode/DevState gates; leaf-node sub-branch fan-out; sequential multi-subarray coordinator; 6 presets |
| v0.7 | Step-wise engine; true interleaved subarrays; LRC-based lifecycle commands + ObsReset recovery; scan duration/start offset; simulated payload faults; scenario library; generic sweeps with boundary detection; component resilience score; 11 presets; UI tabs; rerun bug fix |

## 4. Architecture (v0.7)

```text
ska-low-chaos-builder-v0.7/            (git repo; tags v0.6, v0.7)
├── app.py                             # calls ui.legacy.render_app()
├── ui/legacy.py                       # v0.2–v0.6 sections + history, wrapped in render_app()
├── ui/v07.py                          # v0.7 tabs
├── config/{scenarios,session_scenarios,v06_scenarios,v07_scenarios}.json
├── chaos/
│   ├── lrc/executor.py                # SimClock, SimulatedLRCExecutor (Behaviour.reason → failure message)
│   ├── session/observation.py         # step-wise ObservationSession (core engine)
│   ├── session/lifecycle.py           # LIFECYCLE rules table + LifecycleSimulator (illustrative)
│   ├── session/payloads.py            # placeholder payloads + validation rules
│   ├── subsystems/mccs.py             # MCCS model, gates, resource pool
│   ├── multi_subarray/coordinator.py  # v0.6 sequential coordinator (unchanged)
│   ├── parallel/coordinator.py        # v0.7 InterleavedCoordinator on step-wise sessions
│   └── scenarios/{authoring,sweeps,scoring}.py
├── data/                              # experiments.db (history), custom_scenarios.json (library, git-ignored)
└── tests/                             # 152 tests incl. test_v07.py, test_v07_engine.py
```

## 5. v0.7 features in detail

### 5.1 Step-wise engine

`ObservationSession.steps()` is a generator. It yields each time it needs one clock tick: during polling, the late-observation window, the start offset and the scan duration. The final report is its return value, also stored on `session.report`.
- `run()` drives it with the session's own executor.
- `execute_lifecycle(cmd)` runs one lifecycle command after `run()`.
- v0.5/v0.6 timelines and results are unchanged.

### 5.2 Interleaved parallel subarrays

`InterleavedCoordinator(ParallelRunConfig(subarrays, timeout_polls=None, poll_interval_ms, total_mccs_stations, total_mccs_beams))`:
- **Scheduling:** in each round, every running session is resumed once, in configuration order, until it next yields. Then the shared clock ticks once.
- **Behaviour:** each subarray is a full session (gates, fan-out, payloads, Abort, recovery, lifecycle, late completion).
- **Offsets:** `start_after_polls` delays a subarray's first command.
- **Report:**
  - per-subarray session reports (with `completed_stages`);
  - one causal timeline with `global_seq` and `global_tick`;
  - cross-subarray checks: monotonic clock, each LRC owned by exactly one subarray, and no subarray aborting a peer's LRC;
  - mean and minimum resilience score.

### 5.3 Lifecycle (simplified, informed by ska-tango-base ObsState)

| Command | Accepted from | Transitional | Success |
|---|---|---|---|
| EndScan | SCANNING | — | READY |
| End | READY | — | IDLE |
| ReleaseAllResources | IDLE | RESOURCING | EMPTY (MCCS resources released) |
| ObsReset | ABORTED, FAULT | RESETTING | IDLE (resources kept) |

- `run_through` accepts any stage up to `ReleaseAllResources`.
- `recovery="obsreset"`: Abort if needed, then abort any hung in-flight LRCs and the abortable leaves, then ObsReset the ABORTED/FAULT leaves. It succeeds only if every leaf reaches IDLE, so use `restart` for failures during AssignResources.
- A direct `execute_lifecycle("ObsReset")` is rejected unless TMC is ABORTED/FAULT.
- ObsReset (→ IDLE) and Restart (→ EMPTY) clear the simulated devState FAULT. The MCCS model's devState is kept in sync.

### 5.4 Payload faults (placeholder schema `sim-payload/0.1`)

Enabled with `payload_validation=True`. `payload_overrides` is deep-merged into the default payloads. Rules:

| Command | Component | Rule | If violated |
|---|---|---|---|
| AssignResources | CSP | `csp.subarray_config_defined` is true | **fail** — "CSP subarray configuration is undefined" |
| AssignResources | SDP | `sdp.execution_block_id` is non-empty | reject |
| AssignResources | SDP | `sdp.processing_blocks` is non-empty | reject |
| Configure | CSP | `csp.receive_addresses` is non-empty | **fail** — "Receive addresses is empty" |
| Configure | CSP | `csp.config_id` is non-empty | reject |
| Configure | SDP | `sdp.scan_type` is non-empty | reject |
| Configure | MCCS | `mccs.subarray_beams` is non-empty | reject |
| Scan | CSP/SDP/MCCS | `scan_id` is a positive integer | reject |

Explicitly injected faults take precedence over payload rules.

### 5.5 Scenario library, sweeps and scoring

- **`ScenarioRepository`:** `save(name, cfg, kind="session"|"parallel")`, `load`, `load_parallel`, `entry`, `names`, `delete`. Entries are validated and written atomically. Older entries without a `kind` field load as sessions.
- **`run_parameter_sweep(base, {path: [values]})`:**
  - Paths can be any top-level field, `faults.<i>.<field>`, or `payload_overrides.<cmd>.<...>` (also `admin_modes.X` and `dev_states.X`).
  - Runs the Cartesian product, capped at 500 runs.
  - A run with an invalid value gets an error on its row instead of stopping the sweep.
  - Returns `results`, `summary` (TMC-final counts, score range) and, for single-parameter sweeps, `boundaries`.
  - The report is history-compatible.
- **`resilience_score(report)`:** outcome (30) + recovery (30) + consistency (20) + hygiene (20), with a component breakdown and deductions.
  - Kept separate from `passed`.
  - Multi-subarray runs report mean, minimum and per-subarray scores.
  - v0.2–v0.4 reports fall back to the check-pass-rate method.
  - This is a heuristic, not an SKA metric.

### 5.6 v0.7 presets (`config/v07_scenarios.json`)

Session:
1. Full lifecycle with scan duration → `EMPTY`
2. Receive addresses empty → TMC stuck `CONFIGURING`
3. Receive addresses empty → `FAULT` → ObsReset → `IDLE`
4. CSP subarray configuration undefined → Restart → `EMPTY`
5. CSP EndScan hang → ObsReset aborts the hung LRC → `IDLE`
6. MCCS ReleaseAllResources fails → stations stay allocated (`FAULT`)

Interleaved:

7. Station race, subarray-01 wins
8. Race reversed by a start offset (subarray-02 wins)
9. Abort subarray-01 while subarray-02 is still configuring
10. Restart on subarray-01 frees stations that subarray-02 then claims
11. Hung LRC in subarray-01 does not affect subarray-02's Abort

### 5.7 UI

The v0.7 section has six tabs: Presets, Interleaved builder, Session builder, Scenario library (run/edit/save/delete/export), Parameter sweep (pivot tables, boundary, score chart) and Rules reference.

History shows a resilience score column and a trend chart.

**Bug fixed:** the first-pass split ran the legacy page at import time, so every rerun after the first widget interaction rendered a blank page. It is now wrapped in `render_app()`.

## 6. Run and test

```bash
cd ska-low-chaos-builder-v0.7
python3 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip && pip install -r requirements.txt
python -m pytest -q             # expected: 152 passed
python -m streamlit run app.py  # http://localhost:8501
```

## 7. Known gaps

- No SKA-Low release is pinned. State rules, LRC labels (`QUEUED/IN_PROGRESS/COMPLETED/...`) and payload rules are simulation semantics.
- Fan-out is one proxy sub-branch per subsystem, not device-level CSP/PST/beam devices.
- `simulationMode` is not modelled, and adminMode is static per run.
- Sweeps cover single sessions only; interleaved sweeps are not supported.
- Abort cannot be triggered at an arbitrary tick (e.g. mid-scan-duration); only during the final stage or after it.
- The v0.6 sequential `MultiSubarrayCoordinator` is still used by the v0.6 UI and presets; interleaved is the v0.7 path.
- The v0.3 workflow and v0.4 Abort simulators are legacy duplicates of engine behaviour.

## 8. Next steps (proposed v0.8)

1. **Pin a release:** choose the SKA-Low umbrella/Helm versions. Record TMC/CSP/SDP/MCCS device FQDNs, obsState enums, the ska-tango-base LRC `TaskStatus`/`ResultCode` and `CheckLongRunningCommandStatus` semantics, and telmodel schema versions. Map the simulator's labels to them and flag every difference.
2. **Schema-backed payloads:** replace `sim-payload/0.1` with schema validation for the pinned release, keeping the fault-rule mechanism.
3. **Timed fault events:** Abort, communication loss, adminMode/devState changes and simulationMode toggles at arbitrary ticks, including mid-scan.
4. **Interleaved sweeps:** sweep start offsets and delays across subarrays to map race windows.
5. **Read-only Tango adapter** (separate module, explicit opt-in): discovery plus state/obsState/adminMode reads against an allow-listed test namespace only.
6. **Housekeeping:** retire or wrap the v0.3/v0.4 simulators, move legacy UI sections into per-version modules, and add CI (`pytest` + `AppTest` smoke).

## 9. Safety and integration rules

- Simulation is the only execution mode. Never connect to production SKA infrastructure.
- Real adapters must be separate and explicit; never switch silently from simulation.
- Before any real fault injection, require allowlists, operator approval, bounded duration, audit logs, health checks and guaranteed cleanup/rollback.
- Prefer read-only discovery first. Keep the simulation deterministic and unit-tested.
- Do not describe simplified behaviour as release-accurate without checking the pinned release documentation.

## 10. Continuation prompt

> Continue the SKA-Low Chaos Testing Scenario Builder from the attached v0.7 source and this context file. First run `python -m pytest -q` (expect 152 passed) and inspect the code; do not assume roadmap items exist. Plan and implement v0.8, starting with pinning a specific SKA-Low release and mapping the simulator's obsStates, LRC statuses and payloads against it, then timed fault events and interleaved sweeps. Keep everything simulation-only unless I explicitly approve a read-only adapter, preserve all v0.2–v0.7 behaviour, add tests, update the README and this context file.
