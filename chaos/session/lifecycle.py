"""Simplified SKA-Low lifecycle command rules used by v0.7 simulations.

The obsState names follow the generic ska-tango-base subarray ObsState enum
(EMPTY, RESOURCING, IDLE, CONFIGURING, READY, SCANNING, ABORTING, ABORTED,
RESETTING, FAULT, RESTARTING). In that model ``End`` and ``EndScan`` have no
transitional obsState and ``ReleaseAllResources`` passes through RESOURCING.

These are educational simulation rules, not release-pinned Tango contracts.
Verify against the pinned SKA-Low release before relying on them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# allowed: obsStates (TMC and leaf) from which the command is accepted
# transitional: obsState entered on acceptance (None = no transitional state)
# target: obsState reached on successful completion
LIFECYCLE = {
    "ObsReset": {"allowed": {"ABORTED", "FAULT"}, "transitional": "RESETTING", "target": "IDLE"},
    "End": {"allowed": {"READY"}, "transitional": None, "target": "IDLE"},
    "EndScan": {"allowed": {"SCANNING"}, "transitional": None, "target": "READY"},
    "ReleaseAllResources": {"allowed": {"IDLE"}, "transitional": "RESOURCING", "target": "EMPTY"},
}


@dataclass
class LifecycleSimulator:
    """Apply a lifecycle command atomically to a simulated subarray and its leaves.

    A lightweight, LRC-free illustration of the rules table above. Full LRC-based
    lifecycle execution (fan-out, polling, faults) lives in ``ObservationSession``.
    """
    subarray_id: str = "subarray-01"
    states: dict[str, str] = field(default_factory=lambda: {"TMC": "EMPTY", "CSP": "EMPTY", "SDP": "EMPTY", "MCCS": "EMPTY"})
    resources_allocated: bool = False
    history: list[dict[str, Any]] = field(default_factory=list)

    def execute(self, command: str) -> dict[str, Any]:
        if command not in LIFECYCLE:
            raise ValueError(f"Unsupported lifecycle command: {command}")
        rule = LIFECYCLE[command]
        before = dict(self.states)
        blocked = {k: v for k, v in self.states.items() if v not in rule["allowed"]}
        if blocked:
            result = {"command": command, "accepted": False, "passed": False, "before": before,
                      "after": dict(self.states), "reason": f"Not allowed from states: {blocked}"}
            self.history.append(result)
            return result
        for component in self.states:
            self.states[component] = rule["target"]
        if command == "ReleaseAllResources":
            self.resources_allocated = False
        result = {"command": command, "accepted": True, "passed": True, "before": before,
                  "after": dict(self.states), "reason": f"{command} completed in simulation"}
        self.history.append(result)
        return result

    def to_dict(self) -> dict[str, Any]:
        return {"subarray_id": self.subarray_id, "states": dict(self.states),
                "resources_allocated": self.resources_allocated, "history": list(self.history)}
