"""v0.8 Streamlit section: release profile & mapping, timed events, parallel sweeps, presets.
Simulation only."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from chaos.parallel import InterleavedCoordinator, ParallelRunConfig
from chaos.release import PROFILES, SKA_LOW_32_5_0
from chaos.release.mapping import mapping_markdown, mapping_rows, status_counts
from chaos.release.telmodel_validation import validate_pinned_payloads
from chaos.session.payloads import PINNED_PAYLOADS
from chaos.scenarios.sweeps import run_interleaved_sweep
from chaos.session import ObservationSession, SessionConfig
from chaos.session.observation import EVENT_ACTIONS, STAGES
from ui.v07 import (_fault_editor, _faults_from_editor, _parse_values, _run_and_store, _show_result)

PRESETS_FILE = Path("config/v08_scenarios.json")
EVENT_COLUMNS = ["at_poll", "action", "target", "value"]
EVENT_TARGETS = ["", "TMC", "CSP", "SDP", "MCCS", "CSP_LEAF", "SDP_LEAF", "MCCS_BEAM"]
EVENT_VALUES = ["", "ONLINE", "OFFLINE", "ENGINEERING", "NOT_FITTED", "ON", "OFF", "FAULT", "DISABLE", "ALARM"]


def _events_from_editor(df: pd.DataFrame) -> list[dict[str, Any]]:
    events = []
    for r in df.to_dict("records"):
        if pd.isna(r.get("action")) or pd.isna(r.get("at_poll")):
            continue
        target = r.get("target") if isinstance(r.get("target"), str) and r.get("target") else None
        value = r.get("value") if isinstance(r.get("value"), str) and r.get("value") else None
        events.append({"at_poll": int(r["at_poll"]), "action": str(r["action"]), "target": target, "value": value})
    return events


def _events_editor(key: str, rows: list[dict[str, Any]] | None = None) -> pd.DataFrame:
    return st.data_editor(
        pd.DataFrame(rows or [], columns=EVENT_COLUMNS), num_rows="dynamic", width="stretch", hide_index=True,
        key=key, column_config={
            "at_poll": st.column_config.NumberColumn("At poll", min_value=0, default=1, required=True),
            "action": st.column_config.SelectboxColumn("Action", options=list(EVENT_ACTIONS), required=True),
            "target": st.column_config.SelectboxColumn("Target", options=EVENT_TARGETS),
            "value": st.column_config.SelectboxColumn("Value (admin_mode / dev_state)", options=EVENT_VALUES),
        })



def _show_lrc_diagnostics(report: dict[str, Any] | None) -> None:
    """Render v1.1 simulator lifecycle diagnostics when a run is available."""
    if not report:
        return
    diagnostics = report.get("lrc_diagnostics") or {}
    if not diagnostics:
        return
    st.subheader("v1.1 · LRC lifecycle diagnostics")
    st.caption("Simulator-only event trace and protocol-shaped views; these are not Tango attributes.")
    metrics = report.get("metrics", {})
    queue = metrics.get("lrc_queue", {})
    if queue:
        cols = st.columns(5)
        for col, label, value in zip(
            cols, ["Queued", "Executing", "Outstanding", "Aborted", "Rejected"],
            [queue.get("queued", 0), queue.get("executing", 0), queue.get("outstanding", 0),
             queue.get("aborted", 0), queue.get("rejected", 0)],
        ):
            col.metric(label, value)
    commands = list(report.get("commands", []))
    if not commands and report.get("subarrays"):
        commands = [command for sub in report["subarrays"].values()
                    for command in sub.get("commands", [])]
    if commands:
        columns = ["command_id", "component", "executor_key", "command", "state",
                   "queue_wait_ms", "execution_duration_ms", "total_duration_ms"]
        st.write("**Command timing**")
        st.dataframe(pd.DataFrame([{k: c.get(k) for k in columns} for c in commands]),
                     width="stretch", hide_index=True)
    events = diagnostics.get("lifecycle", {}).get("events", [])
    if events:
        st.write("**Lifecycle event trace**")
        st.dataframe(pd.DataFrame([{
            "seq": e.get("sequence"), "time_ms": e.get("sim_time_ms"),
            "event": e.get("event"), "command": e.get("command"),
            "component": e.get("component"), "executor_key": e.get("executor_key"),
            "command_id": e.get("command_id"),
        } for e in events]), width="stretch", hide_index=True)
    with st.expander("Protocol-shaped simulator snapshot"):
        st.json(diagnostics.get("protocol_snapshot", {}), expanded=False)


def _tab_release() -> None:
    p = SKA_LOW_32_5_0
    st.write(f"**Pinned profile:** `{p.key}` — {p.title}")
    c1, c2 = st.columns([1, 2])
    with c1:
        st.dataframe(pd.DataFrame([{"component": k, "version": v} for k, v in p.versions.items()]),
                     width="stretch", hide_index=True)
    with c2:
        counts = status_counts()
        cols = st.columns(len(counts))
        for col, (k, v) in zip(cols, counts.items()):
            col.metric(k, v)
        st.caption("match = already like the release · pinned = follows the release under the pinned profile · "
                   "approximated = simpler than the release · not modelled = absent")
    status = st.selectbox("Filter by status", ["(all)", *counts], key="v08_map_status")
    st.dataframe(pd.DataFrame(mapping_rows(None if status == "(all)" else status)), width="stretch", hide_index=True)
    with st.expander("Rule sources cited by the pinned profile"):
        st.dataframe(pd.DataFrame([{"rule": k, "source": v} for k, v in p.sources.items()]),
                     width="stretch", hide_index=True)
    st.download_button("Download mapping (Markdown)", mapping_markdown(), "release_mapping_ska-low-32.5.0.md",
                       "text/markdown", key="v08_map_dl")
    with st.expander("Optional real telmodel schema validation (v0.9+)"):
        st.caption("Runs only when ska-telmodel 1.33.0 is installed. This does not connect to Tango or SKA devices.")
        if st.button("Validate pinned payloads", key="v09_telmodel_validate"):
            st.session_state["v09_telmodel_result"] = validate_pinned_payloads(PINNED_PAYLOADS)
        result = st.session_state.get("v09_telmodel_result")
        if result:
            st.info(result["message"])
            if result["results"]:
                st.dataframe(pd.DataFrame(result["results"]), width="stretch", hide_index=True)
            else:
                st.caption(f"Validator status: {'available' if result['available'] else 'not installed'} · {result['package']}")


def _tab_presets(store) -> None:
    presets = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
    name = st.selectbox("v0.8 preset", [p["name"] for p in presets], key="v08_preset")
    preset = next(p for p in presets if p["name"] == name)
    st.write(preset["description"])
    with st.expander("Preset configuration (JSON)"):
        st.json(preset.get("session") or preset.get("parallel"), expanded=False)
    if st.button("▶ Run preset", type="primary", key="v08_preset_run"):
        if preset["mode"] == "interleaved":
            fn = lambda: InterleavedCoordinator(ParallelRunConfig.from_dict(preset["parallel"])).run()  # noqa: E731
        else:
            fn = lambda: ObservationSession(SessionConfig.from_dict(preset["session"])).run()  # noqa: E731
        _run_and_store(store, fn, "v08_preset_result")
    _show_result("v08_preset_result")
    _show_lrc_diagnostics(st.session_state.get("v08_preset_result"))


def _tab_timed_session(store) -> None:
    st.caption("Timed events fire at a given session poll, whatever command is running: abort mid-scan, lose "
               "contact with a subsystem, fault a device, or change adminMode/devState at runtime.")
    with st.form("v08_timed_form"):
        c1, c2, c3 = st.columns(3)
        with c1:
            profile = st.selectbox("Release profile", list(PROFILES), index=1,
                                   format_func=lambda k: PROFILES[k].title)
            run_through = st.selectbox("Run through", STAGES, index=STAGES.index("Scan"))
        with c2:
            scan_duration = st.number_input("Scan duration (polls)", 0, 100, 6)
            timeout = st.number_input("TMC timeout (polls)", 1, 50, 3)
        with c3:
            policy = st.selectbox("TMC failure policy", ["FAULT", "STUCK"])
            recovery_options = ["none", "retry", "restart"] if profile == "adr-obsstate" else ["none", "retry", "restart", "obsreset"]
            recovery = st.selectbox("Recovery", recovery_options)
        mccs_mode = st.radio("MCCS mode", ["subarray", "prerequisite"], horizontal=True)
        if profile == "adr-obsstate":
            st.info("ADR diagram profile: ObsReset/RESETTING is disabled (the supplied diagram marks it unimplemented in AA0.5/AA1). INIT/OFF/ON device-state transitions are not modelled because the ADR says that part is non-definitive.")
        st.caption("Timed events")
        events = _events_editor("v08_events", [{"at_poll": 5, "action": "abort", "target": "", "value": ""}])
        st.caption("Per-command faults (optional)")
        faults = _fault_editor([], key="v08_timed_faults")
        go = st.form_submit_button("▶ Run session", type="primary", width="stretch")
    if go:
        cfg = {"name": "Timed-event session", "release_profile": profile, "run_through": run_through,
               "scan_duration_polls": int(scan_duration), "timeout_polls": int(timeout),
               "tmc_failure_policy": policy, "recovery": recovery, "mccs_mode": mccs_mode,
               "events": _events_from_editor(events), "faults": _faults_from_editor(faults)}
        _run_and_store(store, lambda: ObservationSession(SessionConfig.from_dict(cfg)).run(), "v08_timed_result")
    rep = st.session_state.get("v08_timed_result")
    if rep:
        ev = [e for e in rep["timeline"] if e["kind"] == "EVENT"]
        if ev:
            st.info("\n".join(f"- poll {e['details']['at_poll']} (t={e['sim_time_ms']} ms): {e['message']}" for e in ev))
        if rep["metrics"].get("timed_events_pending"):
            st.warning(f"{rep['metrics']['timed_events_pending']} timed event(s) never fired: the session finished first.")
        _show_result("v08_timed_result")
        _show_lrc_diagnostics(rep)


def _tab_parallel_sweep(store) -> None:
    st.caption("Sweep an interleaved configuration. Paths: `subarrays.<i>.start_after_polls`, "
               "`subarrays.<i>.faults.<j>.delay_polls`, `subarrays.<i>.events.<j>.at_poll`, `timeout_polls`.")
    presets = [p for p in json.loads(Path("config/v07_scenarios.json").read_text(encoding="utf-8"))
               + json.loads(PRESETS_FILE.read_text(encoding="utf-8")) if p["mode"] == "interleaved"]
    with st.form("v08_psweep_form"):
        source = st.selectbox("Base interleaved scenario", [p["name"] for p in presets])
        c1, c2 = st.columns(2)
        p1 = c1.text_input("Parameter 1 path", "subarrays.0.start_after_polls")
        v1 = c2.text_input("Parameter 1 values", "[0, 1, 2, 3]")
        c3, c4 = st.columns(2)
        p2 = c3.text_input("Parameter 2 path (optional)", "")
        v2 = c4.text_input("Parameter 2 values", "[]")
        go = st.form_submit_button("▶ Run parallel sweep", type="primary", width="stretch")
    if go:
        try:
            params = {p1.strip(): _parse_values(v1)}
            if p2.strip():
                params[p2.strip()] = _parse_values(v2)
            base = ParallelRunConfig.from_dict(next(p for p in presets if p["name"] == source)["parallel"])
            sweep = run_interleaved_sweep(base, params)
            if store is not None:
                store.save(sweep)
            st.session_state["v08_psweep_result"] = sweep
        except Exception as exc:
            st.error(f"Sweep failed: {exc}")
    sr = st.session_state.get("v08_psweep_result")
    if not sr:
        return
    a, b = st.columns(2)
    a.metric("Runs", sr["count"])
    b.metric("Score range", f"{sr['summary']['score_min']} – {sr['summary']['score_max']}")
    if sr["boundaries"]:
        st.info("\n".join(f"- Outcome changes between {b['parameter']} = {b['from_value']} and {b['to_value']}: "
                          f"**{b['outcome_from']}** → **{b['outcome_to']}**" for b in sr["boundaries"]))
    st.write("**Outcome counts**")
    st.dataframe(pd.DataFrame([{"outcome": k, "runs": v} for k, v in sr["summary"]["outcome_counts"].items()]),
                 width="stretch", hide_index=True)
    st.dataframe(pd.DataFrame(sr["results"]), width="stretch", hide_index=True)
    st.download_button("Download sweep (JSON)", json.dumps(sr, indent=2), "v08-parallel-sweep.json",
                       "application/json", key="v08_psweep_dl")


def render_v08(store=None) -> None:
    st.divider()
    st.header("v1.1 · LRC observability · Abort reliability")
    st.caption("Simulation only. v1.1 adds ordered LRC lifecycle events, queue-wait/execution timing, "
               "protocol-shaped simulator snapshots and Abort edge-case diagnostics. Earlier release features remain available.")
    tabs = st.tabs(["Release mapping", "Presets", "Timed-event session", "Parallel sweep"])
    with tabs[0]:
        _tab_release()
    with tabs[1]:
        _tab_presets(store)
    with tabs[2]:
        _tab_timed_session(store)
    with tabs[3]:
        _tab_parallel_sweep(store)
