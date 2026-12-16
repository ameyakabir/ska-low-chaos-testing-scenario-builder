import time
import uuid
from typing import Dict, Any, List

from .adapters.simulator import LinkFault, SimulatedLink, SimulatedSubsystem
from .events import EventCollector
from .models import ExperimentResult, Scenario, utc_now


class ScenarioOrchestrator:
    SUBSYSTEMS = ("TMC", "CSP", "SDP", "MCCS")

    def __init__(self) -> None:
        self.subsystems = {
            name: SimulatedSubsystem(name) for name in self.SUBSYSTEMS
        }

    def _snapshot(self, phase: str) -> Dict[str, Any]:
        return {
            "phase": phase,
            "timestamp": utc_now(),
            "states": {
                name: subsystem.state
                for name, subsystem in self.subsystems.items()
            },
        }

    def _request(self, source: str, target: str, operation: str,
                 link: SimulatedLink) -> Dict[str, Any]:
        return self.subsystems[source].execute(operation, link)

    def run(self, scenario: Scenario) -> ExperimentResult:
        scenario.validate()
        started_at = utc_now()
        experiment_id = str(uuid.uuid4())
        events = EventCollector()
        link = SimulatedLink(scenario.source_subsystem, scenario.target_subsystem)
        state_history: List[Dict[str, Any]] = []
        requests: Dict[str, Dict[str, Any]] = {}

        events.emit(
            "INFO", "Orchestrator", f"Starting scenario: {scenario.name}",
            mode="SIMULATION", operation=scenario.operation,
        )
        events.emit(
            "INFO", "SubsystemRegistry", "Registered simulated subsystems",
            subsystems=list(self.SUBSYSTEMS),
        )

        state_history.append(self._snapshot("initial"))
        requests["baseline"] = self._request(
            scenario.source_subsystem, scenario.target_subsystem,
            scenario.operation, link,
        )
        events.emit(
            "INFO" if requests["baseline"]["success"] else "ERROR",
            scenario.source_subsystem, "Baseline request completed",
            response=requests["baseline"],
        )
        state_history.append(self._snapshot("baseline"))

        fault_started = time.perf_counter()
        detection_started = time.perf_counter()
        try:
            link.inject(LinkFault(
                scenario.fault.mode,
                scenario.fault.injected_latency_ms,
                scenario.fault.request_timeout_ms,
            ))
            events.emit(
                "WARNING", "FaultManager",
                f"Injected {scenario.fault.mode} fault on "
                f"{scenario.source_subsystem} -> {scenario.target_subsystem}",
                mode=scenario.fault.mode,
            )
            requests["faulted"] = self._request(
                scenario.source_subsystem, scenario.target_subsystem,
                scenario.operation, link,
            )
            detection_ms = (time.perf_counter() - detection_started) * 1000
            events.emit(
                "ERROR" if not requests["faulted"]["success"] else "INFO",
                scenario.source_subsystem, "Faulted request completed",
                response=requests["faulted"],
            )
            state_history.append(self._snapshot("faulted"))
        finally:
            link.restore()
            fault_duration_ms = (time.perf_counter() - fault_started) * 1000
            events.emit(
                "INFO", "FaultManager",
                f"Restored link {scenario.source_subsystem} -> {scenario.target_subsystem}",
            )

        recovery_started = time.perf_counter()
        requests["recovery"] = self._request(
            scenario.source_subsystem, scenario.target_subsystem,
            scenario.operation, link,
        )
        recovery_ms = (time.perf_counter() - recovery_started) * 1000
        events.emit(
            "INFO" if requests["recovery"]["success"] else "ERROR",
            scenario.source_subsystem, "Recovery request completed",
            response=requests["recovery"],
        )
        state_history.append(self._snapshot("recovery"))

        target_impact = not requests["faulted"]["success"]
        checks = [
            {
                "name": "Baseline request succeeds",
                "passed": bool(requests["baseline"]["success"]),
                "expected": "SUCCESS",
                "observed": requests["baseline"]["status"],
            },
            {
                "name": "Injected fault causes request failure",
                "passed": not bool(requests["faulted"]["success"]),
                "expected": "Failure",
                "observed": requests["faulted"]["status"],
            },
            {
                "name": "Source subsystem enters fault state",
                "passed": state_history[2]["states"][scenario.source_subsystem] == "FAULT",
                "expected": "FAULT",
                "observed": state_history[2]["states"][scenario.source_subsystem],
            },
            {
                "name": "Fault is restored",
                "passed": not link.is_faulted,
                "expected": "Restored",
                "observed": "Restored" if not link.is_faulted else "Active",
            },
            {
                "name": "Recovery request succeeds",
                "passed": bool(requests["recovery"]["success"]),
                "expected": "SUCCESS",
                "observed": requests["recovery"]["status"],
            },
            {
                "name": "Source subsystem returns to READY",
                "passed": self.subsystems[scenario.source_subsystem].state == "READY",
                "expected": "READY",
                "observed": self.subsystems[scenario.source_subsystem].state,
            },
        ]
        passed = all(item["passed"] for item in checks)
        summary = (
            "All resilience checks passed in simulation."
            if passed else
            "One or more resilience checks failed; inspect the state history and event timeline."
        )
        impact = {
            "affected_subsystems": [scenario.source_subsystem] if target_impact else [],
            "communication_path": f"{scenario.source_subsystem} -> {scenario.target_subsystem}",
            "target_endpoint": scenario.target_subsystem,
            "target_endpoint_state": self.subsystems[scenario.target_subsystem].state,
            "description": (
                f"The simulated {scenario.source_subsystem} request failed while "
                f"communicating with {scenario.target_subsystem}. The target's internal "
                "state is not changed by this link-level fault."
            ),
        }
        metrics = {
            "fault_detection_duration_ms": round(detection_ms, 3),
            "fault_active_duration_ms": round(fault_duration_ms, 3),
            "recovery_request_duration_ms": round(recovery_ms, 3),
            "recovery_successful": bool(requests["recovery"]["success"]),
        }
        events.emit("INFO" if passed else "ERROR", "Orchestrator", summary, passed=passed)

        return ExperimentResult(
            experiment_id=experiment_id,
            scenario_id=scenario.scenario_id,
            scenario_name=scenario.name,
            started_at=started_at,
            completed_at=utc_now(),
            passed=passed,
            summary=summary,
            checks=checks,
            events=events.events,
            request_results=requests,
            state_history=state_history,
            impact_analysis=impact,
            metrics=metrics,
        )
