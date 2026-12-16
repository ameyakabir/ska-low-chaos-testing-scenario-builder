from .adapters.simulator import LinkFault, SimulatedLink
from .models import FaultSpec


class FaultManager:
    def __init__(self, link: SimulatedLink, event_collector) -> None:
        self.link = link
        self.events = event_collector

    def inject(self, spec: FaultSpec) -> None:
        spec.validate()
        self.link.inject(
            LinkFault(
                mode=spec.mode,
                injected_latency_ms=spec.injected_latency_ms,
                request_timeout_ms=spec.request_timeout_ms,
            )
        )
        self.events.emit(
            "WARNING",
            "FaultManager",
            f"Injected {spec.mode} fault on {spec.source} -> {spec.target}",
            mode=spec.mode,
            injected_latency_ms=spec.injected_latency_ms,
            request_timeout_ms=spec.request_timeout_ms,
        )

    def restore(self) -> None:
        self.link.restore()
        self.events.emit("INFO", "FaultManager", f"Restored link {self.link.source} -> {self.link.target}")
