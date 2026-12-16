"""Simulation-only TMC CentralNode routing for resource allocation commands."""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class CentralNodeRoute:
    command: str
    subarray_id: str
    endpoint: str = "low-tmc/central-node/0"
    accepted: bool = True
    message: str = "Routed through simulated CentralNode"


class SimulatedCentralNode:
    """Records Assign/Release routing; it never creates a Tango connection."""
    ROUTED_COMMANDS = frozenset({"AssignResources", "ReleaseAllResources"})

    def route(self, command: str, subarray_id: str) -> CentralNodeRoute | None:
        if command not in self.ROUTED_COMMANDS:
            return None
        return CentralNodeRoute(command=command, subarray_id=subarray_id)
