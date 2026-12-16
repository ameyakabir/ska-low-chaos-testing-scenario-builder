# SKA-Low Chaos Testing Scenario Builder

Version 1.1 is a simulation-first tool for controlled resilience experiments across simulated TMC, CSP, SDP and MCCS participants.

**No real SKA infrastructure is contacted.** This project does not currently invoke Tango, Kubernetes, or SKA subsystem APIs.

## State-diagram alignment (new in v1.1 maintenance update)

The supplied `State Diagram.pdf` is implemented as a separate selectable profile: `adr-obsstate`. It is deliberately **not** merged into the `ska-low-32.5.0` profile because the diagram itself warns that its INIT/OFF/ON transitions may differ from deployed implementations. The ADR profile follows the page-1 observation lifecycle: AssignResources (EMPTY → RESOURCING → IDLE), Configure (IDLE/READY → CONFIGURING → READY), Scan (READY → SCANNING), EndScan (SCANNING → READY), End (READY → IDLE), ReleaseAllResources (IDLE → RESOURCING → EMPTY), Abort (active states → ABORTING → ABORTED), and Restart (ABORTED/FAULT → RESTARTING → EMPTY).

The diagram greys out `ObsReset`/`RESETTING` and states it is not implemented in AA0.5 and AA1. Therefore `ObsReset` recovery is rejected in this profile; use the diagram's Abort/Restart recovery path. The profile also disables the pinned profile's automatic Scan end so that the diagram's explicit EndScan transition can be exercised. Existing `simplified` and `ska-low-32.5.0` profiles are preserved unchanged.

The diagram's outer `state=INIT/OFF/ON/FAULT` machine is **not** added: the ADR labels those transitions as non-definitive. The current simulator continues to model the observation `obsState` lifecycle and operational `adminMode`/`devState` gates separately. This ADR profile is a diagram-alignment simulation, not proof of deployed SKA-Low behaviour.

## Version 1.1 additions

- **Ordered LRC lifecycle events**: submitted, queued, started, abort-requested, terminal and Abort-barrier transitions have monotonic event sequence numbers and simulated timestamps.
- **Per-command timing**: queue wait, execution duration and total duration are included in command reports.
- **Protocol-shaped diagnostics**: `lrcQueue`, `lrcExecuting` and `lrcFinished` simulator snapshots plus per-command timelines. These are report structures, not Tango attributes.
- **Abort edge-case coverage**: repeated Abort, failure, hang, NOT_ALLOWED, cooperative and non-cooperative running tasks, drain barriers and per-subarray isolation.
- **UI diagnostics**: command timing tables, lifecycle event trace and protocol-shaped snapshot after a run.
- **Regression coverage**: all v0.2–v1.1 tests are run together; see the current test count below.

## Version 1.0 additions

- **Evidence-refined LRC queue model**: pinned-profile components use one ordinary worker by default, plus a reserved Abort lane. The configured queue capacity (default 32) limits outstanding submissions per simulated device instance, including queued and executing work.
- **Queue abort lifecycle**: waiting tasks become `ABORTED`; running tasks receive an abort request and remain active until they finish or cooperatively return `ABORTED`. The Abort LRC waits for normal work to drain. New submissions are rejected with `Queue is being aborted` while the abort is draining.
- **Per-subarray device executor identity**: `subarray-01:CSP` and `subarray-02:CSP` now have independent queue/abort state while retaining logical component names in reports.
- **Queue diagnostics**: reports include queued, executing, abort-requested, aborted, abort-command and per-device outstanding counts.
- **Regression coverage at v1.0**: 215 tests passed across the v0.2–v1.0 simulator suite.

### v1.0 queue semantics and evidence

