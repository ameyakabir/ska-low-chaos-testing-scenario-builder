from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List
from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class FaultSpec:
    source: str = "TMC"
    target: str = "CSP"
    mode: str = "unavailable"  # unavailable | timeout | latency
    injected_latency_ms: int = 2500
    request_timeout_ms: int = 1000

    def validate(self) -> None:
        if self.mode not in {"unavailable", "timeout", "latency"}:
            raise ValueError(f"Unsupported fault mode: {self.mode}")
        if self.source == self.target:
            raise ValueError("Fault source and target must be different.")
        if self.injected_latency_ms < 0 or self.request_timeout_ms <= 0:
            raise ValueError("Latency must be >= 0 and timeout must be > 0.")


@dataclass
class Scenario:
    scenario_id: str
    name: str
    description: str
    source_subsystem: str
    target_subsystem: str
    operation: str
    fault: FaultSpec

    def validate(self) -> None:
        supported = {"TMC", "CSP", "SDP", "MCCS"}
        if not self.scenario_id or not self.name:
            raise ValueError("Scenario ID and name are required.")
        if self.source_subsystem not in supported or self.target_subsystem not in supported:
            raise ValueError("Subsystem must be one of TMC, CSP, SDP or MCCS.")
        if self.operation not in {"AssignResources", "Configure", "Start", "Stop"}:
            raise ValueError(f"Unsupported operation: {self.operation}")
        self.fault.validate()
        if self.source_subsystem != self.fault.source or self.target_subsystem != self.fault.target:
            raise ValueError("Scenario endpoints must match the fault endpoints.")


@dataclass
class ExperimentEvent:
    timestamp: str
    level: str
    component: str
    message: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ExperimentResult:
    experiment_id: str
    scenario_id: str
    scenario_name: str
    started_at: str
    completed_at: str
    passed: bool
    summary: str
    checks: List[Dict[str, Any]]
    events: List[Dict[str, Any]]
    request_results: Dict[str, Dict[str, Any]]
    state_history: List[Dict[str, Any]]
    impact_analysis: Dict[str, Any]
    metrics: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
