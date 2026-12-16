from dataclasses import dataclass
from typing import Dict, Any, Optional


@dataclass
class LinkFault:
    mode: str
    injected_latency_ms: int
    request_timeout_ms: int


class SimulatedLink:
    """Directed in-process link; never changes real network traffic."""

    def __init__(self, source: str, target: str) -> None:
        self.source = source
        self.target = target
        self.fault: Optional[LinkFault] = None

    @property
    def is_faulted(self) -> bool:
        return self.fault is not None

    def inject(self, fault: LinkFault) -> None:
        self.fault = fault

    def restore(self) -> None:
        self.fault = None

    def transmit(self, operation: str) -> Dict[str, Any]:
        if self.fault is None:
            return {
                "success": True, "status": "SUCCESS",
                "message": f"{operation} accepted by {self.target}",
                "latency_ms": 20,
            }
        fault = self.fault
        if fault.mode == "unavailable":
            return {
                "success": False, "status": "UNAVAILABLE",
                "message": f"{self.target} endpoint unavailable",
                "latency_ms": 0,
            }
        if fault.mode == "timeout":
            return {
                "success": False, "status": "TIMEOUT",
                "message": f"{operation} timed out waiting for {self.target}",
                "latency_ms": fault.request_timeout_ms + 1,
            }
        if fault.mode == "latency":
            if fault.injected_latency_ms > fault.request_timeout_ms:
                return {
                    "success": False, "status": "TIMEOUT",
                    "message": "Injected latency exceeded request timeout",
                    "latency_ms": fault.injected_latency_ms,
                }
            return {
                "success": True, "status": "DELAYED_SUCCESS",
                "message": f"{operation} completed after injected delay",
                "latency_ms": fault.injected_latency_ms,
            }
        return {
            "success": False, "status": "ERROR",
            "message": "Unknown simulated fault", "latency_ms": 0,
        }


class SimulatedSubsystem:
    """Generic state model for the MVP; not an authoritative SKA state machine."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.state = "READY"

    def set_state(self, state: str) -> None:
        self.state = state

    def health(self) -> Dict[str, Any]:
        return {
            "subsystem": self.name,
            "state": self.state,
            "healthy": self.state == "READY",
        }

    def execute(self, operation: str, link: SimulatedLink) -> Dict[str, Any]:
        self.state = "BUSY"
        response = link.transmit(operation)
        self.state = "READY" if response["success"] else "FAULT"
        return {
            **response,
            "source": self.name,
            "target": link.target,
            "operation": operation,
            "source_state_after_request": self.state,
        }
