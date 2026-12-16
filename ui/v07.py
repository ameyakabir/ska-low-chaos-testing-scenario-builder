"""v0.7 Streamlit section: presets, interleaved builder, session builder & library,
parameter sweeps and lifecycle reference. Simulation only."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from chaos.parallel import InterleavedCoordinator, ParallelRunConfig
from chaos.scenarios import ScenarioRepository, run_parameter_sweep
from chaos.session import ObservationSession, SessionConfig, SessionFault
from chaos.session.observation import ALLOWED_FROM, COMMANDS, STAGES, TARGET, TRANSITIONAL
from chaos.session.payloads import DEFAULT_PAYLOADS, RULES, SCHEMA_ID

PRESETS_FILE = Path("config/v07_scenarios.json")
FAULT_COLUMNS = ["target", "command", "outcome", "delay_polls", "clears_after_attempts"]
FAULT_TARGETS = ["CSP", "SDP", "MCCS", "CSP_LEAF", "SDP_LEAF", "MCCS_BEAM"]
OUTCOMES = ["delayed", "hang", "fail", "reject", "unavailable"]
TMC_STATES = ["(not asserted)", "EMPTY", "RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING",
              "ABORTING", "ABORTED", "RESETTING", "RESTARTING", "FAULT"]


# ---------------------------------------------------------------- helpers
def _ints(text: str) -> list[int]:
    return [int(x.strip()) for x in text.split(",") if x.strip()]


def _faults_from_editor(df: pd.DataFrame) -> list[dict[str, Any]]:
    rows = []
    for r in df.to_dict("records"):
        if pd.isna(r.get("target")) or pd.isna(r.get("command")) or pd.isna(r.get("outcome")):
            continue
        rows.append({"target": str(r["target"]), "command": str(r["command"]), "outcome": str(r["outcome"]),
                     "delay_polls": int(r["delay_polls"]) if pd.notna(r.get("delay_polls")) else 1,
                     "clears_after_attempts": int(r["clears_after_attempts"])
                     if pd.notna(r.get("clears_after_attempts")) else 0})
    return rows


def _fault_editor(faults: list[SessionFault] | list[dict], key: str) -> pd.DataFrame:
    rows = [f if isinstance(f, dict) else asdict(f) for f in faults]
    return st.data_editor(
        pd.DataFrame(rows, columns=FAULT_COLUMNS), num_rows="dynamic", width="stretch", hide_index=True, key=key,
        column_config={
            "target": st.column_config.SelectboxColumn("Target", options=FAULT_TARGETS, required=True),
            "command": st.column_config.SelectboxColumn("Command", options=list(COMMANDS), required=True),
            "outcome": st.column_config.SelectboxColumn("Outcome", options=OUTCOMES, required=True),
            "delay_polls": st.column_config.NumberColumn("Delay (polls)", min_value=1, default=1),
            "clears_after_attempts": st.column_config.NumberColumn("Clears after N (0 = persistent)",
                                                                   min_value=0, default=0),
        })


def _score_metric(col, rep: dict[str, Any]) -> None:
    res = rep.get("resilience") or {}
    col.metric("Resilience score", f"{res.get('score', '—')}/100", res.get("grade"), delta_color="off")


def render_session_report(rep: dict[str, Any], key: str) -> None:
    m = rep["metrics"]
    a, b, c, d = st.columns(4)
    a.metric("Expectations", "PASS" if rep["passed"] else "FAIL")
    b.metric("TMC final state", rep["final_states"]["TMC"])
    c.metric("Recovery", m["recovery_status"].replace("_", " "),
             f'{m["recovery_time_ms"]} ms' if m["recovery_time_ms"] is not None else None, delta_color="off")
    _score_metric(d, rep)
    st.write(rep["summary"])
    if rep["findings"]:
        st.warning("\n".join(f"- {f}" for f in rep["findings"]))
    res = rep.get("resilience") or {}
    if res.get("components"):
        st.caption("Score components — " + ", ".join(f"{k}: {v}" for k, v in res["components"].items())
                   + (" · " + "; ".join(res["deductions"]) if res.get("deductions") else ""))
    left, right = st.columns(2)
    with left:
        st.write("**Final states (initial → final)**")
        st.dataframe(pd.DataFrame([{"component": comp, "initial": rep["initial_states"].get(comp, ""), "final": s}
                                   for comp, s in rep["final_states"].items()]), width="stretch", hide_index=True)
    with right:
        st.write("**Validation checks**")
        st.dataframe(pd.DataFrame(rep["checks"]), width="stretch", hide_index=True)
    if rep.get("payloads", {}).get("validation"):
        with st.expander("Simulated payloads and violations"):
            st.caption(SCHEMA_ID)
            if rep["payloads"]["violations"]:
                st.dataframe(pd.DataFrame(rep["payloads"]["violations"]), width="stretch", hide_index=True)
            st.json(rep["payloads"]["effective"], expanded=False)
    if rep.get("release_profile"):
        st.caption(f"Release profile: **{rep['release_profile']['title']}**")
    if rep.get("tmc_commands"):
        st.write("**TMC command results** (longRunningCommandResult on the TMC subarray node)")
        st.dataframe(pd.DataFrame([{"command": c["command"], "command_id": c["command_id"],
                                    "immediate return": " / ".join(map(str, c["immediate_return"])),
                                    "status": c["status"], "result": json.dumps(c["result"]) if c["result"] else "— (no result)"}
                                   for c in rep["tmc_commands"]]), width="stretch", hide_index=True)
    with st.expander("LRC records and timeline"):
        st.dataframe(pd.DataFrame([{k: v for k, v in c.items() if k != "history"} for c in rep["commands"]]),
                     width="stretch", hide_index=True)
        st.dataframe(pd.DataFrame([{x: e[x] for x in ("seq", "global_tick", "sim_time_ms", "kind", "component", "message")}
                                   for e in rep["timeline"]]), width="stretch", hide_index=True)
    st.download_button("Download report (JSON)", json.dumps(rep, indent=2), f"ska-low-v07-{rep['experiment_id']}.json",
                       "application/json", key=key + "::dl")


def render_interleaved_report(rep: dict[str, Any], key: str) -> None:
    a, b, c, d = st.columns(4)
    a.metric("Expectations", "PASS" if rep["passed"] else "FAIL")
    b.metric("Shared ticks", rep["metrics"]["ticks"])
    c.metric("LRC commands", rep["metrics"]["lrc_commands"])
    _score_metric(d, rep)
    st.write(rep["summary"])
    per = (rep.get("resilience") or {}).get("per_subarray", {})
    st.dataframe(pd.DataFrame([{"subarray": sid, "TMC final": s["final_states"]["TMC"],
                                "completed stages": ", ".join(s["completed_stages"]),
                                "recovery": s["metrics"]["recovery_status"], "expectations": s["passed"],
                                "score": per.get(sid, {}).get("score"),
                                **{k: v for k, v in s["final_states"].items() if k != "TMC"}}
                               for sid, s in rep["subarrays"].items()]), width="stretch", hide_index=True)
    if rep["findings"]:
        st.warning("\n".join(f"- {f}" for f in rep["findings"]))
    left, right = st.columns(2)
    with left:
        st.write("**Cross-subarray and per-subarray checks**")
        st.dataframe(pd.DataFrame(rep["checks"]), width="stretch", hide_index=True)
    with right:
        st.write("**Shared MCCS pool at end of run**")
        st.json(rep["mccs_pool"])
    with st.expander("Interleaved timeline (causal order on the shared clock)", expanded=False):
        sids = sorted(rep["subarrays"])
        shown = st.multiselect("Subarrays", sids, default=sids, key=key + "::sids")
        kinds = sorted({e["kind"] for e in rep["timeline"]})
        shown_kinds = st.multiselect("Event kinds", kinds, default=[k for k in kinds if k != "POLL"], key=key + "::kinds")
        st.dataframe(pd.DataFrame([{x: e[x] for x in ("global_seq", "global_tick", "subarray_id", "kind", "component", "message")}
                                   for e in rep["timeline"] if e["subarray_id"] in shown and e["kind"] in shown_kinds]),
                     width="stretch", hide_index=True)
    st.download_button("Download report (JSON)", json.dumps(rep, indent=2),
                       f"ska-low-v07-interleaved-{rep['experiment_id']}.json", "application/json", key=key + "::dl")


def _run_and_store(store, fn, state_key: str) -> None:
    try:
        rep = fn()
        if store is not None:
            store.save(rep)
        st.session_state[state_key] = rep
    except Exception as exc:  # surface validation errors in the UI
        st.error(f"Run failed: {exc}")


def _show_result(state_key: str) -> None:
    rep = st.session_state.get(state_key)
    if rep:
        (render_interleaved_report if rep["kind"] == "interleaved_multi_subarray" else render_session_report)(rep, state_key)


# ---------------------------------------------------------------- tabs
def _tab_presets(store) -> None:
    presets = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
    name = st.selectbox("v0.7 preset", [p["name"] for p in presets], key="v07_preset")
    preset = next(p for p in presets if p["name"] == name)
    st.write(preset["description"])
    with st.expander("Preset configuration (JSON)"):
        st.json(preset.get("session") or preset.get("parallel"), expanded=False)
    if st.button("▶ Run preset", type="primary", key="v07_preset_run"):
        if preset["mode"] == "interleaved":
            fn = lambda: InterleavedCoordinator(ParallelRunConfig.from_dict(preset["parallel"])).run()  # noqa: E731
        else:
            fn = lambda: ObservationSession(SessionConfig.from_dict(preset["session"])).run()  # noqa: E731
        _run_and_store(store, fn, "v07_preset_result")
    _show_result("v07_preset_result")


def _subarray_inputs(col, idx: int, defaults: dict[str, Any]) -> dict[str, Any]:
    k = f"v07_il_{idx}_"
    with col:
        sid = st.text_input("Subarray ID", defaults["subarray_id"], key=k + "sid")
        run_through = st.selectbox("Run through", STAGES, index=STAGES.index("Scan"), key=k + "rt")
        abort = st.selectbox("Abort", ["none", "after", "during"], key=k + "abort")
        start = st.number_input("Start after (polls)", 0, 50, 0, key=k + "start")
        recovery = st.selectbox("Recovery", ["none", "retry", "restart", "obsreset"], key=k + "rec")
        stations = st.text_input("MCCS stations", defaults["stations"], key=k + "st")
        beams = st.text_input("MCCS beams", defaults["beams"], key=k + "bm")
        st.caption("Faults")
        faults = _fault_editor([], key=k + "faults")
    return {"name": sid, "subarray_id": sid, "run_through": run_through, "abort": abort,
            "start_after_polls": int(start), "recovery": recovery, "mccs_mode": "subarray",
            "mccs_stations": _ints(stations), "mccs_beams": _ints(beams), "faults": _faults_from_editor(faults)}


def _tab_interleaved(store, repo: ScenarioRepository) -> None:
    st.caption("Each subarray is a full observation session; all share one clock, one LRC executor and one MCCS pool. "
               "Same-tick submissions are ordered by subarray (left first).")
    with st.form("v07_interleaved_form"):
        c1, c2 = st.columns(2)
        sub1 = _subarray_inputs(c1, 1, {"subarray_id": "subarray-01", "stations": "1,2", "beams": "1"})
        sub2 = _subarray_inputs(c2, 2, {"subarray_id": "subarray-02", "stations": "3,4", "beams": "2"})
        o1, o2 = st.columns(2)
        override = o1.number_input("TMC timeout override for all subarrays (0 = per-subarray default)", 0, 50, 0)
        save_name = o2.text_input("Save as (optional library name)", "")
        go = st.form_submit_button("▶ Run interleaved subarrays", type="primary", width="stretch")
    if go:
        cfg = {"name": save_name or "Interleaved builder", "subarrays": [sub1, sub2],
               "timeout_polls": int(override) or None}
        if save_name.strip():
            try:
                repo.save(save_name, cfg, kind="parallel")
                st.success(f"Saved '{save_name.strip()}' to the scenario library.")
            except Exception as exc:
                st.error(f"Not saved: {exc}")
        _run_and_store(store, lambda: InterleavedCoordinator(ParallelRunConfig.from_dict(cfg)).run(),
                       "v07_interleaved_result")
    _show_result("v07_interleaved_result")


def _tab_session_builder(store, repo: ScenarioRepository) -> None:
    with st.form("v07_session_form"):
        c1, c2, c3 = st.columns(3)
        with c1:
            name = st.text_input("Scenario name", "My v0.7 session")
            run_through = st.selectbox("Run through", STAGES, index=STAGES.index("Scan"))
            abort = st.selectbox("Abort", ["none", "after", "during"])
            scan_duration = st.number_input("Scan duration (polls)", 0, 50, 0)
        with c2:
            policy = st.selectbox("TMC failure policy", ["FAULT", "STUCK"])
            recovery = st.selectbox("Recovery", ["none", "retry", "restart", "obsreset"])
            timeout = st.number_input("TMC timeout (polls)", 1, 50, 3)
            mccs_mode = st.selectbox("MCCS mode", ["subarray", "prerequisite"])
        with c3:
            payload_validation = st.checkbox("Simulated payload validation", value=False)
            empty_recv = st.checkbox("Configure: CSP receive_addresses empty")
            csp_undefined = st.checkbox("AssignResources: CSP subarray config undefined")
            expected = st.selectbox("Expected TMC final state", TMC_STATES)
        st.caption("Faults (injected faults take precedence over payload rules)")
        faults = _fault_editor([], key="v07_sb_faults")
        b1, b2 = st.columns(2)
        run_clicked = b1.form_submit_button("▶ Run session", type="primary", width="stretch")
        save_clicked = b2.form_submit_button("💾 Save to library", width="stretch")
    if run_clicked or save_clicked:
        overrides: dict[str, Any] = {}
        if empty_recv:
            overrides["Configure"] = {"csp": {"receive_addresses": []}}
        if csp_undefined:
            overrides["AssignResources"] = {"csp": {"subarray_config_defined": False}}
        cfg = {"name": name, "run_through": run_through, "abort": abort, "scan_duration_polls": int(scan_duration),
               "tmc_failure_policy": policy, "recovery": recovery, "timeout_polls": int(timeout),
               "mccs_mode": mccs_mode, "payload_validation": payload_validation, "payload_overrides": overrides,
               "faults": _faults_from_editor(faults),
               "expected_tmc_final": None if expected == "(not asserted)" else expected}
        if save_clicked:
            try:
                repo.save(name, cfg)
                st.success(f"Saved '{name.strip()}'.")
            except Exception as exc:
                st.error(f"Not saved: {exc}")
        if run_clicked:
            _run_and_store(store, lambda: ObservationSession(SessionConfig.from_dict(cfg)).run(), "v07_session_result")
    _show_result("v07_session_result")


def _tab_library(store, repo: ScenarioRepository) -> None:
    names = repo.names()
    if not names:
        st.caption("No saved scenarios yet. Save one from the Session builder or Interleaved builder tab.")
        return
    name = st.selectbox("Saved scenario", names, key="v07_lib_choice")
    entry = repo.entry(name)
    st.caption(f"Kind: **{entry['kind']}**")
    edited = st.text_area("Configuration (JSON, editable)", json.dumps(entry["config"], indent=2), height=260,
                          key=f"v07_lib_json::{name}")
    c1, c2, c3 = st.columns(3)
    if c1.button("▶ Run", type="primary", key="v07_lib_run"):
        try:
            cfg = json.loads(edited)
        except json.JSONDecodeError as exc:
            st.error(f"Invalid JSON: {exc}")
        else:
            if entry["kind"] == "parallel":
                fn = lambda: InterleavedCoordinator(ParallelRunConfig.from_dict(cfg)).run()  # noqa: E731
            else:
                fn = lambda: ObservationSession(SessionConfig.from_dict(cfg)).run()  # noqa: E731
            _run_and_store(store, fn, "v07_library_result")
    if c2.button("💾 Save changes", key="v07_lib_save"):
        try:
            repo.save(name, json.loads(edited), kind=entry["kind"])
            st.success("Saved.")
        except Exception as exc:
            st.error(f"Not saved: {exc}")
    if c3.button("🗑 Delete", key="v07_lib_delete"):
        repo.delete(name)
        st.session_state.pop("v07_library_result", None)
        st.rerun()
    st.download_button("Export library (JSON)", json.dumps(repo.all(), indent=2), "custom_scenarios.json",
                       "application/json", key="v07_lib_export")
    _show_result("v07_library_result")


def _parse_values(text: str) -> list[Any]:
    values = json.loads(text)
    if not isinstance(values, list) or not values:
        raise ValueError("Values must be a non-empty JSON array, e.g. [1, 2, 3]")
    return values


def _tab_sweeps(store, repo: ScenarioRepository) -> None:
    st.caption("Sweep any session field. Paths: `timeout_polls`, `scan_duration_polls`, `faults.0.delay_polls`, "
               "`faults.0.outcome`, `payload_overrides.Configure.csp.receive_addresses`. Values are JSON arrays.")
    presets = [p for p in json.loads(PRESETS_FILE.read_text(encoding="utf-8")) if p["mode"] == "session"]
    sources = {"Example: CSP Configure delayed (1 fault)": {
        "name": "CSP Configure delay sweep", "run_through": "Configure",
        "faults": [{"target": "CSP", "command": "Configure", "outcome": "delayed", "delay_polls": 1}]}}
    sources.update({f"Preset: {p['name']}": p["session"] for p in presets})
    sources.update({f"Library: {n}": repo.entry(n)["config"] for n in repo.names("session")})
    with st.form("v07_sweep_form"):
        source = st.selectbox("Base scenario", list(sources))
        c1, c2 = st.columns(2)
        p1 = c1.text_input("Parameter 1 path", "faults.0.delay_polls")
        v1 = c2.text_input("Parameter 1 values", "[1, 2, 3, 4, 5]")
        c3, c4 = st.columns(2)
        p2 = c3.text_input("Parameter 2 path (optional)", "timeout_polls")
        v2 = c4.text_input("Parameter 2 values", "[2, 3, 4]")
        go = st.form_submit_button("▶ Run parameter sweep", type="primary", width="stretch")
    if go:
        try:
            params = {p1.strip(): _parse_values(v1)}
            if p2.strip():
                params[p2.strip()] = _parse_values(v2)
            sweep = run_parameter_sweep(SessionConfig.from_dict(sources[source]), params)
            if store is not None:
                store.save(sweep)
            st.session_state["v07_sweep_result"] = sweep
        except Exception as exc:
            st.error(f"Sweep failed: {exc}")
    sr = st.session_state.get("v07_sweep_result")
    if not sr:
        return
    keys = list(sr["parameters"])
    a, b, c = st.columns(3)
    a.metric("Runs", sr["count"])
    b.metric("TMC final states", ", ".join(f"{k}×{v}" for k, v in sr["summary"]["tmc_final_counts"].items()) or "—")
    c.metric("Score range", f"{sr['summary']['score_min']} – {sr['summary']['score_max']}")
    df = pd.DataFrame(sr["results"])
    if len(keys) == 2 and not df.get("error", pd.Series(dtype=object)).notna().any():
        st.write("**TMC final state** (rows: {}, columns: {})".format(*keys))
        st.dataframe(df.pivot_table(index=keys[0], columns=keys[1], values="tmc_final", aggfunc="first"),
                     width="stretch")
        st.write("**Resilience score**")
        st.dataframe(df.pivot_table(index=keys[0], columns=keys[1], values="resilience_score", aggfunc="first"),
                     width="stretch")
    if sr["boundaries"]:
        st.info("\n".join(f"- TMC final state changes from **{b['tmc_final_from']}** to **{b['tmc_final_to']}** "
                          f"between {b['parameter']} = {b['from_value']} and {b['to_value']}" for b in sr["boundaries"]))
    if len(keys) == 1 and "resilience_score" in df and pd.api.types.is_numeric_dtype(df[keys[0]]):
        st.line_chart(df.set_index(keys[0])["resilience_score"], height=200)
    st.dataframe(df, width="stretch", hide_index=True)
    st.download_button("Download sweep results (JSON)", json.dumps(sr, indent=2), "v07-parameter-sweep.json",
                       "application/json", key="v07_sweep_dl")


def _tab_reference() -> None:
    st.write("**Simplified obsState rules used by the session engine** (informed by ska-tango-base; not release-exact)")
    st.dataframe(pd.DataFrame([{"command": c, "accepted from": ", ".join(sorted(ALLOWED_FROM[c])),
                                "transitional": TRANSITIONAL[c] or "—", "success state": TARGET[c]}
                               for c in COMMANDS]), width="stretch", hide_index=True)
    st.write(f"**Simulated payload rules** — {SCHEMA_ID}")
    st.dataframe(pd.DataFrame([{"command": r.command, "component": r.component, "rule": r.description,
                                "outcome if violated": r.outcome, "message": r.message} for r in RULES]),
                 width="stretch", hide_index=True)
    with st.expander("Default simulated payloads"):
        st.json(DEFAULT_PAYLOADS)


def render_v07(store=None) -> None:
    st.divider()
    st.header("v0.7 · Interleaved subarrays · lifecycle · payload faults · library · sweeps")
    st.caption("Simulation only. State rules, LRC labels and payload schemas are simplified teaching models, "
               "not release-pinned SKA/Tango contracts.")
    repo = ScenarioRepository()
    tabs = st.tabs(["Presets", "Interleaved builder", "Session builder", "Scenario library", "Parameter sweep",
                    "Rules reference"])
    with tabs[0]:
        _tab_presets(store)
    with tabs[1]:
        _tab_interleaved(store, repo)
    with tabs[2]:
        _tab_session_builder(store, repo)
    with tabs[3]:
        _tab_library(store, repo)
    with tabs[4]:
        _tab_sweeps(store, repo)
    with tabs[5]:
        _tab_reference()
