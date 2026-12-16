# SKA-Low Chaos Testing Scenario Builder — Project Context (to v0.8)

**Document purpose:** Handover/context file for continuing this project in a future AI-assistant conversation.
**Last updated:** 2 December 2026
**Current project version:** v0.8
**Supersedes:** `SKA_Low_Chaos_Builder_Project_Context_v0.7.md`
**Status:**
- `python -m pytest -q` → **202 passed** (Python 3.14, macOS).
- The headless Streamlit `AppTest` smoke test passed all 36 v0.7 + v0.8 UI checks: every preset, the builders, the library, sweeps, timed events and the release mapping.

## 1. Goal and boundaries

A local Python + Streamlit, simulation-first scenario builder for SKA-Low TMC/CSP/SDP/MCCS resilience experiments. SKA-Low only. **No real Tango, Kubernetes or SKA calls are made.** v0.8 pins the simulator to a real release *on paper* (rules and citations), not by connecting to one.

## 2. Version history

| Version | Main additions |
|---|---|
| v0.2–v0.4 | Generic scenarios, TMC workflow, seeded Abort LRC |
| v0.5 | Async LRC executor, end-to-end session, FAULT/STUCK policies, retry/restart |
| v0.6 | MCCS subarray + resource pool, AdminMode/DevState gates, leaf fan-out, sequential multi-subarray |
| v0.7 | Step-wise engine, interleaved subarrays, lifecycle + ObsReset, payload faults, library, sweeps, scoring |
| **v0.8** | Pinned `ska-low-32.5.0` profile, release mapping, timed events, parallel sweeps, TMC-level LRC results, BADGER-mirroring presets |

## 3. The pinned release and how it was established

The pin comes from the user's local checkouts. These are read-only references; nothing in them was modified.
- `~/ska-low/ska-low`: umbrella **32.5.0**, commit 697d53e3 of 2026-11-24.
- `~/rel-3079/ska-sw-integration-testing-badger`: HEAD d7a98b1c.

| Component | Version | Source |
|---|---|---|
| ska-low umbrella | 32.5.0 | ska-low `charts/ska-low/Chart.yaml` |
| ska-tmc-low | 2.18.4 (BADGER HEAD pins 2.19.0-rc.2) | umbrella Chart.yaml; BADGER `charts/ska-low-sw-test/Chart.yaml:33-34` |
| ska-csp-lmc-low / ska-low-cbf | 1.11.0 / 2.3.2 | umbrella Chart.yaml |
| ska-sdp / ska-low-mccs / ska-pst | 2.9.1 / 8.2.0 / 3.0.0 | umbrella Chart.yaml |
| ska-tango-base | chart 1.3.1, python **1.7.0** | umbrella Chart.yaml; `uv.lock` |
| ska-control-model / ska-telmodel / pytango | **1.3.0** / **1.33.0** / 10.3.1 | umbrella `uv.lock` |

**Semantics were read from the actual wheels** (ska_control_model 1.3.0, ska_tango_base 1.7.0, ska_telmodel 1.33.0). They were downloaded from the SKAO artefact repository into a scratch folder and read; nothing was installed. Real TMC behaviour was read from the BADGER `tests/low_new` suite and the ska-low tests and notebooks. Every rule in the pinned profile cites a file and line range.

## 4. v0.8 features

### 4.1 Release profiles (`chaos/release/profiles.py`)

Set with `SessionConfig.release_profile`: `"simplified"` (default; the v0.7 rules, unchanged) or `"ska-low-32.5.0"`.

What the pinned profile changes:

**Base-class rules (ska-tango-base / ska-control-model)**
- End is allowed from IDLE or READY; ReleaseAllResources from EMPTY or IDLE.
- ObsReset sends a leaf that never held resources to EMPTY (RESETTING_EMPTY). A mixed IDLE/EMPTY result counts as a failed recovery and produces a finding.
- A command blocked by obsState or devState is QUEUED first, then REJECTED with `NOT_ALLOWED` when it executes. devState ON or ALARM accepts commands.
- Command IDs have the tango shape `<time>_<n>_<Command>` (deterministic synthetic epoch).
- Immediate return is `[QUEUED],[id]`; Abort returns `[STARTED],[id]`. Every LRC carries a ResultCode.
- Abort result messages follow tango-base.

