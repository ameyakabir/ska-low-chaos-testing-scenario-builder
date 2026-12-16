"""Deterministic simulation of LRC polling and TMC-to-leaf Abort propagation.

This models generic lifecycle semantics for chaos-testing practice. It is not a
release-pinned Tango/SKA interface implementation and performs no live I/O.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


LRC_STATES = {"QUEUED", "IN_PROGRESS", "COMPLETED", "FAILED", "ABORTING", "ABORTED"}


@dataclass
class AbortFault:
    """Optional fault applied to one downstream Abort branch.

    outcome: success | timeout | unavailable | fail
    poll_limit: maximum simulated status polls before a timeout is declared.
    """
    target: str = "CSP"  # CSP, SDP, or NONE
    outcome: str = "success"
    poll_limit: int = 3

    def validate(self) -> None:
        if self.target not in {"CSP", "SDP", "NONE"}:
            raise ValueError("Abort fault target must be CSP, SDP or NONE")
        if self.outcome not in {"success", "timeout", "unavailable", "fail"}:
            raise ValueError("Abort outcome must be success, timeout, unavailable or fail")
        if self.poll_limit < 1:
            raise ValueError("poll_limit must be at least 1")


class LRCRecord:
    def __init__(self, component: str, command: str, outcome: str, poll_limit: int) -> None:
        self.command_id = str(uuid.uuid4())
        self.component = component
        self.command = command
        self.outcome = outcome
        self.poll_limit = poll_limit
        self.poll_count = 0
        self.state = "QUEUED"
        self.created_at = _now()
        self.updated_at = self.created_at
        self.history: list[dict[str, Any]] = []
        self._transition("IN_PROGRESS", "Command accepted by simulated component")

    def _transition(self, state: str, reason: str) -> None:
        if state not in LRC_STATES:
            raise ValueError(f"Unsupported LRC state: {state}")
        old = self.state
        self.state = state
        self.updated_at = _now()
        self.history.append({"timestamp": self.updated_at, "from": old, "to": state, "reason": reason})

    def poll(self) -> dict[str, Any]:
        self.poll_count += 1
        if self.state in {"COMPLETED", "FAILED", "ABORTED"}:
            pass
        elif self.outcome == "unavailable":
            self._transition("FAILED", "Endpoint unavailable while executing command")
        elif self.outcome == "fail":
            self._transition("FAILED", "Simulated downstream command failure")
        elif self.outcome == "timeout" and self.poll_count >= self.poll_limit:
            self._transition("FAILED", "LRC polling limit reached; command timed out")
        elif self.command == "Abort" and self.outcome == "success":
            self._transition("ABORTED", "Abort completed")
        elif self.outcome == "success":
            self._transition("COMPLETED", "Command completed")
        return self.to_dict()

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id, "component": self.component,
            "command": self.command, "state": self.state,
            "poll_count": self.poll_count, "poll_limit": self.poll_limit,
            "created_at": self.created_at, "updated_at": self.updated_at,
            "history": list(self.history),
        }


class AbortWorkflowSimulator:
    """Issue Abort to CSP and SDP, poll each LRC, and aggregate at TMC."""

    def __init__(self, poll_interval_ms: int = 100, max_polls: int = 5) -> None:
        if poll_interval_ms < 0 or max_polls < 1:
            raise ValueError("poll_interval_ms must be >= 0 and max_polls must be >= 1")
        self.poll_interval_ms = poll_interval_ms
        self.max_polls = max_polls

    def run(self, fault: AbortFault | None = None) -> dict[str, Any]:
        fault = fault or AbortFault(target="NONE", outcome="success")
        fault.validate()
        started = _now()
        states = {"TMC": "SCANNING", "CSP": "SCANNING", "SDP": "SCANNING", "MCCS": "AVAILABLE"}
        transitions: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        commands: dict[str, LRCRecord] = {}

        def transition(component: str, new_state: str, reason: str) -> None:
            old = states[component]
            states[component] = new_state
            transitions.append({"timestamp": _now(), "component": component,
                                "from": old, "to": new_state, "reason": reason})

        def event(level: str, component: str, message: str, **details: Any) -> None:
            events.append({"timestamp": _now(), "level": level, "component": component,
                           "message": message, "details": details})

        transition("TMC", "ABORTING", "TMC Abort accepted; fan-out to CSP and SDP")
        branch_results: dict[str, dict[str, Any]] = {}
        for component in ("CSP", "SDP"):
            outcome = fault.outcome if fault.target == component else "success"
            record = LRCRecord(component, "Abort", outcome, min(fault.poll_limit, self.max_polls))
            commands[component] = record
            transition(component, "ABORTING", "TMC issued downstream Abort")
            event("INFO", component, "Abort LRC started", command_id=record.command_id)

        # Poll each branch independently; one slow/failing branch does not hide
        # the outcome of the other branch.
        for component, record in commands.items():
            while record.state not in {"ABORTED", "FAILED", "COMPLETED"} and record.poll_count < self.max_polls:
                snapshot = record.poll()
                event("INFO" if snapshot["state"] == "ABORTED" else "WARNING" if snapshot["state"] == "IN_PROGRESS" else "ERROR",
                      component, "LRC status polled", command_id=record.command_id,
                      poll_count=record.poll_count, lrc_state=record.state)
            if record.state == "IN_PROGRESS":
                record._transition("FAILED", "Simulator maximum poll count reached")
            if record.state == "ABORTED":
                transition(component, "ABORTED", "Downstream Abort LRC completed")
            else:
                transition(component, "FAULT", f"Downstream Abort ended in {record.state}")
            branch_results[component] = record.to_dict()

        failures = [name for name, result in branch_results.items() if result["state"] != "ABORTED"]
        if failures:
            transition("TMC", "FAULT", "Abort aggregation failed for: " + ", ".join(failures))
        else:
            transition("TMC", "ABORTED", "CSP and SDP Abort LRCs both completed")

        checks = [
            {"name": "TMC entered ABORTING", "passed": any(t["component"] == "TMC" and t["to"] == "ABORTING" for t in transitions),
             "expected": "ABORTING", "observed": "ABORTING"},
            {"name": "CSP Abort completed", "passed": branch_results["CSP"]["state"] == "ABORTED",
             "expected": "ABORTED", "observed": branch_results["CSP"]["state"]},
            {"name": "SDP Abort completed", "passed": branch_results["SDP"]["state"] == "ABORTED",
             "expected": "ABORTED", "observed": branch_results["SDP"]["state"]},
            {"name": "TMC aggregate state matches downstream outcomes",
             "passed": states["TMC"] == ("ABORTED" if not failures else "FAULT"),
             "expected": "ABORTED" if not failures else "FAULT", "observed": states["TMC"]},
        ]
        return {
            "experiment_id": str(uuid.uuid4()), "started_at": started, "completed_at": _now(),
            "passed": all(c["passed"] for c in checks),
            "summary": "Abort completed on CSP and SDP." if not failures else
                       "Abort did not complete on all downstream components: " + ", ".join(failures),
            "fault": asdict(fault), "initial_states": {"TMC": "SCANNING", "CSP": "SCANNING", "SDP": "SCANNING", "MCCS": "AVAILABLE"},
            "final_states": states, "commands": branch_results,
            "transitions": transitions, "events": events, "checks": checks,
            "metrics": {"poll_interval_ms_configured": self.poll_interval_ms,
                        "total_polls": sum(v["poll_count"] for v in branch_results.values()),
                        "failed_components": failures, "abort_successful": not failures},
        }
