# SKA-Low Chaos Testing Scenario Builder — Project Context (to v0.9)

**Last updated:** 3 December 2026  
**Current project version:** v0.9  
**Baseline:** attached v0.8 project; all prior features and presets retained.  
**Status:** `python -m pytest -q` → **208 passed** in the current build.

## Goal and safety boundaries

Local Python + Streamlit, simulation-first SKA-Low TMC/CSP/SDP/MCCS resilience scenario builder. No real Tango, Kubernetes or SKA calls are made. The optional telmodel validator validates local payload dictionaries only; it does not connect to devices. A read-only Tango adapter remains deferred.

## v0.9 additions

1. **Optional telmodel validation** (`chaos/release/telmodel_validation.py`): dynamically imports `ska_telmodel.schema.validate`; validates pinned AssignResources, Configure and Scan payloads with `validate(None, payload, 1)`. If `ska-telmodel` is not installed, reports a clear unavailable/skipped state. Optional dependency is in `requirements-skao.txt` (`ska-telmodel==1.33.0`); use the configured SKAO package index to install it. The normal requirements remain public/default and do not force the SKAO index.
2. **LRC queue semantics** (`chaos/lrc/executor.py`): pinned profile enables per-component FIFO queues with 32 waiting and 2 executing; queue overflow returns REJECTED; `queue_snapshot()` exposes queued/executing/completed/rejected counts; `abort_queued()` rejects waiting work with `Queue is being aborted` without changing already executing tasks. Simplified profile keeps legacy unbounded/immediate execution behaviour.
3. **CentralNode route trace** (`chaos/subsystems/central_node.py`): AssignResources and ReleaseAllResources record a route via `low-tmc/central-node/0` before existing leaf fan-out. This is a simulation trace, not a full CentralNode device state machine.
4. **readyToScan gate**: pinned Scan checks `beam_locked_percent` against `ready_to_scan_threshold` (default 80). Both are SessionConfig fields; below threshold TMC rejects Scan before fan-out. BADGER test evidence waits for 100%, so the configurable 80% default is explicitly an approximation.
5. Session report metrics include `lrc_queue` snapshot. v0.8 release mapping updated to reflect v0.9 implementation.

## Regression and validation

- v0.8 baseline before changes: 202 tests passed.
- v0.9 current suite: 208 tests passed.
- New tests cover queue limits/FIFO promotion, queue overflow, aborting queued work while running work completes, graceful absence of optional telmodel, readyToScan rejection, and CentralNode route traces.
- Run `python -m pytest -q`; start UI with `python -m streamlit run app.py`.

## Known gaps / next work

- Optional telmodel validation was not executed against the SKAO package in this environment; install the optional dependency to exercise it.
- Queue implementation approximates the executor semantics per component. Complete queue lifecycle attributes and exact abort-event semantics remain future work.
- CentralNode is a traceable routing abstraction, not a full independent command executor/state machine.
- Quality monitor uses a configurable threshold; exact release gate is beam_locked_percent == 100.
- Component-specific TMC-low/CSP-LMC/SDP/MCCS logic remains approximated by generic leaf models.
- Read-only Tango adapter remains deferred pending explicit user approval and a named allow-listed test environment. No real fault injection is implemented.

## Continuation prompt

Continue from v0.9. Run the full tests first and preserve all prior behaviour. Next, deepen CentralNode command execution and readyToScan quality-monitor semantics, validate actual telmodel schemas in an SKAO-index-enabled environment, and refine queue abort handling against ska-tango-base 1.7.0. Keep simulation-only unless explicitly approved otherwise.