**Behaviour observed in the BADGER tests**
- TMC LRC result `[0, "Command Completed"]` for all commands, including Abort.
- Scans auto-end after their duration (ADR-132), so EndScan is skipped.
- MCCS shares a station/aperture between subarrays instead of rejecting it.
- Device FQDNs are recorded in `profile.device_fqdns`.

**Payloads**
- BADGER-shaped payloads: TMC assign 4.0, configure 4.0, scan 4.2.
- Telmodel-informed rules: TMC-level reject before fan-out; SDP `scan_type` must exist in the execution block; invalid CBF firmware → CSP FAULT.
- The pinned set has no receive-address rule, because TMC doesn't send receive addresses to CSP.

### 4.2 Release mapping

`chaos/release/mapping.py` generates `docs/release_mapping_ska-low-32.5.0.md` (a test keeps the two in sync).

It compares 35 concepts across both profiles and the release: **8 match, 12 pinned, 10 approximated, 5 not modelled**. The UI has a Release mapping tab with a status filter and Markdown download.

### 4.3 Engine additions (`chaos/session/observation.py`)

**Timed events** (`events: [{at_poll, action, target, value}]`)
- Actions: `abort`, `comm_loss`, `comm_restore`, `leaf_fault`, `admin_mode`, `dev_state`.
- `at_poll` counts session ticks, including any start offset. Events fire only while the session is still advancing.
- The report includes the counts `timed_events_fired` and `timed_events_pending`.

Event behaviour:
- **`comm_loss`:** new submissions fail with COMMUNICATION_FAILED. Polls report "ConnectionFailed (communication lost)" while the device-side LRC keeps running.
- **`leaf_fault`:** in-flight LRCs on that leaf go FAILED and the leaf goes FAULT. Under the FAULT policy TMC aggregates to FAULT immediately. A fault on the same tick as a completion wins.

**Other additions**
- **`abort_timeout_polls`:** a separate TMC budget for Abort (the real chart uses 60 s, versus 70 s for other commands).
- **`observing_subsystems`:** e.g. `["MCCS"]` for an MCCS-only observation. Configure, Scan, EndScan and End go only to these leaves; the rest stay IDLE and the consistency check accounts for that.
- **`tmc_commands`:** in the report: a TMC-level LRC record per command (immediate return, status, result).

### 4.4 Parallel sweeps (`chaos/scenarios/sweeps.py`)

`run_interleaved_sweep(ParallelRunConfig, {path: values})` accepts paths such as `subarrays.<i>.start_after_polls`, `subarrays.<i>.faults.<j>.delay_polls`, `subarrays.<i>.events.<j>.at_poll` and `timeout_polls`.

Rows report per-subarray TMC final states, the station map and mean/min scores. Boundaries show where the combined outcome flips.

The path walker is now generic: it validates list indices and known keys, and allows free-form keys only under the override dicts. Session sweeps can also vary `events.*` and `release_profile`.

### 4.5 v0.8 presets (`config/v08_scenarios.json`, 12)

Pinned sessions:
1. Nominal lifecycle with a 10 s auto-ending scan → `EMPTY`.
2. BADGER `mccs_fault_injection`: MCCS OFF → Configure → FAULT → Restart → `EMPTY`.
3. CSP Configure takes 75 s against TMC's 70 s timeout → `FAULT`, then a late completion.
4. SDP Abort takes 65 s against TMC's 60 s Abort timeout → `FAULT`.
5. Timed Abort 8 s into a 15 s scan → `ABORTED`.
6. Invalid CSP firmware with STUCK policy → TMC stuck `CONFIGURING`, its LRC with no result.
7. TMC rejects a Mid interface URI → stays `IDLE`.
8. SDP `scan_type` not in the execution block → `FAULT`.
9. MCCS-only observation → `READY`, CSP and SDP stay `IDLE`.

Pinned interleaved:

10. Shared station across two subarrays → both `IDLE`.
11. Abort subarray-01 while subarray-02 configures.
12. Subarray-01 aborts mid-scan while subarray-02 loses CSP contact.