The model follows the pinned ska-tango-base 1.7.0 executor implementation: `max_workers` defaults to 1; `max_executing_tasks` is one greater to accommodate an Abort task; `max_queued_tasks` defaults to 32; the input queue counter is incremented on submission and decremented when work exits; and `abort()` signals running work, aborts work that has not started, and rejects new submissions while the executor is being relaunched. See the [versioned 1.7.0 API](https://developer.skao.int/projects/ska-tango-base/en/1.7.0/api/executor.html) and [executor source](https://developer.skao.int/projects/ska-tango-base/en/1.7.0/_modules/ska_tango_base/executor/executor.html).

This is still a deterministic approximation: tasks are not real threads, and the simulator models cooperative abort through `Behaviour.abort_response` (`complete` or `aborted`).

## Version 0.9 additions

- **Optional real telmodel validation**: install `requirements-skao.txt` from the configured SKAO Python package index to enable `ska_telmodel.schema.validate(None, payload, 1)`. Without the package, the UI reports that validation is unavailable and all simulator rules continue to work. Validation is diagnostic and never calls Tango or a device.
- **Pinned-profile LRC queues**: Pinned queue semantics: 32 outstanding submissions and FIFO promotion (refined in v1.0). The simplified profile remains unchanged.
- **Abort/queue primitives**: queue abort signals running work and allows it to drain; v1.0 refines the state transitions and admission barrier.
- **CentralNode routing trace**: AssignResources and ReleaseAllResources emit an explicit route through the simulated `low-tmc/central-node/0` before leaf fan-out.
- **readyToScan quality gate**: pinned-profile Scan is blocked when `beam_locked_percent` is below `ready_to_scan_threshold` (default 80%; both are configurable in `SessionConfig`). The real BADGER test waits for `beam_locked_percent == 100`, so this configurable threshold is an approximation.
- **Regression coverage**: 208 tests pass, including v0.2–v0.8 regressions and v0.9 queue, quality-gate, route and optional-dependency tests.

## Version 0.8 additions

- **Pinned release profile `ska-low-32.5.0`** (`chaos/release/`, `SessionConfig.release_profile`). Rules are taken from the packages locked by the ska-low 32.5.0 umbrella (TMC-low 2.18.4, CSP-LMC-low 1.11.0, SDP 2.9.1, MCCS 8.2.0; ska-tango-base 1.7.0, ska-control-model 1.3.0, ska-telmodel 1.33.0) and from the BADGER and ska-low integration tests. Every rule cites its source. The default profile stays `simplified`, so v0.2–v0.7 behaviour is unchanged.
  - End allowed from IDLE; ReleaseAllResources from EMPTY; ObsReset returns a never-resourced leaf to EMPTY (a mixed IDLE/EMPTY result is reported as a failed recovery).
  - Commands not allowed in the current state or devState are QUEUED, then REJECTED with `ResultCode.NOT_ALLOWED` at execution. devState ALARM still accepts commands.
  - Tango-style command IDs (`<time>_<n>_<Command>`, deterministic), immediate returns (`[QUEUED],[id]`, Abort `[STARTED],[id]`) and a `ResultCode` on every LRC.
  - **TMC-level LRC results** (`tmc_commands`): `[0, "Command Completed"]` for every successful command including Abort, `FAILED`/`ABORTED` otherwise. Under the STUCK policy the TMC LRC never reports a result.
  - The scan **ends by itself** after `scan_duration_polls` (ADR-132); EndScan is then skipped.
  - MCCS **shares** a station/aperture between subarrays (BADGER `two_subarrays.feature`) instead of rejecting it.
  - BADGER-shaped payloads (TMC assign 4.0 / configure 4.0 / scan 4.2) with telmodel-informed rules: TMC-level rejection (interface, subarray_id, scan_id, scan_duration) before fan-out, leaf rules, an SDP `scan_type` cross-check against the execution block, and invalid CBF firmware → CSP FAULT.
- **Release mapping**: `docs/release_mapping_ska-low-32.5.0.md` (generated from `chaos/release/mapping.py`, checked by a test) compares 35 concepts across both profiles and the release. Each concept is marked match, pinned, approximated or not modelled.
- **Timed events** (`SessionConfig.events`): `abort`, `comm_loss` / `comm_restore`, `leaf_fault`, `admin_mode`, `dev_state` fired at a given session poll. Examples: Abort mid-scan, losing a subsystem mid-command, a spontaneous device FAULT (TMC aggregates it immediately under the FAULT policy, and it beats a same-tick completion).
- **Separate Abort budget** (`abort_timeout_polls`) and **partial-subsystem observations** (`observing_subsystems`, e.g. MCCS-only).
- **Parallel sweeps** (`run_interleaved_sweep`): sweep any interleaved path such as `subarrays.0.start_after_polls` or `subarrays.1.faults.0.delay_polls`. Boundaries show where the per-subarray outcome flips. Session sweeps now also cover `events.<i>.*` and `release_profile`.
- **12 v0.8 presets** (`config/v08_scenarios.json`), several mirroring specific BADGER/ska-low tests with real timings (1 poll = 1 s, TMC timeout 70 s, Abort 60 s).
- **UI**: v0.8 section with Release mapping, Presets, Timed-event session and Parallel sweep tabs. Session reports show TMC command results.

### v0.9 limitations

- The pinned profile follows ska-tango-base **base-class** rules plus behaviour observed in the BADGER tests. Component-specific logic of TMC-low / CSP-LMC / SDP / MCCS is still approximated (see the mapping).
- Optional telmodel validation depends on the external SKAO package index and has not been run in environments where that package is absent.
- Queue limits are modelled per component; the simulator does not yet expose the complete protocol-v2 `lrcQueue`, `lrcExecuting` and `lrcFinished` attributes.
- CentralNode routing is currently a simulation trace before the existing leaf fan-out, not a full CentralNode command state machine.
- The readyToScan gate uses a configurable threshold; release test behaviour waits for beam_locked_percent == 100.
- The read-only Tango adapter remains deferred and is not implemented.

## Version 0.7 additions

- **Step-wise session engine** (`chaos/session/observation.py`): `ObservationSession.steps()` is a generator that yields whenever the session needs the simulated clock to advance. `run()` drives it alone; behaviour and timelines of v0.5/v0.6 sessions are unchanged.
- **True interleaved parallel subarrays** (`chaos/parallel/coordinator.py`): `InterleavedCoordinator` drives 2+ full observation sessions in lockstep on one shared clock, LRC executor and MCCS pool. Every subarray gets gates, leaf fan-out, payload checks, Abort, recovery, lifecycle commands and late-completion tracking. Same-tick submissions are ordered by configuration; `start_after_polls` offsets a subarray. The timeline is in causal order (`global_seq`, `global_tick`), with cross-subarray checks (monotonic clock, LRC ownership, no peer Abort of another subarray's LRCs). The v0.6 `MultiSubarrayCoordinator` (sequential) is kept unchanged.
- **Lifecycle commands** as fanned-out LRCs: `EndScan`, `End`, `ReleaseAllResources`, `ObsReset`. `run_through` can now go up to `ReleaseAllResources`, with `scan_duration_polls`. New `obsreset` recovery strategy (Abort if needed → ObsReset leaves to `IDLE`, resources retained, aborting hung in-flight LRCs). ObsReset/Restart clear the simulated devState `FAULT`.
- **Simulated payload validation** (`chaos/session/payloads.py`, `payload_validation` + `payload_overrides`): placeholder JSON payloads for AssignResources/Configure/Scan with rules that turn bad payloads into `fail`/`reject` outcomes with realistic messages, e.g. CSP Configure *"Receive addresses is empty"* and *"CSP subarray configuration is undefined"*. Injected faults take precedence. **The payload schema is a placeholder, not an SKA schema.**
- **Scenario library** (`chaos/scenarios/authoring.py`): save, load, edit, delete and export session *and* interleaved scenarios in `data/custom_scenarios.json` (validated, atomic writes).
- **Parameter sweeps** (`chaos/scenarios/sweeps.py`): sweep any session field by dotted path, including `faults.0.delay_polls`, `faults.0.outcome` and `payload_overrides.Configure.csp.receive_addresses`. Cartesian product (max 500 runs), per-run outcome table, TMC-final-state counts and, for one parameter, the **boundary** where the TMC final state flips. Sweeps are saved to history.
- **Resilience score** (`chaos/scenarios/scoring.py`): 0–100 = outcome (30) + recovery (30) + consistency (20) + hygiene (20), with a component breakdown and deductions. It is deliberately separate from `passed` (did the run match its expectations). Multi-subarray runs report mean and minimum. History shows the score and a trend chart. This is a heuristic, not an SKA metric.
- **11 v0.7 presets** in `config/v07_scenarios.json` (6 session, 5 interleaved), and a regression test that runs every preset in every preset file.
- **UI**: v0.7 section with tabs: Presets, Interleaved builder, Session builder, Scenario library, Parameter sweep, Rules reference. Fixed a rerun bug where the page went blank after the first widget interaction (the legacy page is now wrapped in `render_app()`).

### Lifecycle rules (simplified, informed by ska-tango-base ObsState; not release-exact)

| Command | Accepted from | Transitional | Success state |
|---|---|---|---|
| AssignResources | EMPTY, IDLE | RESOURCING | IDLE |
| Configure | IDLE, READY | CONFIGURING | READY |
| Scan | READY | — | SCANNING |
| EndScan | SCANNING | — | READY |
| End | READY | — | IDLE |
| ReleaseAllResources | IDLE | RESOURCING | EMPTY |
| Abort | RESOURCING, IDLE, CONFIGURING, READY, SCANNING, RESETTING | ABORTING | ABORTED |
| ObsReset | ABORTED, FAULT | RESETTING | IDLE |
| Restart | ABORTED, FAULT | RESTARTING | EMPTY |

ObsReset recovery requires every leaf to reach `IDLE`, so a failure during AssignResources (leaf still `EMPTY`) needs `restart` recovery instead.

### v0.7 limitations

- Lifecycle, LRC status labels and payload rules are simulation semantics; no SKA-Low release is pinned.
- Leaf-node fan-out is still one proxy sub-branch per subsystem, not device-level CSP/PST/beam fan-out.
- `simulationMode` is not modelled; adminMode is static per run.
- Sweeps run single sessions only (not interleaved configurations).
- Abort can be triggered during the final stage (`abort="during"`) or after it, but not at an arbitrary tick during the scan duration.

## Version 0.6 additions

- **Full MCCS Subarray State Machine** (`chaos/subsystems/mccs.py` & `mccs_mode="subarray"`): MCCS participates as a full third subarray LRC branch (`EMPTY → RESOURCING → IDLE → CONFIGURING → READY → SCANNING → ABORTING → ABORTED → RESTARTING → EMPTY`) with station and subarray-beam resource pool tracking, while retaining `mccs_mode="prerequisite"` for v0.5 backwards compatibility.
- **Tango-Style Operational Gates (`AdminMode` & `DevState`)**: Per-subsystem `AdminMode` (`ONLINE`, `OFFLINE`, `ENGINEERING`, `NOT_FITTED`) and `DevState` (`ON`, `OFF`, `FAULT`, `DISABLE`) checks before accepting commands.
- **Leaf-Node Sub-Branch Fan-Out** (`leaf_node_fanout=True`): Expands CSP, SDP, and MCCS branches into sub-branches (`CSP_LEAF`, `SDP_LEAF`, `MCCS_BEAM`) so sub-branch faults propagate cleanly to parent subarray states.
- **Parallel Subarrays & Contention Modelling** (`chaos/multi_subarray/coordinator.py`): Executes 2+ concurrent SKA-Low subarrays (`subarray-01`, `subarray-02`) on a shared `SimClock`, `SimulatedLRCExecutor`, and `MCCSResourcePool` to test both fault isolation and shared station/beam resource contention.
- **6 new v0.6 scenario presets** in `config/v06_scenarios.json` plus a dedicated v0.6 UI section in `app.py`.

## Version 0.5 additions

- **End-to-end observation session** (`chaos/session/observation.py`): one shared state object runs AssignResources → Configure → Scan → Abort → recovery, so Abort and recovery act on the state the earlier stages actually produced (v0.4 seeded Abort from a fixed `SCANNING` state).
- **Asynchronous LRC executor** (`chaos/lrc/executor.py`): every CSP/SDP command is a long-running command with a deterministic command ID, `QUEUED → IN_PROGRESS → COMPLETED / FAILED / ABORTED / REJECTED` lifecycle and a `CheckLongRunningCommandStatus`-style `check_status()` poll. Progress is driven by a simulated clock, not by polling, so a command keeps running after TMC stops polling it.
- **Per-branch outcomes**: `delayed`, `hang`, `fail`, `reject`, `unavailable` (simulated `ConnectionFailed` / `TRANSIENT_ConnectFailed`, no command ID issued), on any of AssignResources, Configure, Scan, Abort or Restart. Faults can be persistent or clear after N attempts (communication restored).
- **TMC timeout budget** per branch, and a **late-completion window** that records leaves completing after TMC has already timed out (an expected-versus-actual state mismatch).
- **Abort during an in-flight command**: in-progress LRCs are marked `ABORTED` before the Abort fan-out.
- **Explicit TMC failure policy**: `FAULT` or `STUCK` (TMC remains `CONFIGURING` / `ABORTING`), reproducing both behaviours seen in integration testing.
- **Recovery strategies**: `retry` (re-issue to failed branches, only when TMC is not `FAULT` and the leaf state allows it) and `restart` (Abort if needed, then Restart leaves in `ABORTED`/`FAULT`, releasing to `EMPTY`). Recovery time is measured on the simulated clock.
- **Findings**: partial success, late completion, hung LRCs, TMC/leaf state mismatches.
- **12 scenario presets** in `config/session_scenarios.json`, each with a declared expected TMC final state (and recovery outcome where relevant).
- Session experiments are saved to SQLite history and export a JSON report (timeline, command IDs, polls, faults, expected vs. actual, recovery metrics).
- Streamlit `use_container_width` deprecation removed; `pandas` is now an explicit requirement.

### Session model rules (simplified, not release-exact)

| Command | Accepted from | Transitional | Success state |
|---|---|---|---|
| AssignResources | EMPTY, IDLE | RESOURCING | IDLE |
| Configure | IDLE, READY | CONFIGURING | READY |
| Scan | READY | — | SCANNING |
| Abort | RESOURCING, IDLE, CONFIGURING, READY, SCANNING | ABORTING | ABORTED |
| Restart | ABORTED, FAULT | RESTARTING | EMPTY |

- A leaf command that `FAILED` puts that leaf in `FAULT`. A `TIMED_OUT` branch leaves the leaf in its transitional state with the LRC still `IN_PROGRESS`. `COMMUNICATION_FAILED` leaves the leaf state untouched.
- A command sent to a leaf in a state that does not accept it is `REJECTED`.
- TMC reaches the success state only when every branch is `COMPLETED`; otherwise it follows the configured failure policy.
- The Abort command's own LRC finishes `COMPLETED`; commands interrupted by Abort finish `ABORTED`.
- MCCS remains an availability prerequisite for AssignResources/Configure, not a subarray state machine.

These rules are informed by the generic ska-tango-base subarray obsState model but are deliberately simplified. Confirm against the pinned SKA-Low release before treating any behaviour as release-accurate.

## Version 0.4 additions

- Simulation of long-running command (LRC) records with command IDs, lifecycle states, poll counts and per-command transition history.
- TMC Abort fan-out to CSP and SDP with independent downstream outcomes.
- Independent success, polling-timeout, endpoint-unavailable and command-failure injection for one downstream Abort branch.
- TMC aggregation: `ABORTED` only when both downstream branches reach `ABORTED`; otherwise the simulated TMC state becomes `FAULT`.
- Abort experiment timeline, validation checks, metrics and JSON report export.
- Existing v0.3 observation workflow and v0.2 generic scenario library remain available.

## Version 0.3 additions

- Contract-informed TMC observation workflow: AssignResources → Configure → Scan.
- CSP and SDP observation-state transitions, MCCS availability prerequisite, command sequencing and TMC failure propagation.
- Fault injection at CSP, SDP or MCCS during AssignResources, Configure or Scan.
- Workflow transition log, command outcomes, validation checks and JSON report export.
- The v0.2 generic scenario library and SQLite history remain available.

## Version 0.2 additions

- Scenario template library: CSP AssignResources communication failure, CSP Configure timeout, SDP communication loss, MCCS endpoint unavailable.
- Generic subsystem state tracking for initial, baseline, faulted and recovery phases.
- Fault impact summary showing the communication path and affected source.
- Basic detection, fault-active and recovery-request duration measurements.
- JSON experiment export and SQLite history.

The state model is intentionally generic (`READY`, `BUSY`, `FAULT`). It must not be treated as an authoritative SKA state machine. Replace or refine it using the exact SKA-Low release/interface contracts when integrating with real test environments.

## Run on macOS

```bash
unzip ska-low-chaos-builder-v1.0.zip
cd ska-low-chaos-builder-v1.0
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m streamlit run app.py
```

Open `http://localhost:8501`. Requires Python 3.10+ (tested on 3.14).

## Run tests

```bash
source .venv/bin/activate
python -m pytest -q
```

Expected result for v1.1: `224 passed` (re-run locally to confirm).

## Project structure

```text
ska-low-chaos-builder-v1.0/
├── app.py                              # Streamlit entry point
├── ui/
│   ├── legacy.py                       # v0.2-v0.6 UI sections
│   ├── v07.py                          # v0.7 UI (tabs)
│   └── v08.py                          # release mapping, timed events, parallel sweep and v1.1 LRC diagnostics
├── config/
│   ├── scenarios.json                 # v0.2 generic templates
│   ├── session_scenarios.json         # v0.5 observation presets
│   ├── v06_scenarios.json             # v0.6 MCCS and multi-subarray presets
│   ├── v07_scenarios.json             # v0.7 lifecycle, payload and interleaved presets
│   └── v08_scenarios.json             # pinned-release / BADGER-mirroring presets
├── chaos/
│   ├── adapters/, workflows/, lrc/     # existing simulation components
│   ├── session/
│   │   ├── observation.py              # end-to-end session engine
│   │   ├── lifecycle.py                # v0.7 lifecycle transition rules
│   │   └── payloads.py                 # v0.7 simulated payloads + validation rules
│   ├── multi_subarray/                 # v0.6 shared-resource coordinator
│   ├── parallel/                       # v0.7 interleaved coordinator
│   ├── release/                        # v0.8–v1.0 profiles, mapping and optional telmodel validation
│   └── scenarios/                      # authoring, sweeps and scoring
├── docs/release_mapping_ska-low-32.5.0.md   # generated mapping table
├── data/                               # local SQLite history and custom presets
└── tests/                              # v0.2-v1.0 regression and unit tests
```

## Scenario workflow

1. Choose a scenario template.
2. Configure source, target, operation, fault type, latency and timeout.
3. Run the experiment.
4. Inspect request outcomes, state history, impact analysis, metrics and events.
5. Download the JSON report.

## Version 0.3 workflow semantics and limitations

The workflow simulator runs the lifecycle up to the selected endpoint:

- `AssignResources`: TMC enters `RESOURCING`; CSP and SDP are assigned; the MCCS availability prerequisite is checked; successful assignment ends in TMC/CSP/SDP `IDLE`.
- `Configure`: after assignment, TMC enters `CONFIGURING`; CSP and SDP are configured; successful completion ends in `READY`.
- `Scan`: after Configure, CSP and SDP enter `SCANNING`, followed by TMC `SCANNING`.
- A simulated downstream command failure marks the failing participant `FAULT` and propagates `FAULT` to TMC. The simulator records the failed command and transition history.

This is a deliberately simplified orchestration model. In particular, MCCS is represented as an availability/configuration prerequisite rather than a complete MCCS subarray state machine; CSP/SDP leaf-node fan-out, long-running-command queues, Tango operational `DevState`, adminMode gates, Abort/Restart and exact JSON schema validation are not fully implemented. Do not interpret the model as a release-exact device contract.

### Contract references consulted

- [TMC SubarrayNode Low public API](https://ska-telescope.gitlab.io/ska-tmc/ska-tmc-subarraynode/developer_guide/api/public_api/low_subarray_node.html) — command surface and long-running command behaviour.
- [SKA Tango Base Subarray Interface](https://developer.skao.int/projects/ska-tango-base/en/stable/api/subarray-interface.html) — common observation-state expectations for AssignResources and Configure.
- [SDP Subarray Device](https://developer.skao.int/projects/ska-sdp-lmc/en/latest/sdp-subarray.html) — SDP AssignResources, Configure, Scan and related commands.
- [SDP integration: accessing Tango](https://developer.skao.int/projects/ska-sdp-integration/en/latest/operation/itango.html) — example AssignResources → Configure → Scan sequence and observed states.
- [TMC Low Configure workflow](https://ska-telescope.gitlab.io/ska-tmc/ska-tmc-subarraynode/knowledge_base/commands/low/configure_command.html) — Low Configure orchestration and readiness prerequisites.

### Version 0.4 LRC and Abort model

The LRC simulator starts with a seeded observation in which TMC, CSP and SDP are `SCANNING`. TMC enters `ABORTING` and independently issues simulated Abort commands to CSP and SDP. Each command receives a generated command ID and is polled until a terminal result or the configured maximum poll count. Successful downstream commands reach `ABORTED`. A timeout, unavailable endpoint or simulated command failure reaches `FAILED` in the LRC record and `FAULT` in that component's simplified subsystem state. TMC reaches `ABORTED` only when both CSP and SDP reach `ABORTED`; otherwise it reaches `FAULT`.

Polling is deterministic and fast: the configured poll interval is recorded as experiment configuration but no wall-clock sleep is performed. This keeps local tests repeatable. The simulator does not implement Tango `SubmitLongRunningCommand` or `CheckLongRunningCommandStatus` calls, and the LRC state labels are generic simulation states, not asserted release-specific Tango result codes. Confirm exact command names, result tuple/schema, status values, and Abort semantics against the selected SKA-Low release before building a real adapter.

The simulator does not pin interface schema versions. Resolve the schema/interface URLs from the exact SKA-Low deployment release and its Helm values before implementing a real adapter.

## Current simulation behaviour

A directed in-process link models communication from the source subsystem to the target. A successful request leaves the source in `READY`; an unsuccessful request leaves it in `FAULT`. The target's internal state is not modified by a link-level fault. Recovery is verified by a successful request after restoring the simulated link.

Latency mode only causes a failure when injected latency exceeds the configured request timeout.

## Safety boundaries and next steps

- Simulation is the only implemented execution mode.
- Do not connect this application to production systems.
- A future real adapter must require explicit environment and target allowlists, operator approval, bounded fault duration, audit logging, health checks and guaranteed cleanup.
- Validate subsystem command semantics and state transitions against the exact SKA-Low release before real integration.
- Tango and Kubernetes adapters are future work, not implemented in this version. All LRC, Abort, session and parallel features are simulation-only.
- The v0.7 lifecycle, payload and scoring rules are illustrative and are not release-pinned Tango contracts.
- Still not modelled: official release-specific JSON schemas, real Tango/Kubernetes calls, `simulationMode`, and true device-level fan-out.
- Dish and SKA-Mid remain outside the current project scope.
