"""Preserved v0.2-v0.6 Streamlit sections plus the v0.7 section and history.

Wrapped in ``render_app()`` because Streamlit re-executes only ``app.py`` on each
rerun; module-level page code here would run once and leave later reruns blank.
"""
import json
from pathlib import Path

import pandas as pd
import streamlit as st
from ui.v07 import render_v07
from ui.v08 import render_v08

from chaos.models import FaultSpec, Scenario
from chaos.orchestrator import ScenarioOrchestrator
from chaos.storage import ExperimentStore
from chaos.workflows.ska_low import SKALowWorkflowSimulator, WorkflowFault
from chaos.lrc.abort import AbortFault, AbortWorkflowSimulator
from chaos.session import ObservationSession, SessionConfig, SessionFault
from chaos.multi_subarray import MultiSubarrayConfig, MultiSubarrayCoordinator
from chaos.scenarios.scoring import resilience_score


def render_app() -> None:
    st.set_page_config(page_title="SKA-Low Chaos Builder", page_icon="🛰️", layout="wide")
    st.title("🛰️ SKA-Low Chaos Testing Scenario Builder")
    st.caption("Version 0.8 · Pinned SKA-Low 32.5.0 release profile · Timed fault events · Parallel sweeps · "
               "builds on v0.7 interleaved subarrays, lifecycle commands, library and scoring")

    store = ExperimentStore()
    scenario_file = Path("config/scenarios.json")
    templates = json.loads(scenario_file.read_text(encoding="utf-8"))

    st.sidebar.header("Execution environment")
    st.sidebar.success("SIMULATION MODE")
    st.sidebar.caption("No real Tango devices, Kubernetes workloads or SKA infrastructure are contacted.")
    st.sidebar.header("Subsystem health")
    for subsystem in ("TMC", "CSP", "SDP", "MCCS"):
        st.sidebar.write(f"🟢 {subsystem} · Simulator")

    st.header("Scenario builder")
    template_names = [item["name"] for item in templates]
    selected_name = st.selectbox("Choose a scenario template", template_names)
    template = next(item for item in templates if item["name"] == selected_name)
    st.write(template["description"])

    with st.form("scenario_form"):
        left, right = st.columns(2)
        with left:
            source = st.selectbox("Source subsystem", ["TMC", "CSP", "SDP", "MCCS"],
                                  index=["TMC", "CSP", "SDP", "MCCS"].index(template["source"]))
            target = st.selectbox("Target subsystem", ["TMC", "CSP", "SDP", "MCCS"],
                                  index=["TMC", "CSP", "SDP", "MCCS"].index(template["target"]))
            operation = st.selectbox("Operation", ["AssignResources", "Configure", "Start", "Stop"],
                                     index=["AssignResources", "Configure", "Start", "Stop"].index(template["operation"]))
            fault_mode = st.selectbox(
                "Fault type", ["unavailable", "timeout", "latency"],
                index=["unavailable", "timeout", "latency"].index(template["fault_mode"]),
                format_func=lambda value: {
                    "unavailable": "Endpoint unavailable",
                    "timeout": "Request timeout",
                    "latency": "Injected latency",
                }[value],
            )
        with right:
            latency_ms = st.number_input("Injected latency (ms)", min_value=0, max_value=60000, value=2500, step=100)
            timeout_ms = st.number_input("Request timeout (ms)", min_value=100, max_value=60000, value=1000, step=100)
            st.info("The simulator uses a generic READY → BUSY → FAULT/READY state model. It is not an authoritative SKA state machine.")
        run = st.form_submit_button("▶ Run experiment", type="primary", width="stretch")

    if run:
        fault = FaultSpec(source, target, fault_mode, int(latency_ms), int(timeout_ms))
        scenario = Scenario(
            scenario_id=template["scenario_id"],
            name=template["name"],
            description=template["description"],
            source_subsystem=source,
            target_subsystem=target,
            operation=operation,
            fault=fault,
        )
        try:
            with st.spinner("Running simulated experiment..."):
                result = ScenarioOrchestrator().run(scenario).to_dict()
                result["resilience"] = resilience_score(result)
                store.save(result)
                st.session_state["latest_result"] = result
        except Exception as exc:
            st.error(f"Experiment could not be completed: {exc}")

    result = st.session_state.get("latest_result")
    if result:
        st.divider()
        st.subheader("Latest experiment")
        a, b, c = st.columns(3)
        a.metric("Result", "PASS" if result["passed"] else "FAIL")
        b.metric("Checks passed", f'{sum(x["passed"] for x in result["checks"])}/{len(result["checks"])}')
        c.metric("Mode", "SIMULATION")
        st.write(result["summary"])

        st.subheader("Resilience checks")
        st.dataframe(pd.DataFrame(result["checks"]), width="stretch", hide_index=True)

        st.subheader("Subsystem state history")
        state_rows = []
        for snapshot in result["state_history"]:
            row = {"phase": snapshot["phase"], "timestamp": snapshot["timestamp"]}
            row.update(snapshot["states"])
            state_rows.append(row)
        st.dataframe(pd.DataFrame(state_rows), width="stretch", hide_index=True)

        st.subheader("Fault impact analysis")
        impact = result["impact_analysis"]
        i1, i2 = st.columns(2)
        i1.metric("Affected source subsystem(s)", ", ".join(impact["affected_subsystems"]) or "None")
        i2.metric("Target endpoint state", impact["target_endpoint_state"])
        st.write(impact["description"])
        st.caption(f"Communication path: {impact['communication_path']}")

        st.subheader("Recovery metrics")
        m1, m2, m3 = st.columns(3)
        m1.metric("Detection duration", f'{result["metrics"]["fault_detection_duration_ms"]} ms')
        m2.metric("Fault active duration", f'{result["metrics"]["fault_active_duration_ms"]} ms')
        m3.metric("Recovery request", f'{result["metrics"]["recovery_request_duration_ms"]} ms')

        st.subheader("Request outcomes")
        request_rows = [
            {"phase": phase.title(), "status": outcome["status"], "success": outcome["success"],
             "message": outcome["message"], "latency_ms": outcome["latency_ms"]}
            for phase, outcome in result["request_results"].items()
        ]
        st.dataframe(pd.DataFrame(request_rows), width="stretch", hide_index=True)

        st.subheader("Event timeline")
        events_df = pd.DataFrame(result["events"])
        st.dataframe(events_df[["timestamp", "level", "component", "message"]],
                     width="stretch", hide_index=True)

        st.download_button(
            "Download experiment report (JSON)",
            data=json.dumps(result, indent=2),
            file_name=f'chaos-report-{result["experiment_id"]}.json',
            mime="application/json",
        )


    st.divider()
    st.header("SKA-Low observation workflow")
    st.caption("Contract-informed simulation of TMC orchestration with CSP, SDP and MCCS participants. This does not connect to Tango or Kubernetes.")
    with st.form("workflow_form"):
        wf1, wf2 = st.columns(2)
        with wf1:
            workflow_operation = st.selectbox("Run workflow through", ["AssignResources", "Configure", "Scan"], index=2)
            fault_target = st.selectbox("Inject fault at component", ["CSP", "SDP", "MCCS"])
            fault_operation = st.selectbox("Inject fault during", ["AssignResources", "Configure", "Scan"], index=1)
        with wf2:
            workflow_fault_mode = st.selectbox("Failure mode", ["timeout", "unavailable"])
            workflow_timeout = st.number_input("Command timeout (ms)", min_value=100, max_value=60000, value=1000, step=100)
            workflow_delay = st.number_input("Injected delay (ms)", min_value=0, max_value=60000, value=2500, step=100)
        workflow_run = st.form_submit_button("▶ Run TMC → CSP / SDP workflow", type="primary", width="stretch")

    if workflow_run:
        lifecycle = ["AssignResources", "Configure", "Scan"]
        if lifecycle.index(fault_operation) > lifecycle.index(workflow_operation):
            st.error("The fault stage must be reached by the selected workflow endpoint.")
        else:
            try:
                fault = WorkflowFault(fault_target, fault_operation, workflow_fault_mode, int(workflow_timeout), int(workflow_delay))
                with st.spinner("Executing simulated SKA-Low workflow..."):
                    wf_result = SKALowWorkflowSimulator().run(workflow_operation, fault).to_dict()
                    wf_result["resilience"] = resilience_score(wf_result)
                st.session_state["latest_workflow_result"] = wf_result
            except Exception as exc:
                st.error(f"Workflow simulation failed: {exc}")

    wf_result = st.session_state.get("latest_workflow_result")
    if wf_result:
        st.subheader("Latest workflow experiment")
        w1, w2, w3 = st.columns(3)
        w1.metric("Result", "PASS" if wf_result["passed"] else "FAIL")
        w2.metric("Workflow", wf_result["operation"])
        w3.metric("Failure observed", "Yes" if wf_result["metrics"]["failure_observed"] else "No")
        st.write("**Final observation states**")
        st.dataframe(pd.DataFrame([{"component": k, "state": v} for k, v in wf_result["final_states"].items()]), width="stretch", hide_index=True)
        st.write("**Command execution and failure propagation**")
        st.dataframe(pd.DataFrame(wf_result["steps"]), width="stretch", hide_index=True)
        st.write("**State transitions**")
        st.dataframe(pd.DataFrame(wf_result["transitions"]), width="stretch", hide_index=True)
        st.write("**Validation checks**")
        st.dataframe(pd.DataFrame(wf_result["checks"]), width="stretch", hide_index=True)
        st.download_button("Download workflow report (JSON)", data=json.dumps(wf_result, indent=2),
                           file_name=f"ska-low-workflow-{wf_result['experiment_id']}.json", mime="application/json")

    st.divider()
    st.header("Long-running command (LRC) · Abort propagation")
    st.caption("Simulation-only: TMC fans Abort out to CSP and SDP, then polls each command independently. Polling is deterministic and does not call Tango.")
    with st.form("abort_form"):
        af1, af2 = st.columns(2)
        with af1:
            abort_fault_target = st.selectbox("Downstream Abort fault target", ["NONE", "CSP", "SDP"],
                                              format_func=lambda value: "No injected fault" if value == "NONE" else value)
            abort_fault_outcome = st.selectbox("Target Abort outcome", ["success", "timeout", "unavailable", "fail"],
                                               format_func=lambda value: {
                                                   "success": "Success", "timeout": "LRC polling timeout",
                                                   "unavailable": "Endpoint unavailable", "fail": "Command failure"}[value])
        with af2:
            abort_poll_limit = st.number_input("Polls before timeout", min_value=1, max_value=20, value=3, step=1)
            abort_max_polls = st.number_input("Maximum polls per command", min_value=1, max_value=20, value=5, step=1)
        abort_run = st.form_submit_button("▶ Run TMC Abort propagation", type="primary", width="stretch")

    if abort_run:
        try:
            abort_fault = AbortFault(abort_fault_target, abort_fault_outcome, int(abort_poll_limit))
            abort_result = AbortWorkflowSimulator(max_polls=int(abort_max_polls)).run(abort_fault)
            abort_result["resilience"] = resilience_score(abort_result)
            st.session_state["latest_abort_result"] = abort_result
        except Exception as exc:
            st.error(f"Abort simulation failed: {exc}")

    abort_result = st.session_state.get("latest_abort_result")
    if abort_result:
        st.subheader("Latest Abort experiment")
        ab1, ab2, ab3 = st.columns(3)
        ab1.metric("Result", "PASS" if abort_result["passed"] else "FAIL")
        ab2.metric("TMC final state", abort_result["final_states"]["TMC"])
        ab3.metric("Total LRC polls", abort_result["metrics"]["total_polls"])
        st.write(abort_result["summary"])
        st.write("**Final subsystem states**")
        st.dataframe(pd.DataFrame([{"component": k, "state": v} for k, v in abort_result["final_states"].items()]),
                     width="stretch", hide_index=True)
        st.write("**Downstream LRC status**")
        lrc_rows = [{"component": name, "command": item["command"], "command_id": item["command_id"],
                     "state": item["state"], "poll_count": item["poll_count"]}
                    for name, item in abort_result["commands"].items()]
        st.dataframe(pd.DataFrame(lrc_rows), width="stretch", hide_index=True)
        st.write("**LRC transition history**")
        history_rows = [{"component": name, **entry}
                        for name, item in abort_result["commands"].items() for entry in item["history"]]
        st.dataframe(pd.DataFrame(history_rows), width="stretch", hide_index=True)
        st.write("**Abort validation checks**")
        st.dataframe(pd.DataFrame(abort_result["checks"]), width="stretch", hide_index=True)
        st.download_button("Download Abort report (JSON)", data=json.dumps(abort_result, indent=2),
                           file_name=f"ska-low-abort-{abort_result['experiment_id']}.json", mime="application/json")

    st.divider()
    st.header("End-to-end observation session · async LRC · Abort · recovery")
    st.caption("v0.5 · One shared session: AssignResources → Configure → Scan → Abort → recovery. Every CSP/SDP command "
               "is a simulated LRC polled on a deterministic clock (no wall-clock sleeps, no Tango calls). "
               "State names and transition rules are simplified, not a release-exact SKA contract.")

    session_presets = json.loads(Path("config/session_scenarios.json").read_text(encoding="utf-8"))
    preset_name = st.selectbox("Scenario preset", [p["name"] for p in session_presets], key="session_preset")
    preset = SessionConfig.from_dict(next(p for p in session_presets if p["name"] == preset_name))
    st.write(preset.description)
    # Widget keys include the preset name so switching preset resets the form to its values.
    k = f"sess::{preset_name}::"
    FAULT_COLUMNS = ["target", "command", "outcome", "delay_polls", "clears_after_attempts"]

    with st.form("session_form"):
        s1, s2, s3 = st.columns(3)
        with s1:
            sess_run_through = st.selectbox("Run normal stages through", ["AssignResources", "Configure", "Scan"],
                                            index=["AssignResources", "Configure", "Scan"].index(preset.run_through),
                                            key=k + "run_through")
            sess_abort = st.selectbox("Abort", ["none", "after", "during"], index=["none", "after", "during"].index(preset.abort),
                                      format_func=lambda v: {"none": "No Abort", "after": "After last stage",
                                                             "during": "During last stage (in-flight)"}[v], key=k + "abort")
            sess_abort_after = st.number_input("Abort after N polls (in-flight mode)", 1, 50, preset.abort_after_polls,
                                               key=k + "abort_after")
        with s2:
            sess_timeout = st.number_input("TMC timeout budget (polls per branch)", 1, 50, preset.timeout_polls, key=k + "timeout")
            sess_interval = st.number_input("Poll interval (simulated ms)", 1, 10000, preset.poll_interval_ms, step=50,
                                            key=k + "interval")
            sess_late = st.number_input("Late-completion observation window (polls)", 0, 50, preset.late_window_polls,
                                        key=k + "late")
        with s3:
            sess_policy = st.selectbox("TMC failure policy", ["FAULT", "STUCK"], index=["FAULT", "STUCK"].index(preset.tmc_failure_policy),
                                       format_func=lambda v: {"FAULT": "Go to FAULT",
                                                              "STUCK": "Remain in transitional state"}[v], key=k + "policy")
            sess_recovery = st.selectbox("Recovery strategy", ["none", "retry", "restart"],
                                         index=["none", "retry", "restart"].index(preset.recovery),
                                         format_func=lambda v: {"none": "None", "retry": "Retry failed branches",
                                                                "restart": "Abort (if needed) + Restart"}[v], key=k + "recovery")
            sess_retries = st.number_input("Maximum retries", 0, 10, preset.max_retries, key=k + "retries")

        st.write("**Injected faults** (add or remove rows)")
        fault_rows = pd.DataFrame([{c: getattr(f, c) for c in FAULT_COLUMNS} for f in preset.faults], columns=FAULT_COLUMNS)
        edited_faults = st.data_editor(
            fault_rows, num_rows="dynamic", width="stretch", hide_index=True, key=k + "faults",
            column_config={
                "target": st.column_config.SelectboxColumn("Target", options=["CSP", "SDP", "MCCS"], required=True),
                "command": st.column_config.SelectboxColumn(
                    "Command", options=["AssignResources", "Configure", "Scan", "Abort", "Restart"], required=True),
                "outcome": st.column_config.SelectboxColumn(
                    "Outcome", options=["delayed", "hang", "fail", "reject", "unavailable"], required=True),
                "delay_polls": st.column_config.NumberColumn("Delay (polls)", min_value=1, default=1),
                "clears_after_attempts": st.column_config.NumberColumn(
                    "Clears after N attempts (0 = persistent)", min_value=0, default=0),
            })

        e1, e2 = st.columns(2)
        tmc_states = ["(not asserted)", "EMPTY", "RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING",
                      "ABORTING", "ABORTED", "RESTARTING", "FAULT"]
        with e1:
            sess_expected = st.selectbox("Expected TMC final state", tmc_states,
                                         index=tmc_states.index(preset.expected_tmc_final or "(not asserted)"),
                                         key=k + "expected")
        with e2:
            recovered_opts = ["(not asserted)", "recovered", "not recovered"]
            default_recovered = {None: 0, True: 1, False: 2}[preset.expected_recovered]
            sess_expected_rec = st.selectbox("Expected recovery outcome", recovered_opts, index=default_recovered,
                                             key=k + "expected_rec")
        session_run = st.form_submit_button("▶ Run end-to-end session", type="primary", width="stretch")

    if session_run:
        try:
            faults = [SessionFault(str(r["target"]), str(r["command"]), str(r["outcome"]),
                                   int(r["delay_polls"] if pd.notna(r["delay_polls"]) else 1),
                                   int(r["clears_after_attempts"] if pd.notna(r["clears_after_attempts"]) else 0))
                      for r in edited_faults.to_dict("records") if pd.notna(r.get("target"))]
            config = SessionConfig(
                name=preset.name, description=preset.description, run_through=sess_run_through, abort=sess_abort,
                abort_after_polls=int(sess_abort_after), timeout_polls=int(sess_timeout),
                poll_interval_ms=int(sess_interval), late_window_polls=int(sess_late), tmc_failure_policy=sess_policy,
                recovery=sess_recovery, max_retries=int(sess_retries), faults=faults,
                expected_tmc_final=None if sess_expected == "(not asserted)" else sess_expected,
                expected_recovered={"(not asserted)": None, "recovered": True, "not recovered": False}[sess_expected_rec])
            session_result = ObservationSession(config).run()
            store.save(session_result)
            st.session_state["latest_session_result"] = session_result
        except Exception as exc:
            st.error(f"Session simulation failed: {exc}")

    session_result = st.session_state.get("latest_session_result")
    if session_result:
        sm = session_result["metrics"]
        st.subheader("Latest session experiment")
        r1, r2, r3, r4 = st.columns(4)
        r1.metric("Result", "PASS" if session_result["passed"] else "FAIL")
        r2.metric("TMC final state", session_result["final_states"]["TMC"])
        r3.metric("Recovery", sm["recovery_status"].replace("_", " "),
                  f'{sm["recovery_time_ms"]} ms' if sm["recovery_time_ms"] is not None else None)
        r4.metric("Status polls / LRCs", f'{sm["total_status_polls"]} / {sm["lrc_commands"]}')
        st.write(session_result["summary"])
        if session_result["findings"]:
            st.warning("\n".join(f"- {f}" for f in session_result["findings"]))

        st.write("**Final states (initial → final)**")
        st.dataframe(pd.DataFrame([{"component": c, "initial": session_result["initial_states"][c], "final": s}
                                   for c, s in session_result["final_states"].items()]), width="stretch", hide_index=True)
        st.write("**Validation checks**")
        st.dataframe(pd.DataFrame(session_result["checks"]), width="stretch", hide_index=True)
        st.write("**TMC view of each downstream branch**")
        st.dataframe(pd.DataFrame(session_result["branches"]), width="stretch", hide_index=True)
        st.write("**LRC records (leaf view)**")
        st.dataframe(pd.DataFrame([{k2: v for k2, v in c.items() if k2 != "history"} for c in session_result["commands"]]),
                     width="stretch", hide_index=True)
        with st.expander("Experiment timeline (every transition, command, poll, timeout and fault)", expanded=False):
            kinds = sorted({e["kind"] for e in session_result["timeline"]})
            shown = st.multiselect("Event kinds", kinds, default=kinds, key="timeline_kinds")
            st.dataframe(pd.DataFrame([{**{x: e[x] for x in ("seq", "sim_time_ms", "kind", "component", "message")},
                                        "command_id": e["details"].get("command_id", "")}
                                       for e in session_result["timeline"] if e["kind"] in shown]),
                         width="stretch", hide_index=True)
        st.download_button("Download session report (JSON)", data=json.dumps(session_result, indent=2),
                           file_name=f"ska-low-session-{session_result['experiment_id']}.json", mime="application/json")


    st.divider()
    st.header("v0.6 · MCCS Subarray State Machine & Parallel Subarrays")
    st.caption("v0.6 · Full MCCS subarray LRC lifecycle, AdminMode/DevState operational gates, leaf-node sub-branch fan-out, and parallel subarray contention/isolation.")

    v06_presets = json.loads(Path("config/v06_scenarios.json").read_text(encoding="utf-8"))
    v06_preset_name = st.selectbox("v0.6 Scenario preset", [p["name"] for p in v06_presets], key="v06_preset")
    v06_preset = next(p for p in v06_presets if p["name"] == v06_preset_name)
    st.write(v06_preset["description"])
    vk = f"v06::{v06_preset_name}::"

    if v06_preset["mode"] == "single_mccs":
        sc_base = SessionConfig.from_dict(v06_preset["session"])
        with st.form("v06_single_form"):
            c1, c2, c3 = st.columns(3)
            with c1:
                v06_run_through = st.selectbox("Run stages through", ["AssignResources", "Configure", "Scan"],
                                               index=["AssignResources", "Configure", "Scan"].index(sc_base.run_through),
                                               key=vk + "run_through")
                v06_abort = st.selectbox("Abort mode", ["none", "after", "during"],
                                         index=["none", "after", "during"].index(sc_base.abort), key=vk + "abort")
                v06_leaf_fanout = st.checkbox("Enable leaf-node sub-branches (CSP_LEAF, SDP_LEAF, MCCS_BEAM)",
                                              value=sc_base.leaf_node_fanout, key=vk + "leaf_fanout")
            with c2:
                v06_mccs_admin = st.selectbox("MCCS AdminMode", ["ONLINE", "OFFLINE", "ENGINEERING", "NOT_FITTED"],
                                              index=["ONLINE", "OFFLINE", "ENGINEERING", "NOT_FITTED"].index(
                                                  sc_base.admin_modes.get("MCCS", "ONLINE")), key=vk + "mccs_admin")
                v06_csp_dev = st.selectbox("CSP initial DevState", ["ON", "OFF", "FAULT", "DISABLE"],
                                           index=["ON", "OFF", "FAULT", "DISABLE"].index(
                                               sc_base.dev_states.get("CSP", "ON")), key=vk + "csp_dev")
                v06_stations = st.text_input("MCCS Station IDs (comma-separated)",
                                             value=",".join(str(x) for x in sc_base.mccs_stations), key=vk + "stations")
            with c3:
                v06_policy = st.selectbox("TMC failure policy", ["FAULT", "STUCK"],
                                          index=["FAULT", "STUCK"].index(sc_base.tmc_failure_policy), key=vk + "policy")
                v06_recovery = st.selectbox("Recovery strategy", ["none", "retry", "restart"],
                                            index=["none", "retry", "restart"].index(sc_base.recovery), key=vk + "recovery")
                v06_beams = st.text_input("MCCS Subarray Beam IDs (comma-separated)",
                                          value=",".join(str(x) for x in sc_base.mccs_beams), key=vk + "beams")

            v06_fault_cols = ["target", "command", "outcome", "delay_polls", "clears_after_attempts"]
            v06_fault_rows = pd.DataFrame([{c: getattr(f, c) for c in v06_fault_cols} for f in sc_base.faults], columns=v06_fault_cols)
            v06_edited_faults = st.data_editor(
                v06_fault_rows, num_rows="dynamic", width="stretch", hide_index=True, key=vk + "faults",
                column_config={
                    "target": st.column_config.SelectboxColumn(
                        "Target", options=["CSP", "SDP", "MCCS", "CSP_LEAF", "SDP_LEAF", "MCCS_BEAM"], required=True),
                    "command": st.column_config.SelectboxColumn(
                        "Command", options=["AssignResources", "Configure", "Scan", "Abort", "Restart"], required=True),
                    "outcome": st.column_config.SelectboxColumn(
                        "Outcome", options=["delayed", "hang", "fail", "reject", "unavailable"], required=True),
                    "delay_polls": st.column_config.NumberColumn("Delay (polls)", min_value=1, default=1),
                    "clears_after_attempts": st.column_config.NumberColumn("Clears after N", min_value=0, default=0),
                })
            v06_single_run = st.form_submit_button("▶ Run v0.6 3-Branch MCCS Session", type="primary", width="stretch")

        if v06_single_run:
            try:
                faults = [SessionFault(str(r["target"]), str(r["command"]), str(r["outcome"]),
                                       int(r["delay_polls"] if pd.notna(r["delay_polls"]) else 1),
                                       int(r["clears_after_attempts"] if pd.notna(r["clears_after_attempts"]) else 0))
                          for r in v06_edited_faults.to_dict("records") if pd.notna(r.get("target"))]
                stations = [int(x.strip()) for x in v06_stations.split(",") if x.strip()]
                beams = [int(x.strip()) for x in v06_beams.split(",") if x.strip()]
                cfg = SessionConfig(
                    name=v06_preset["name"], description=v06_preset["description"],
                    subarray_id=sc_base.subarray_id, run_through=v06_run_through, abort=v06_abort,
                    mccs_mode="subarray", mccs_stations=stations, mccs_beams=beams,
                    leaf_node_fanout=v06_leaf_fanout,
                    admin_modes={"MCCS": v06_mccs_admin},
                    dev_states={"CSP": v06_csp_dev},
                    tmc_failure_policy=v06_policy, recovery=v06_recovery,
                    faults=faults, expected_tmc_final=sc_base.expected_tmc_final,
                    expected_recovered=sc_base.expected_recovered,
                )
                res = ObservationSession(cfg).run()
                store.save(res)
                st.session_state["latest_v06_result"] = res
            except Exception as exc:
                st.error(f"v0.6 session failed: {exc}")
    else:
        mc_base = MultiSubarrayConfig.from_dict(v06_preset["multi"])
        with st.form("v06_parallel_form"):
            p1, p2 = st.columns(2)
            sub1, sub2 = mc_base.subarrays[0], mc_base.subarrays[1]
            with p1:
                st.write(f"**{sub1.subarray_id}**")
                s1_stations = st.text_input("Stations (Subarray 01)", value=",".join(str(x) for x in sub1.mccs_stations), key=vk + "s1_st")
                s1_beams = st.text_input("Beams (Subarray 01)", value=",".join(str(x) for x in sub1.mccs_beams), key=vk + "s1_bm")
            with p2:
                st.write(f"**{sub2.subarray_id}**")
                s2_stations = st.text_input("Stations (Subarray 02)", value=",".join(str(x) for x in sub2.mccs_stations), key=vk + "s2_st")
                s2_beams = st.text_input("Beams (Subarray 02)", value=",".join(str(x) for x in sub2.mccs_beams), key=vk + "s2_bm")
            v06_parallel_run = st.form_submit_button("▶ Run Parallel Subarrays Experiment", type="primary", width="stretch")

        if v06_parallel_run:
            try:
                sub1_copy = SessionConfig.from_dict(v06_preset["multi"]["subarrays"][0])
                sub2_copy = SessionConfig.from_dict(v06_preset["multi"]["subarrays"][1])
                sub1_copy.mccs_stations = [int(x.strip()) for x in s1_stations.split(",") if x.strip()]
                sub1_copy.mccs_beams = [int(x.strip()) for x in s1_beams.split(",") if x.strip()]
                sub2_copy.mccs_stations = [int(x.strip()) for x in s2_stations.split(",") if x.strip()]
                sub2_copy.mccs_beams = [int(x.strip()) for x in s2_beams.split(",") if x.strip()]
                mc_cfg = MultiSubarrayConfig(
                    name=v06_preset["name"], description=v06_preset["description"],
                    subarrays=[sub1_copy, sub2_copy],
                )
                res = MultiSubarrayCoordinator(mc_cfg).run()
                store.save(res)
                st.session_state["latest_v06_result"] = res
            except Exception as exc:
                st.error(f"Parallel subarray simulation failed: {exc}")

    v06_res = st.session_state.get("latest_v06_result")
    if v06_res:
        st.subheader("Latest v0.6 experiment result")
        st.write(v06_res["summary"])
        if v06_res.get("kind") == "multi_subarray_session":
            rows = []
            for sid, srep in v06_res["subarrays"].items():
                row = {"subarray_id": sid, "passed": srep["passed"], **srep["final_states"]}
                rows.append(row)
            st.write("**Parallel Subarray Final States**")
            st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
            st.write("**Shared MCCS Resource Pool Allocations**")
            st.json(v06_res["mccs_pool"])
            st.write("**Validation Checks**")
            st.dataframe(pd.DataFrame(v06_res["checks"]), width="stretch", hide_index=True)
            st.download_button("Download v0.6 Parallel Subarrays Report (JSON)", data=json.dumps(v06_res, indent=2),
                               file_name=f"ska-low-parallel-{v06_res['experiment_id']}.json", mime="application/json")
        else:
            st.write("**Final States**")
            st.dataframe(pd.DataFrame([{"component": k2, "final_state": v2} for k2, v2 in v06_res["final_states"].items()]),
                         width="stretch", hide_index=True)
            st.write("**MCCS Subarray & Resource Details**")
            st.json(v06_res["mccs_details"])
            st.write("**Validation Checks**")
            st.dataframe(pd.DataFrame(v06_res["checks"]), width="stretch", hide_index=True)
            st.download_button("Download v0.6 Session Report (JSON)", data=json.dumps(v06_res, indent=2),
                               file_name=f"ska-low-v06-{v06_res['experiment_id']}.json", mime="application/json")

    render_v07(store)
    render_v08(store)

    st.divider()
    st.subheader("Recent experiment history")
    history = store.recent(25)
    if history:
        history_df = pd.DataFrame([
            {"experiment_id": item["experiment_id"], "scenario": item["scenario_name"],
             "started_at": item["started_at"], "result": "PASS" if item["passed"] else "FAIL",
             "resilience": (item.get("resilience") or {}).get("score")}
            for item in history
        ])
        st.dataframe(history_df, width="stretch", hide_index=True)
        trend = history_df.dropna(subset=["resilience"]).sort_values("started_at")
        if len(trend) >= 2:
            st.caption("Resilience score trend (oldest → newest, runs that report a score)")
            st.line_chart(trend.reset_index(drop=True)["resilience"], height=180)
    else:
        st.caption("No experiments recorded yet. Run a scenario to create the first entry.")