## 5. Architecture delta (v0.8)

```text
chaos/release/{__init__,profiles,mapping}.py   # NEW: profiles + mapping
chaos/session/observation.py                   # profiles, events, TMC LRCs, auto-end, observing subsets
chaos/session/payloads.py                      # profile-aware payload sets (simplified + pinned)
chaos/lrc/executor.py                          # not_allowed outcome, ResultCodes, immediate returns, tango IDs, fail()
chaos/subsystems/mccs.py                       # DevState.ALARM, non-exclusive station sharing
chaos/parallel/coordinator.py                  # single profile per run, profile-styled executor
chaos/scenarios/sweeps.py                      # generic paths, run_interleaved_sweep
config/v08_scenarios.json, docs/release_mapping_ska-low-32.5.0.md
ui/v08.py (+ ui/v07.py shows TMC command results), tests/test_v08.py
```

Git status:
- The v0.8 folder is a copy of the v0.7 repository; tags `v0.6` and `v0.7` point to the first-pass commits.
- The v0.7 completion and all v0.8 work are **uncommitted** in this folder.
- The v0.7 folder also still holds its own uncommitted completion.

## 6. Run and test

```bash
cd ska-low-chaos-builder-v0.8
python3 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip && pip install -r requirements.txt
python -m pytest -q             # expected: 202 passed
python -m streamlit run app.py
```

## 7. Known gaps (from the mapping's "approximated" and "not modelled" rows)

- Component-specific TMC-low / CSP-LMC / SDP / MCCS logic is approximated by a generic leaf model.
- Real `ska_telmodel.schema.validate` is not run. Payload rules are simulator rules shaped after telmodel and the BADGER data.
- No LRC queue limits (32 queued / 2 executing, "Queue is being aborted"), and no running-task abort semantics: the simulator aborts immediately.
- Assign/Release are not routed via the CentralNode. No `readyToScan` gate (quality monitor `beam_locked_percent`).
- ObsReset exists only in the deprecated legacy tango-base API. The Low tests recover with Abort → Restart.
- The v0.7 simplified-profile station-race presets model a hazard that the pinned profile (and BADGER) don't show.

## 8. Proposed next steps (v0.9)

1. **Optional real telmodel validation.** Add an extra requirement (`ska-telmodel==1.33.0` from the SKAO index). When it is importable, run `ska_telmodel.schema.validate(None, payload, 1)` on the pinned payloads and show the results next to the simulator rules.
2. **LRC queue semantics.** Model the 32 queued / 2 executing limits, REJECTED when full, "Queue is being aborted", and running tasks finishing after the abort event.
3. **CentralNode routing and readyToScan.** Send Assign/Release through a simulated CentralNode, and gate Scan on `readyToScan`.
4. **Read-only Tango adapter, separate and opt-in.** Discovery plus state/obsState/adminMode and `longRunningCommandResult` reads, using `profile.device_fqdns`, against an explicitly allow-listed test namespace only. It needs the user's explicit approval and a target environment.
5. **Housekeeping.** Commit v0.7 and v0.8 (tag them), add CI (pytest + AppTest smoke), and retire the v0.3/v0.4 simulators.

## 9. Safety and integration rules

- Simulation is the only execution mode. Never connect to production SKA infrastructure.
- Real adapters must be separate and explicit; never switch silently from simulation.
- Before any real fault injection, require allowlists, operator approval, bounded duration, audit logs, health checks and guaranteed cleanup.
- Read-only first. Cite the pinned release for any behaviour described as release-accurate.

## 10. Continuation prompt

> Continue the SKA-Low Chaos Testing Scenario Builder from the attached v0.8 source and this context file. Run `python -m pytest -q` first (expect 202 passed) and read `docs/release_mapping_ska-low-32.5.0.md`. Plan v0.9 from section 8, starting with optional real telmodel validation and LRC queue semantics. Keep everything simulation-only unless I explicitly approve a read-only adapter and name a target environment; preserve v0.2–v0.8 behaviour; add tests; update the README, the mapping and this context file.
