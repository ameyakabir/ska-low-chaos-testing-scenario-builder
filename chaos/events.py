from typing import Any, Dict, List
from .models import ExperimentEvent, utc_now


class EventCollector:
    def __init__(self) -> None:
        self._events: List[ExperimentEvent] = []

    def emit(self, level: str, component: str, message: str, **details: Any) -> None:
        self._events.append(
            ExperimentEvent(
                timestamp=utc_now(),
                level=level.upper(),
                component=component,
                message=message,
                details=details,
            )
        )

    @property
    def events(self) -> List[Dict[str, Any]]:
        return [event.to_dict() for event in self._events]
