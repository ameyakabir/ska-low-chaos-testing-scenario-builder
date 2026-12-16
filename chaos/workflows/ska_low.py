"""Simulation of the TMC -> CSP/SDP/MCCS observation workflow.

This is a contract-informed teaching model, not an implementation of Tango devices.
Exact schema versions and leaf-node sequencing are release/configuration dependent.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable
import time
import uuid

from ..models import utc_now


OBS_STATES = {
    "TMC": {"EMPTY", "RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING", "ABORTING", "ABORTED", "FAULT"},
    "CSP": {"EMPTY", "RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING", "ABORTING", "ABORTED", "FAULT"},
    "SDP": {"EMPTY", "RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING", "ABORTING", "ABORTED", "FAULT"},
    "MCCS": {"UNKNOWN", "AVAILABLE", "UNAVAILABLE", "FAULT"},
}


@dataclass
class WorkflowFault:
    target: str = "CSP"
    operation: str = "Configure"
    mode: str = "timeout"  # timeout | unavailable
    timeout_ms: int = 1000
    injected_delay_ms: int = 2500

    def validate(self) -> None:
        if self.target not in {"CSP", "SDP", "MCCS"}:
            raise ValueError("Fault target must be CSP, SDP or MCCS")
        if self.operation not in {"AssignResources", "Configure", "Scan"}:
            raise ValueError("Fault operation must be AssignResources, Configure or Scan")
        if self.mode not in {"timeout", "unavailable"}:
            raise ValueError("Fault mode must be timeout or unavailable")
        if self.timeout_ms < 1 or self.injected_delay_ms < 0:
            raise ValueError("Timeout must be positive and delay cannot be negative")


@dataclass
class WorkflowResult:
    experiment_id: str
    started_at: str
    completed_at: str
    passed: bool
    operation: str
    fault: dict[str, Any]
    final_states: dict[str, str]
    transitions: list[dict[str, Any]]
    steps: list[dict[str, Any]]
    checks: list[dict[str, Any]]
    metrics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        from dataclasses import asdict
        return asdict(self)


class SKALowWorkflowSimulator:
    """Run one full observation path with one deterministic injected fault."""

    def __init__(self) -> None:
        self.states = {"TMC": "EMPTY", "CSP": "EMPTY", "SDP": "EMPTY", "MCCS": "AVAILABLE"}
        self.transitions: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []

    def transition(self, component: str, state: str, reason: str) -> None:
        old = self.states[component]
        self.states[component] = state
        self.transitions.append({"timestamp": utc_now(), "component": component,
                                  "from": old, "to": state, "reason": reason})

    def step(self, component: str, command: str, fault: WorkflowFault | None = None) -> bool:
        start = time.perf_counter()
        ok = True
        message = f"{command} completed"
        if fault and fault.target == component and fault.operation == command:
            ok = False
            message = (f"{component} endpoint unavailable" if fault.mode == "unavailable"
                      else f"{command} exceeded {fault.timeout_ms} ms timeout")
            if fault.mode == "timeout":
                time.sleep(min(fault.timeout_ms, 50) / 1000)
            self.transition(component, "FAULT", message)
        else:
            self.steps.append({"timestamp": utc_now(), "component": component,
                               "command": command, "status": "IN_PROGRESS", "message": ""})
        elapsed = (time.perf_counter() - start) * 1000
        self.steps.append({"timestamp": utc_now(), "component": component,
                           "command": command, "status": "COMPLETED" if ok else "FAILED",
                           "message": message, "duration_ms": round(elapsed, 3)})
        return ok

    def _run_operation(self, operation: str, fault: WorkflowFault) -> None:
        # Resource assignment is fanned out to CSP and SDP; MCCS resources are
        # checked as a prerequisite for the Low-frequency observation path.
        if operation == "AssignResources":
            self.transition("TMC", "RESOURCING", "TMC AssignResources accepted")
            for component in ("MCCS", "CSP", "SDP"):
                command = "AssignResources"
                if not self.step(component, command, fault):
                    self.transition("TMC", "FAULT", f"{component} failed during resource assignment")
                    return
                if component == "MCCS":
                    self.transition("MCCS", "AVAILABLE", "MCCS prerequisite healthy")
                else:
                    self.transition(component, "IDLE", "Resources assigned")
            self.transition("TMC", "IDLE", "All resource assignment branches completed")
            return

        if operation == "Configure":
            if any(self.states[x] not in {"IDLE", "READY"} for x in ("TMC", "CSP", "SDP")):
                self.steps.append({"timestamp": utc_now(), "component": "TMC", "command": operation,
                                   "status": "REJECTED", "message": "AssignResources must complete first"})
                return
            self.transition("TMC", "CONFIGURING", "TMC Configure accepted")
            for component in ("CSP", "SDP", "MCCS"):
                command = "Configure"
                if not self.step(component, command, fault):
                    self.transition("TMC", "FAULT", f"{component} failed during Configure")
                    return
                if component in {"CSP", "SDP"}:
                    self.transition(component, "READY", "Configure completed")
            self.transition("TMC", "READY", "CSP, SDP and MCCS configuration completed")
            return

        if operation == "Scan":
            if any(self.states[x] != "READY" for x in ("TMC", "CSP", "SDP")):
                self.steps.append({"timestamp": utc_now(), "component": "TMC", "command": operation,
                                   "status": "REJECTED", "message": "Configure must complete before Scan"})
                return
            for component in ("CSP", "SDP"):
                if not self.step(component, "Scan", fault):
                    self.transition("TMC", "FAULT", f"{component} failed during Scan")
                    return
                self.transition(component, "SCANNING", "Scan started")
            self.transition("TMC", "SCANNING", "Scan started on CSP and SDP")

    def run(self, operation: str, fault: WorkflowFault) -> WorkflowResult:
        fault.validate()
        if operation not in {"AssignResources", "Configure", "Scan"}:
            raise ValueError("Unsupported workflow operation")
        started = utc_now()
        experiment_id = str(uuid.uuid4())
        before = dict(self.states)
        # Each requested stage runs the preceding lifecycle stages first, so a
        # Configure experiment has assigned resources and a Scan has a READY array.
        lifecycle = ["AssignResources", "Configure", "Scan"]
        for stage in lifecycle[:lifecycle.index(operation) + 1]:
            self._run_operation(stage, fault)
            if self.states["TMC"] == "FAULT" or any(s["status"] == "REJECTED" for s in self.steps):
                break
        injected = any(s["status"] == "FAILED" for s in self.steps)
        checks = [
            {"name": "Workflow operation attempted", "passed": any(s["command"] == operation for s in self.steps),
             "expected": operation, "observed": operation if self.steps else "NOT_ATTEMPTED"},
            {"name": "Injected failure observed", "passed": injected,
             "expected": "FAILED step at selected target", "observed": "FAILED" if injected else "No failure"},
            {"name": "Failure propagated to TMC", "passed": (not injected or self.states["TMC"] == "FAULT"),
             "expected": "TMC FAULT after downstream failure", "observed": self.states["TMC"]},
        ]
        # A valid precondition rejection is a modeled result, not a simulator crash.
        rejected = any(s["status"] == "REJECTED" for s in self.steps)
        if rejected:
            checks[0]["passed"] = False
            checks[0]["observed"] = "REJECTED: precondition not met"
        passed = all(c["passed"] for c in checks)
        durations = [s.get("duration_ms", 0) for s in self.steps]
        return WorkflowResult(
            experiment_id, started, utc_now(), passed, operation,
            {"target": fault.target, "operation": fault.operation, "mode": fault.mode,
             "timeout_ms": fault.timeout_ms, "injected_delay_ms": fault.injected_delay_ms},
            dict(self.states), self.transitions, self.steps, checks,
            {"workflow_duration_ms": round(sum(durations), 3),
             "components_changed": [k for k in self.states if before[k] != self.states[k]],
             "failure_observed": injected},
        )
