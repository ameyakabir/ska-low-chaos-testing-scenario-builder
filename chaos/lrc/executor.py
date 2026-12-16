"""Deterministic asynchronous long-running-command executor.

The simplified profile retains the original teaching executor.  The pinned
SKA-Low profile enables queue semantics modelled on ska-tango-base 1.7.0:

* one ordinary worker per component by default;
* one additional reserved execution slot for the Abort operation;
* at most 32 outstanding submissions per component (queued + running);
* queued tasks are ABORTED when queue abort starts;
* running tasks receive an abort request but continue until they resolve;
* new submissions are rejected while that component's queue is aborting.

This remains a deterministic simulator, not a Tango implementation.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

QUEUED = "QUEUED"
IN_PROGRESS = "IN_PROGRESS"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
ABORTED = "ABORTED"
REJECTED = "REJECTED"
NOT_FOUND = "NOT_FOUND"

TERMINAL_STATES = frozenset({COMPLETED, FAILED, ABORTED, REJECTED})
OUTCOMES = frozenset({"success", "delayed", "hang", "fail", "reject", "unavailable", "not_allowed"})
RESULT_FOR_STATE = {COMPLETED: "OK", FAILED: "FAILED", ABORTED: "ABORTED", REJECTED: "REJECTED"}
TANGO_ID_EPOCH_S = 1_800_000_000


class CommunicationError(RuntimeError):
    """Simulated client-side connection failure (no command ID is issued)."""


@dataclass
class Behaviour:
    """How one submitted command behaves on the simulated device."""
    outcome: str = "success"
    delay_polls: int = 1
    reason: str = ""
    abort_response: str = "complete"  # complete | aborted (task cooperates with abort event)

    def validate(self) -> None:
        if self.outcome not in OUTCOMES:
            raise ValueError(f"Unsupported LRC outcome: {self.outcome}")
        if self.delay_polls < 1:
            raise ValueError("delay_polls must be at least 1")
        if self.abort_response not in {"complete", "aborted"}:
            raise ValueError("abort_response must be complete or aborted")


class SimClock:
    """Simulated time in milliseconds; one tick equals one poll interval."""

    def __init__(self, poll_interval_ms: int) -> None:
        if poll_interval_ms < 1:
            raise ValueError("poll_interval_ms must be at least 1")
        self.poll_interval_ms = poll_interval_ms
        self.ticks = 0

    @property
    def now_ms(self) -> int:
        return self.ticks * self.poll_interval_ms

    def advance(self) -> None:
        self.ticks += 1


class LRCCommand:
    """One long-running command on one simulated component."""

    def __init__(self, command_id: str, component: str, command: str,
                 behaviour: Behaviour, clock: SimClock, executor_key: str | None = None,
                 event_sink=None) -> None:
        self.command_id = command_id
        self.component = component
        self.executor_key = executor_key or component
        self.command = command
        self.outcome = behaviour.outcome
        self.delay_polls = behaviour.delay_polls
        self.reason = behaviour.reason
        self.abort_response = behaviour.abort_response
        self.clock = clock
        self._event_sink = event_sink
        self.submitted_at_ms = clock.now_ms
        self.started_at_ms: int | None = None
        self.state = QUEUED
        self.message = ""
        self.poll_count = 0
        self.completed_at_ms: int | None = None
        self.history: list[dict[str, Any]] = [
            {"sim_time_ms": clock.now_ms, "from": None, "to": QUEUED, "reason": "Command queued"}]
        if self._event_sink:
            self._event_sink("submitted", self, {"initial_state": QUEUED})
            self._event_sink("queued", self, {"queue_position": None})
        self.result_code: str | None = None
        self.immediate_return: tuple[str, str] | None = None
        self.abort_requested = False
        self.abort_requested_at_ms: int | None = None
        self.is_abort_command = command == "Abort"
        self.resolve_at_tick: int | None = (
            None if behaviour.outcome == "hang" or self.is_abort_command
            else clock.ticks + behaviour.delay_polls)

    def transition(self, state: str, reason: str, result_code: str | None = None) -> None:
        old, self.state, self.message = self.state, state, reason
        if state == IN_PROGRESS and self.started_at_ms is None:
            self.started_at_ms = self.clock.now_ms
        if state in TERMINAL_STATES:
            self.completed_at_ms = self.clock.now_ms
            self.result_code = result_code or RESULT_FOR_STATE[state]
        self.history.append({"sim_time_ms": self.clock.now_ms, "from": old, "to": state, "reason": reason})
        if self._event_sink:
            if state == IN_PROGRESS and old != IN_PROGRESS:
                kind = "abort_started" if self.is_abort_command else "started"
            elif state in TERMINAL_STATES:
                kind = "terminal"
            else:
                kind = "state_transition"
            self._event_sink(kind, self, {"from": old, "to": state, "reason": reason,
                                          "result_code": self.result_code})

    def request_abort(self, reason: str = "Abort requested; task is allowed to finish") -> None:
        if self.is_terminal or self.abort_requested:
            return
        self.abort_requested = True
        self.abort_requested_at_ms = self.clock.now_ms
        self.history.append({"sim_time_ms": self.clock.now_ms, "from": self.state,
                             "to": self.state, "reason": reason})
        if self._event_sink:
            self._event_sink("abort_requested", self, {"reason": reason})

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id, "component": self.component, "executor_key": self.executor_key,
            "command": self.command,
            "state": self.state, "message": self.message, "injected_outcome": self.outcome,
            "abort_response": self.abort_response,
            "poll_count": self.poll_count, "submitted_at_ms": self.submitted_at_ms,
            "started_at_ms": self.started_at_ms, "completed_at_ms": self.completed_at_ms,
            "queue_wait_ms": (self.started_at_ms - self.submitted_at_ms
                              if self.started_at_ms is not None else None),
            "execution_duration_ms": (self.completed_at_ms - self.started_at_ms
                                       if self.completed_at_ms is not None and self.started_at_ms is not None else None),
            "total_duration_ms": (self.completed_at_ms - self.submitted_at_ms
                                  if self.completed_at_ms is not None else None),
            "result_code": self.result_code,
            "immediate_return": list(self.immediate_return) if self.immediate_return else None,
            "abort_requested": self.abort_requested,
            "abort_requested_at_ms": self.abort_requested_at_ms,
            "history": list(self.history),
        }


class SimulatedLRCExecutor:
    """Accept commands, advance them on a simulated clock and answer polls.

    ``max_queued`` is the maximum number of outstanding submissions per
    component (queued + executing), matching the pinned executor's input
    queue counter. ``max_executing`` is the number of ordinary workers; Abort
    uses a separate reserved lane and is not counted against ordinary work.
    """

    def __init__(self, clock: SimClock, id_style: str = "sim", *, queue_enabled: bool = False,
                 max_queued: int = 32, max_executing: int = 1) -> None:
        if id_style not in {"sim", "tango"}:
            raise ValueError("id_style must be 'sim' or 'tango'")
        if max_queued < 0 or max_executing < 1:
            raise ValueError("max_queued must be >= 0 and max_executing must be >= 1")
        self.clock = clock
        self.id_style = id_style
        self.queue_enabled = queue_enabled
        # ska-tango-base 1.7.0 normalises a non-positive queue limit to one.
        self.max_queued = max_queued if max_queued > 0 else (1 if queue_enabled else 0)
        self.max_executing = max_executing
        self.commands: dict[str, LRCCommand] = {}
        self._sequence = 0
        self._aborting_components: set[str] = set()
        self._event_sequence = 0
        self.lifecycle_events: list[dict[str, Any]] = []

    def _emit_event(self, event_type: str, record: LRCCommand | None = None,
                    details: dict[str, Any] | None = None, *, executor_key: str | None = None) -> None:
        """Append one ordered, simulated lifecycle event."""
        self._event_sequence += 1
        self.lifecycle_events.append({
            "sequence": self._event_sequence,
            "sim_time_ms": self.clock.now_ms,
            "event": event_type,
            "command_id": record.command_id if record else None,
            "component": record.component if record else None,
            "executor_key": record.executor_key if record else executor_key,
            "command": record.command if record else None,
            "details": dict(details or {}),
        })

    def new_id(self, component: str, command: str) -> str:
        self._sequence += 1
        if self.id_style == "tango":
            return f"{TANGO_ID_EPOCH_S + self.clock.now_ms / 1000:.3f}_{self._sequence:010d}_{command}"
        return f"sim-{self._sequence:04d}-{component.lower()}-{command}"

    def _component_records(self, component: str) -> list[LRCCommand]:
        """Records owned by one executor instance (device FQDN/subarray key)."""
        return [r for r in self.commands.values() if r.executor_key == component]

    def _outstanding(self, component: str) -> int:
        return sum(not r.is_terminal for r in self._component_records(component))

    def submit(self, component: str, command: str, behaviour: Behaviour,
               *, queue_key: str | None = None) -> LRCCommand:
        """Submit a command; raises CommunicationError for an unreachable endpoint.

        ``queue_key`` distinguishes separate device instances (for example
        subarray-01/CSP from subarray-02/CSP) while preserving the logical
        component name in reports.
        """
        behaviour.validate()
        if behaviour.outcome == "unavailable":
            raise CommunicationError(
                f"{component}: ConnectionFailed / TRANSIENT_ConnectFailed (simulated) - {command} not delivered")

        command_id = self.new_id(component, command)
        executor_key = queue_key or component
        record = LRCCommand(command_id, component, command, behaviour, self.clock, executor_key,
                            event_sink=self._emit_event)
        self.commands[command_id] = record

        if behaviour.outcome == "reject":
            message = behaviour.reason or f"{command} rejected by {component} (simulated)"
            record.transition(REJECTED, message)
            record.immediate_return = ("REJECTED", message)
            return record

        if not self.queue_enabled:
            if behaviour.outcome != "hang":
                record.resolve_at_tick = self.clock.ticks + behaviour.delay_polls
            record.transition(IN_PROGRESS, "Command accepted and executing")
            record.immediate_return = ("STARTED" if command == "Abort" else "QUEUED", command_id)
            return record

        # Abort is a privileged operation in the reserved executor lane.
        if command == "Abort":
            self.begin_abort(executor_key)
            record.transition(IN_PROGRESS, "Abort running in reserved executor slot")
            record.immediate_return = ("STARTED", command_id)
            return record

        if executor_key in self._aborting_components:
            record.transition(REJECTED, "Queue is being aborted", result_code="REJECTED")
            record.immediate_return = ("REJECTED", "Queue is being aborted")
            return record

        if self._outstanding(executor_key) - 1 >= self.max_queued:
            message = f"Input queue supports a maximum of {self.max_queued} commands"
            record.transition(REJECTED, message, result_code="REJECTED")
            record.immediate_return = ("REJECTED", message)
            return record

        active = sum(r.state == IN_PROGRESS and not r.is_abort_command
                     for r in self._component_records(executor_key))
        if active < self.max_executing:
            record.transition(IN_PROGRESS, "Command accepted and executing")
        else:
            record.message = "Waiting in LRC queue"
        record.immediate_return = ("QUEUED", command_id)
        return record

    def _schedule_queued(self, component: str | None = None) -> None:
        if not self.queue_enabled:
            return
        components = [component] if component is not None else list(dict.fromkeys(
            r.executor_key for r in self.commands.values()))
        for comp in components:
            if comp in self._aborting_components:
                continue
            active = sum(r.state == IN_PROGRESS and not r.is_abort_command
                         for r in self._component_records(comp))
            waiting = [r for r in self._component_records(comp) if r.state == QUEUED]
            for record in waiting[:max(0, self.max_executing - active)]:
                record.transition(IN_PROGRESS, "Dequeued; command is now executing")
                if record.outcome != "hang":
                    record.resolve_at_tick = self.clock.ticks + record.delay_polls
                active += 1

    def _finish_abort_if_drained(self, component: str) -> None:
        if component not in self._aborting_components:
            return
        records = self._component_records(component)
        active = [r for r in records if r.state == IN_PROGRESS and not r.is_abort_command]
        abort_command_pending = any(r.is_abort_command and not r.is_terminal for r in records)
        if not active and not abort_command_pending:
            self._aborting_components.discard(component)
            self._emit_event("abort_barrier_released", executor_key=component,
                             details={"remaining_running": 0, "abort_commands_pending": 0})

    def begin_abort(self, component: str, reason: str = "Command has been aborted") -> dict[str, int]:
        """Begin executor abort: abort waiters, request abort of running work, drain asynchronously."""
        if not self.queue_enabled:
            return {"aborted_queued": 0, "abort_requested_running": 0}
        was_aborting = component in self._aborting_components
        self._aborting_components.add(component)
        if not was_aborting:
            self._emit_event("abort_barrier_started", executor_key=component,
                             details={"reason": reason})
        else:
            self._emit_event("abort_barrier_reentered", executor_key=component,
                             details={"reason": reason})
        aborted_queued = 0
        abort_requested_running = 0
        for record in self._component_records(component):
            if record.is_abort_command:
                continue
            if record.state == QUEUED:
                record.transition(ABORTED, reason, result_code="ABORTED")
                aborted_queued += 1
            elif record.state == IN_PROGRESS:
                if not record.abort_requested:
                    record.request_abort()
                    abort_requested_running += 1
        self._finish_abort_if_drained(component)
        return {"aborted_queued": aborted_queued,
                "abort_requested_running": abort_requested_running}

    def abort_queued(self, reason: str = "Command has been aborted", component: str | None = None) -> int:
        """Compatibility wrapper that starts queue abort and returns aborted waiter count."""
        if component is not None:
            return self.begin_abort(component, reason)["aborted_queued"]
        total = 0
        for comp in dict.fromkeys(r.executor_key for r in self.commands.values()):
            total += self.begin_abort(comp, reason)["aborted_queued"]
        return total

    def queue_snapshot(self) -> dict[str, Any]:
        queued = sum(r.state == QUEUED for r in self.commands.values())
        executing = sum(r.state == IN_PROGRESS and not r.is_abort_command for r in self.commands.values())
        aborting = sum(r.state == IN_PROGRESS and r.is_abort_command for r in self.commands.values())
        return {
            "queued": queued,
            "executing": executing,
            "outstanding": sum(not r.is_terminal for r in self.commands.values()),
            "lifecycle_event_count": len(self.lifecycle_events),
            "abort_commands": aborting,
            "abort_requested": sum(r.abort_requested and not r.is_terminal for r in self.commands.values()),
            "aborted": sum(r.state == ABORTED for r in self.commands.values()),
            "completed": sum(r.state == COMPLETED for r in self.commands.values()),
            "rejected": sum(r.state == REJECTED for r in self.commands.values()),
            "aborting_components": len(self._aborting_components),
            "max_queued": self.max_queued if self.queue_enabled else 0,
            "max_executing": self.max_executing if self.queue_enabled else 0,
            "reserved_abort_slots": 1 if self.queue_enabled else 0,
            "components": {
                key: {
                    "queued": sum(r.state == QUEUED for r in self._component_records(key)),
                    "executing": sum(r.state == IN_PROGRESS and not r.is_abort_command
                                     for r in self._component_records(key)),
                    "aborting": key in self._aborting_components,
                    "outstanding": self._outstanding(key),
                    "max_outstanding": self.max_queued if self.queue_enabled else 0,
                    "oldest_queued_at_ms": min((r.submitted_at_ms for r in self._component_records(key)
                                                 if r.state == QUEUED), default=None),
                }
                for key in dict.fromkeys(r.executor_key for r in self.commands.values())
            },
        }

    def command_timeline(self, command_id: str) -> list[dict[str, Any]]:
        """Return the ordered simulator lifecycle events for one command."""
        return [dict(event) for event in self.lifecycle_events if event["command_id"] == command_id]

    def protocol_snapshot(self, executor_key: str | None = None) -> dict[str, Any]:
        """Expose simulator-side lrcQueue/lrcExecuting/lrcFinished-style views.

        These are report structures only; they are not Tango attributes.
        """
        records = [r for r in self.commands.values()
                   if executor_key is None or r.executor_key == executor_key]
        return {
            "simulator_only": True,
            "executor_key": executor_key,
            "lrcQueue": [r.to_dict() for r in records if r.state == QUEUED],
            "lrcExecuting": [r.to_dict() for r in records
                             if r.state == IN_PROGRESS],
            "lrcFinished": [r.to_dict() for r in records if r.is_terminal],
        }

    def lifecycle_snapshot(self, executor_key: str | None = None) -> dict[str, Any]:
        events = [dict(e) for e in self.lifecycle_events
                  if executor_key is None or e["executor_key"] == executor_key]
        return {"simulator_only": True, "event_count": len(events), "events": events}

    def tick(self) -> list[LRCCommand]:
        """Advance one poll interval; resolve due work and release abort barriers."""
        self.clock.advance()
        resolved: list[LRCCommand] = []
        for record in list(self.commands.values()):
            if record.state != IN_PROGRESS or (self.queue_enabled and record.is_abort_command) \
                    or record.resolve_at_tick is None:
                continue
            if self.clock.ticks >= record.resolve_at_tick:
                if record.abort_requested and record.abort_response == "aborted":
                    record.transition(ABORTED, "Task cooperatively stopped after abort request",
                                      result_code="ABORTED")
                elif record.outcome == "not_allowed":
                    record.transition(REJECTED, record.reason or f"{record.command} not allowed on {record.component}",
                                      result_code="NOT_ALLOWED")
                elif record.outcome == "fail":
                    record.transition(FAILED, record.reason
                                      or f"{record.command} failed on {record.component} (simulated)")
                else:
                    record.transition(COMPLETED, f"{record.command} completed on {record.component}")
                resolved.append(record)

        if self.queue_enabled:
            for component in list(self._aborting_components):
                self._finish_abort_if_drained(component)
            # Abort LRC completes only after the normal worker has drained.
            for record in self.commands.values():
                if record.state != IN_PROGRESS or not record.is_abort_command:
                    continue
                active = any(r.executor_key == record.executor_key and r.state == IN_PROGRESS
                             and not r.is_abort_command for r in self.commands.values())
                if not active and self.clock.ticks >= record.submitted_at_ms // self.clock.poll_interval_ms + record.delay_polls:
                    if record.outcome == "fail":
                        record.transition(FAILED, record.reason or f"Abort failed on {record.component}")
                    elif record.outcome == "not_allowed":
                        record.transition(REJECTED, record.reason or f"Abort not allowed on {record.component}",
                                          result_code="NOT_ALLOWED")
                    elif record.outcome != "hang":
                        record.transition(COMPLETED, f"Abort completed on {record.component}")
                    if record.is_terminal:
                        resolved.append(record)
            for component in dict.fromkeys(r.executor_key for r in self.commands.values()):
                self._finish_abort_if_drained(component)
                self._schedule_queued(component)
        return resolved

    def check_status(self, command_id: str) -> dict[str, Any]:
        record = self.commands.get(command_id)
        if record is None:
            return {"command_id": command_id, "status": NOT_FOUND, "message": "Unknown command ID"}
        record.poll_count += 1
        return {"command_id": command_id, "status": record.state, "message": record.message,
                "poll_count": record.poll_count, "sim_time_ms": self.clock.now_ms,
                "abort_requested": record.abort_requested}

    def abort(self, command_id: str, reason: str = "Command has been aborted") -> bool:
        """Abort a command directly (legacy/simplified profile behaviour)."""
        record = self.commands.get(command_id)
        if record is None or record.is_terminal:
            return False
        if self.queue_enabled and not record.is_abort_command:
            record.request_abort(reason)
            self.begin_abort(record.executor_key, reason)
            return True
        record.transition(ABORTED, reason)
        return True

    def fail(self, command_id: str, reason: str) -> bool:
        record = self.commands.get(command_id)
        if record is None or record.is_terminal:
            return False
        record.transition(FAILED, reason)
        if self.queue_enabled:
            self._finish_abort_if_drained(record.executor_key)
            self._schedule_queued(record.executor_key)
        return True

    def in_progress(self, component: str | None = None) -> list[LRCCommand]:
        return [r for r in self.commands.values()
                if r.state == IN_PROGRESS and (component is None or r.component == component)]
