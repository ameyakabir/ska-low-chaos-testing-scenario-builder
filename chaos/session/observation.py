"""End-to-end SKA-Low observation session: AssignResources -> Configure -> Scan
(-> EndScan -> End -> ReleaseAllResources) -> Abort -> recovery, with every
downstream command executed as a simulated LRC.

Version 0.6 extensions:
- Full MCCS subarray state machine (``mccs_mode="subarray"``) where MCCS participates
  as a third LRC subarray branch alongside CSP and SDP, with station/beam resource
  pool allocation, while keeping ``mccs_mode="prerequisite"`` for backwards compatibility.
- Tango-style operational gates (``admin_mode`` and ``dev_state``) per subsystem.
- Optional leaf-node sub-branch expansion (e.g., ``CSP_LEAF``, ``SDP_LEAF``, ``MCCS_BEAM``).
- Shared ``SimClock``, ``SimulatedLRCExecutor``, and ``MCCSResourcePool`` injection so
  multiple subarrays can run on a single timeline.

Version 0.8 extensions:
- Release profiles (``SessionConfig.release_profile``): "simplified" (default, v0.7 rules) or
  "ska-low-32.5.0" (rules cited from ska-tango-base 1.7.0 / ska-control-model 1.3.0, see
  ``chaos.release``): End from IDLE, ReleaseAllResources from EMPTY, ObsReset to EMPTY for
  unresourced leaves, NOT_ALLOWED rejections at execution time, tango-style command IDs and
  ResultCodes on every LRC.
- Timed events (``SessionConfig.events``): Abort, communication loss/restore, spontaneous
  leaf fault, adminMode and devState changes fired at a given session poll, so faults can
  land at any point (e.g. mid-scan) rather than only per command.

Version 0.7 extensions:
- Step-wise execution: ``steps()`` is a generator that yields every time the session
  needs the simulated clock to advance one tick. ``run()`` drives it alone; the
  interleaved coordinator drives several sessions in lockstep on one shared clock.
- Lifecycle commands EndScan, End, ReleaseAllResources and ObsReset (+ ``obsreset``
  recovery), scan duration, start offset, and simulated payload validation.

The obsState names and "allowed from" sets below are informed by the generic
ska-tango-base subarray model, simplified for teaching and chaos practice.
They are not a release-exact contract for TMC, CSP, SDP, or MCCS.
"""
from __future__ import annotations

import uuid
from collections.abc import Generator
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..lrc.executor import (COMPLETED, FAILED, IN_PROGRESS, REJECTED, Behaviour, CommunicationError,
                            LRCCommand, SimClock, SimulatedLRCExecutor)
from ..subsystems.central_node import SimulatedCentralNode
from ..subsystems.mccs import (AdminMode, DevState, MCCSResourceConflictError,
                               MCCSResourcePool, MCCSSubarrayModel)
from ..release import get_profile
from .lifecycle import LIFECYCLE
from .payloads import effective_payloads, first_violation, schema_id, validate_all

CORE_LEAVES = ("CSP", "SDP")
FULL_LEAVES = ("CSP", "SDP", "MCCS")
# Normal stages, executed in order up to ``run_through``.
STAGES = ("AssignResources", "Configure", "Scan", "EndScan", "End", "ReleaseAllResources")
COMMANDS = (*STAGES, "Abort", "Restart", "ObsReset")

# Transitional obsState entered on accepting a command (None: no transitional state).
TRANSITIONAL = {"AssignResources": "RESOURCING", "Configure": "CONFIGURING", "Scan": None,
                "Abort": "ABORTING", "Restart": "RESTARTING",
                **{cmd: rule["transitional"] for cmd, rule in LIFECYCLE.items()}}
# obsState reached when the command completes successfully.
TARGET = {"AssignResources": "IDLE", "Configure": "READY", "Scan": "SCANNING",
          "Abort": "ABORTED", "Restart": "EMPTY",
          **{cmd: rule["target"] for cmd, rule in LIFECYCLE.items()}}
# obsStates from which a command is accepted (simplified).
ALLOWED_FROM = {
    "AssignResources": {"EMPTY", "IDLE"},
    "Configure": {"IDLE", "READY"},
    "Scan": {"READY"},
    "Abort": {"RESOURCING", "IDLE", "CONFIGURING", "READY", "SCANNING", "RESETTING"},
    "Restart": {"ABORTED", "FAULT"},
    **{cmd: set(rule["allowed"]) for cmd, rule in LIFECYCLE.items()},
}
# Commands accepted even when devState is not ON (recovery paths).
DEVSTATE_EXEMPT = {"Abort", "Restart", "ObsReset"}
# States in which TMC and all active leaves are expected to agree once settled.
SETTLED_STATES = {"EMPTY", "IDLE", "READY", "SCANNING", "ABORTED"}

BRANCH_OK = "COMPLETED"
BRANCH_FAILURES = {"FAILED", "REJECTED", "TIMED_OUT", "COMMUNICATION_FAILED"}

LEAF_NODE_MAP = {
    "CSP": "CSP_LEAF",
    "SDP": "SDP_LEAF",
    "MCCS": "MCCS_BEAM",
}
PARENT_OF = {leaf: parent for parent, leaf in LEAF_NODE_MAP.items()}

# A step generator yields ``None`` each time it needs one simulated clock tick.
Steps = Generator[None, None, Any]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _base(component: str) -> str:
    """Map a leaf-node sub-branch (e.g. CSP_LEAF) to its subsystem (CSP)."""
    return PARENT_OF.get(component, component)


@dataclass
class SessionFault:
    """A fault applied to one component's command."""
    target: str = "CSP"           # CSP | SDP | MCCS | CSP_LEAF | SDP_LEAF | MCCS_BEAM
    command: str = "Configure"    # any entry of COMMANDS
    outcome: str = "fail"         # delayed | hang | fail | reject | unavailable
    delay_polls: int = 1
    clears_after_attempts: int = 0

    def validate(self) -> None:
        valid_targets = {*FULL_LEAVES, *LEAF_NODE_MAP.values()}
        if self.target not in valid_targets:
            raise ValueError(f"Fault target must be one of {', '.join(sorted(valid_targets))}")
        if self.command not in COMMANDS:
            raise ValueError(f"Fault command must be one of {', '.join(COMMANDS)}")
        if self.outcome not in {"delayed", "hang", "fail", "reject", "unavailable"}:
            raise ValueError("Fault outcome must be delayed, hang, fail, reject or unavailable")
        if self.delay_polls < 1 or self.clears_after_attempts < 0:
            raise ValueError("delay_polls must be >= 1 and clears_after_attempts >= 0")


EVENT_ACTIONS = ("abort", "comm_loss", "comm_restore", "leaf_fault", "admin_mode", "dev_state")


@dataclass
class TimedEvent:
    """Something that happens at a given session poll, independent of which command is running.

    ``at_poll`` counts simulated ticks since this session started (including any start
    offset). Events only fire while the session is still advancing the clock.
    """
    at_poll: int = 1
    action: str = "abort"          # see EVENT_ACTIONS
    target: str | None = None      # component for every action except abort
    value: str | None = None       # adminMode / devState value for admin_mode / dev_state

    def validate(self, mccs_mode: str = "subarray") -> None:
        if self.at_poll < 0:
            raise ValueError("Timed event at_poll cannot be negative")
        if self.action not in EVENT_ACTIONS:
            raise ValueError(f"Timed event action must be one of {', '.join(EVENT_ACTIONS)}")
        if self.action == "abort":
            return
        valid = {"CSP", "SDP", "MCCS"} | ({"TMC"} if self.action in {"admin_mode", "dev_state"} else set())
        if self.action == "leaf_fault":
            valid |= set(LEAF_NODE_MAP.values())
        if self.target not in valid:
            raise ValueError(f"Timed event '{self.action}' target must be one of {', '.join(sorted(valid))}")
        if self.action == "leaf_fault" and mccs_mode == "prerequisite" and _base(self.target) == "MCCS":
            raise ValueError("leaf_fault on MCCS needs mccs_mode='subarray'")
        if self.action == "admin_mode":
            AdminMode(self.value)
        if self.action == "dev_state":
            DevState(self.value)


@dataclass
class SessionConfig:
    name: str = "Custom session"
    description: str = ""
    subarray_id: str = "subarray-01"
    run_through: str = "Scan"          # last normal stage to execute (see STAGES)
    abort: str = "none"                # none | after | during
    abort_after_polls: int = 1         # 'during': polls into the last stage before Abort
    timeout_polls: int = 3             # TMC per-branch polling budget per command
    poll_interval_ms: int = 100
    late_window_polls: int = 5         # keep observing timed-out branches for late results
    tmc_failure_policy: str = "FAULT"  # FAULT | STUCK (remain in transitional state)
    recovery: str = "none"             # none | retry | restart | obsreset
    max_retries: int = 2
    mccs_mode: str = "prerequisite"    # prerequisite (v0.5) | subarray (v0.6 full state machine)
    mccs_stations: list[int] = field(default_factory=lambda: [1, 2])
    mccs_beams: list[int] = field(default_factory=lambda: [1])
    leaf_node_fanout: bool = False     # expand CSP/SDP/MCCS into leaf-node sub-branches
    admin_modes: dict[str, str] = field(default_factory=dict)  # e.g. {"MCCS": "OFFLINE"}
    dev_states: dict[str, str] = field(default_factory=dict)   # e.g. {"CSP": "FAULT"}
    faults: list[SessionFault] = field(default_factory=list)
    expected_tmc_final: str | None = None
    expected_recovered: bool | None = None
    # v0.7
    scan_duration_polls: int = 0       # ticks spent SCANNING before the next stage / Abort
    start_after_polls: int = 0         # ticks to wait before the first command (parallel offsets)
    payload_validation: bool = False   # check simulated payloads before each leaf command
    payload_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    # v0.8
    events: list[TimedEvent] = field(default_factory=list)
    release_profile: str = "simplified"   # simplified | ska-low-32.5.0
    abort_timeout_polls: int | None = None  # separate TMC budget for Abort (None = timeout_polls)
    # Leaves that take part in Configure/Scan/EndScan/End (None = all active leaves),
    # e.g. ["MCCS"] for an MCCS-only observation; Assign/Release/Abort/Restart go to all.
    observing_subsystems: list[str] | None = None
    # v0.9 quality-monitor input; pinned profile gates Scan on this threshold.
    beam_locked_percent: float = 100.0
    ready_to_scan_threshold: float = 80.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SessionConfig":
        data = dict(data)
        data["faults"] = [f if isinstance(f, SessionFault) else SessionFault(**f)
                          for f in data.get("faults", [])]
        data["events"] = [e if isinstance(e, TimedEvent) else TimedEvent(**e)
                          for e in data.get("events", [])]
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in known})

    def validate(self) -> None:
        if self.run_through not in STAGES:
            raise ValueError(f"run_through must be one of {', '.join(STAGES)}")
        if self.abort not in {"none", "after", "during"}:
            raise ValueError("abort must be none, after or during")
        if self.tmc_failure_policy not in {"FAULT", "STUCK"}:
            raise ValueError("tmc_failure_policy must be FAULT or STUCK")
        if self.recovery not in {"none", "retry", "restart", "obsreset"}:
            raise ValueError("recovery must be none, retry, restart or obsreset")
        if self.mccs_mode not in {"prerequisite", "subarray"}:
            raise ValueError("mccs_mode must be prerequisite or subarray")
        if min(self.abort_after_polls, self.timeout_polls, self.poll_interval_ms) < 1:
            raise ValueError("abort_after_polls, timeout_polls and poll_interval_ms must be >= 1")
        if min(self.late_window_polls, self.max_retries, self.scan_duration_polls, self.start_after_polls) < 0:
            raise ValueError("late_window_polls, max_retries, scan_duration_polls and "
                             "start_after_polls cannot be negative")
        profile = get_profile(self.release_profile)  # raises on unknown profile
        if self.recovery == "obsreset" and not profile.allowed_from.get("ObsReset"):
            raise ValueError(
                f"ObsReset recovery is not supported by release profile '{self.release_profile}'"
            )
        if not 0.0 <= self.beam_locked_percent <= 100.0:
            raise ValueError("beam_locked_percent must be between 0 and 100")
        if not 0.0 <= self.ready_to_scan_threshold <= 100.0:
            raise ValueError("ready_to_scan_threshold must be between 0 and 100")
        effective_payloads(self.payload_overrides, self.release_profile)  # raises on unknown command keys
        if self.abort_timeout_polls is not None and self.abort_timeout_polls < 1:
            raise ValueError("abort_timeout_polls must be >= 1 when set")
        if self.observing_subsystems is not None:
            active = set(FULL_LEAVES if self.mccs_mode == "subarray" else CORE_LEAVES)
            if not self.observing_subsystems or not set(self.observing_subsystems) <= active:
                raise ValueError(f"observing_subsystems must be a non-empty subset of {sorted(active)}")
        for mode in self.admin_modes.values():
            AdminMode(mode)
        for st in self.dev_states.values():
            DevState(st)
        for event in self.events:
            event.validate(self.mccs_mode)
        for fault in self.faults:
            fault.validate()
            if self.mccs_mode == "prerequisite" and fault.target == "MCCS":
                if fault.command not in {"AssignResources", "Configure"} or fault.outcome not in {"fail", "unavailable"}:
                    raise ValueError(
                        "In prerequisite mode, MCCS only supports fail/unavailable during AssignResources or Configure"
                    )


class ObservationSession:
    """Runs one deterministic end-to-end session and produces a JSON-able report.

    Use ``run()`` for a standalone session. For cooperative scheduling, iterate
    ``steps()`` and advance the shared executor one tick per yield; the final
    report is the generator's return value (also stored on ``self.report``).
    """

    def __init__(
        self,
        config: SessionConfig,
        clock: SimClock | None = None,
        executor: SimulatedLRCExecutor | None = None,
        mccs_pool: MCCSResourcePool | None = None,
        event_sink: list[dict[str, Any]] | None = None,
    ) -> None:
        config.validate()
        self.config = config
        self.profile = get_profile(config.release_profile)
        self.allowed_from = self.profile.allowed_from
        self.transitional = self.profile.transitional
        self.target = self.profile.target
        self.clock = clock or SimClock(config.poll_interval_ms)
        self.executor = executor or SimulatedLRCExecutor(
            self.clock, id_style=self.profile.command_id_style,
            queue_enabled=self.profile.key == "ska-low-32.5.0",
            max_queued=32, max_executing=1)
        # Optional shared list receiving every event in causal order (interleaved runs).
        self.event_sink = event_sink
        self.central_node = SimulatedCentralNode()
        self.active_leaves: tuple[str, ...] = FULL_LEAVES if config.mccs_mode == "subarray" else CORE_LEAVES
        self.payloads = effective_payloads(config.payload_overrides, config.release_profile)

        self.states: dict[str, str] = {
            "TMC": "EMPTY",
            "CSP": "EMPTY",
            "SDP": "EMPTY",
            "MCCS": "EMPTY" if config.mccs_mode == "subarray" else "AVAILABLE",
        }
        if config.leaf_node_fanout:
            for parent in self.active_leaves:
                self.states[LEAF_NODE_MAP[parent]] = "EMPTY"

        self.admin_modes: dict[str, AdminMode] = {
            comp: AdminMode(config.admin_modes.get(comp, "ONLINE"))
            for comp in ("TMC", *FULL_LEAVES)
        }
        self.dev_states: dict[str, DevState] = {
            comp: DevState(config.dev_states.get(comp, "ON"))
            for comp in ("TMC", *FULL_LEAVES)
        }
        for comp, ds in self.dev_states.items():
            if ds == DevState.FAULT and comp in self.states:
                self.states[comp] = "FAULT"

        self.mccs_subarray = MCCSSubarrayModel(
            subarray_id=config.subarray_id,
            admin_mode=self.admin_modes["MCCS"],
            dev_state=self.dev_states["MCCS"],
            station_ids=config.mccs_stations,
            beam_ids=config.mccs_beams,
            pool=mccs_pool,
        )

        self.initial_states = dict(self.states)
        self.timeline: list[dict[str, Any]] = []
        self.transitions: list[dict[str, Any]] = []
        self.branches: list[dict[str, Any]] = []
        self.findings: list[str] = []
        self.completed_stages: list[str] = []
        self._attempts: dict[tuple[str, str], int] = {}
        self._issued_command_ids: list[str] = []
        self.first_failure_ms: int | None = None
        self.last_failure: dict[str, Any] | None = None
        self.recovery_status = "not_configured" if config.recovery == "none" else "not_required"
        self.recovered_at_ms: int | None = None
        self.retries_used = 0
        self.report: dict[str, Any] | None = None
        # v0.8 timed events
        self.session_ticks = 0
        self._fired_events: set[int] = set()
        self._comm_lost: set[str] = set()
        self._abort_requested = False
        self._resourced: set[str] = set()   # components currently holding resources
        self.observing: tuple[str, ...] = tuple(c for c in self.active_leaves
                                                if config.observing_subsystems is None
                                                or c in config.observing_subsystems)
        self.tmc_commands: list[dict[str, Any]] = []   # TMC-level LRCs (what BADGER watches)
        self._scan_auto_ended = False

    # ------------------------------------------------------------------ helpers
    def _drive(self, steps: Steps) -> Any:
        """Run a step generator to completion on this session's own executor."""
        while True:
            try:
                next(steps)
            except StopIteration as stop:
                return stop.value
            self.executor.tick()

    def _tick(self) -> Steps:
        """Request one clock tick, then fire any timed events that have become due."""
        yield
        self.session_ticks += 1
        self._apply_due_events()

    def _apply_due_events(self) -> None:
        for idx, ev in enumerate(self.config.events):
            if idx in self._fired_events or ev.at_poll > self.session_ticks:
                continue
            self._fired_events.add(idx)
            label = f"{ev.action}" + (f" {ev.target}" if ev.target else "") + (f"={ev.value}" if ev.value else "")
            self._event("EVENT", ev.target or "TMC", f"Timed event at poll {ev.at_poll}: {label}",
                        action=ev.action, at_poll=ev.at_poll)
            if ev.action == "abort":
                self._abort_requested = True
            elif ev.action == "comm_loss":
                self._comm_lost.add(ev.target)
            elif ev.action == "comm_restore":
                self._comm_lost.discard(ev.target)
            elif ev.action == "admin_mode":
                self.admin_modes[ev.target] = AdminMode(ev.value)
                if ev.target == "MCCS":
                    self.mccs_subarray.admin_mode = self.admin_modes["MCCS"]
            elif ev.action == "dev_state":
                self.dev_states[ev.target] = DevState(ev.value)
                if ev.target == "MCCS":
                    self.mccs_subarray.dev_state = self.dev_states["MCCS"]
            elif ev.action == "leaf_fault":
                self._leaf_fault(ev.target)

    def _leaf_fault(self, target: str) -> None:
        """Spontaneous device fault: in-flight LRCs on it fail and it goes to obsState FAULT."""
        names = {target, LEAF_NODE_MAP.get(target, target), PARENT_OF.get(target, target)}
        names = {n for n in names if n in self.states}
        owned = set(self._issued_command_ids)
        for name in names:
            for record in self.executor.in_progress(name):
                if record.command_id in owned:
                    self.executor.fail(record.command_id, f"{name} faulted while executing {record.command} (timed event)")
        for name in sorted(names, key=lambda n: n in PARENT_OF):   # parents first, then leaf nodes
            self._transition(name, "FAULT", "Spontaneous device fault (timed event)")
        # TMC aggregates leaf obsStates continuously, so it notices the fault immediately.
        self._failure_detected("leaf_fault", [_base(target)], f"{target} reported obsState FAULT")
        if self.config.tmc_failure_policy == "FAULT":
            self._transition("TMC", "FAULT", f"Aggregated obsState: {target} is FAULT")
        else:
            self.findings.append(f"{target} went FAULT spontaneously but TMC stayed {self.states['TMC']} (policy STUCK).")

    def _tmc_start(self, command: str) -> dict[str, Any]:
        """Open a TMC-level LRC record (longRunningCommandResult on the TMC subarray node)."""
        cid = self.executor.new_id("TMC", command)
        rec = {"command_id": cid, "command": command, "issued_at_ms": self.clock.now_ms,
               "immediate_return": ["QUEUED", cid], "status": "IN_PROGRESS", "result": None, "finished_at_ms": None}
        self.tmc_commands.append(rec)
        return rec

    def _tmc_finish(self, rec: dict[str, Any], status: str, code: str, message: str) -> None:
        from ..release.profiles import RESULT_CODE
        rec.update(status=status, result=[RESULT_CODE[code], message], finished_at_ms=self.clock.now_ms)
        self._event("LRC_RESULT", "TMC", f"{rec['command']} → {status} [{RESULT_CODE[code]}, \"{message}\"]",
                    command_id=rec["command_id"])

    def _tmc_reject(self, command: str, message: str) -> None:
        rec = self._tmc_start(command)
        rec["immediate_return"] = ["REJECTED", message]
        rec.update(status="REJECTED", result=[5, message], finished_at_ms=self.clock.now_ms)

    def _event(self, kind: str, component: str, message: str, **details: Any) -> None:
        event = {
            "seq": len(self.timeline) + 1,
            "global_tick": self.clock.ticks,
            "sim_time_ms": self.clock.now_ms,
            "subarray_id": self.config.subarray_id,
            "kind": kind,
            "component": component,
            "message": message,
            "details": details,
        }
        self.timeline.append(event)
        if self.event_sink is not None:
            self.event_sink.append(event)

    def _transition(self, component: str, state: str, reason: str) -> None:
        old = self.states[component]
        if old == state:
            return
        self.states[component] = state
        if component in self.dev_states:
            if state == "FAULT":
                self.dev_states[component] = DevState.FAULT
            elif state in {"EMPTY", "IDLE"} and self.dev_states[component] == DevState.FAULT:
                # Restart (EMPTY) or ObsReset (IDLE) clears the simulated device fault.
                self.dev_states[component] = DevState.ON
            if component == "MCCS":
                self.mccs_subarray.dev_state = self.dev_states["MCCS"]
        row = {
            "sim_time_ms": self.clock.now_ms,
            "subarray_id": self.config.subarray_id,
            "component": component,
            "from": old,
            "to": state,
            "reason": reason,
        }
        self.transitions.append(row)
        self._event("TRANSITION", component, f"{old} → {state}", reason=reason)

    def _failure_detected(self, command: str, components: list[str], message: str) -> None:
        if self.first_failure_ms is None:
            self.first_failure_ms = self.clock.now_ms
        self.last_failure = {"command": command, "components": components}
        self._event("FAULT", "TMC", message, command=command, components=components)

    def _check_operational_gate(self, component: str, command: str) -> tuple[bool, str]:
        base_comp = _base(component)
        admin = self.admin_modes.get(base_comp, AdminMode.ONLINE)
        dev = self.dev_states.get(base_comp, DevState.ON)
        if admin not in {AdminMode.ONLINE, AdminMode.ENGINEERING}:
            return False, f"{component} {command} rejected: adminMode is {admin.value}"
        if dev.value not in self.profile.devstate_accepting and command not in DEVSTATE_EXEMPT:
            return False, f"{component} {command} rejected: devState is {dev.value}"
        return True, "OK"

    def _behaviour(self, component: str, command: str) -> Behaviour:
        """Resolve the injected behaviour for this attempt of (component, command)."""
        key = (component, command)
        self._attempts[key] = self._attempts.get(key, 0) + 1
        attempt = self._attempts[key]
        for fault in self.config.faults:
            if fault.target == component and fault.command == command and (
                    fault.clears_after_attempts == 0 or attempt <= fault.clears_after_attempts):
                return Behaviour(fault.outcome, fault.delay_polls)
        return Behaviour("success", 1)

    def _apply_leaf_result(self, record: LRCCommand, late: bool = False) -> None:
        suffix = " (late, after TMC timeout)" if late else ""
        comp = record.component
        if record.state == COMPLETED and self.states[comp] == "FAULT" and record.command not in {"Restart", "ObsReset"}:
            # The device faulted (e.g. timed leaf_fault) after finishing: it stays FAULT.
            self._event("INFO", comp, f"{record.command} completed{suffix} but {comp} is FAULT; result ignored",
                        command_id=record.command_id)
        elif record.state == COMPLETED:
            target = self.target[record.command]
            if record.command == "ObsReset" and self.profile.obsreset_unresourced_to_empty \
                    and comp not in self._resourced:
                target = "EMPTY"   # RESETTING_EMPTY → EMPTY (CM/obs_state.py:432-456)
            if record.command == "AssignResources":
                self._resourced.add(comp)
            elif record.command in {"ReleaseAllResources", "Restart"}:
                self._resourced.discard(comp)
            self._transition(comp, target, f"{record.command} completed{suffix}")
            if _base(comp) == "MCCS" and record.command in {"Restart", "ReleaseAllResources"}:
                self.mccs_subarray.release_resources()
        elif record.state == FAILED:
            self._transition(comp, "FAULT", f"{record.command} failed{suffix}")

    def _expand_targets(self, components: tuple[str, ...] | list[str]) -> list[str]:
        if not self.config.leaf_node_fanout:
            return list(components)
        return [LEAF_NODE_MAP.get(comp, comp) for comp in components]

    def _sync_parent_from_leaf_nodes(self, command: str, parents: tuple[str, ...] | list[str]) -> None:
        if not self.config.leaf_node_fanout:
            return
        for parent in parents:
            if parent not in LEAF_NODE_MAP:
                continue
            leaf_node = LEAF_NODE_MAP[parent]
            leaf_state = self.states[leaf_node]
            if leaf_state != self.states[parent]:
                self._transition(parent, leaf_state, f"Synced from {leaf_node} ({command})")

    def _abort_in_flight(self) -> None:
        """Request executor abort using the semantics of the selected profile."""
        owned_ids = set(self._issued_command_ids)
        active = [r for r in self.executor.in_progress()
                  if r.command_id in owned_ids and r.command != "Abort"]
        if self.profile.key == "ska-low-32.5.0":
            # ska-tango-base 1.7.0 aborts queued tasks, signals running tasks,
            # and waits for running work to drain before the Abort LRC completes.
            for component in dict.fromkeys(r.component for r in active):
                queue_key = f"{self.config.subarray_id}:{component}"
                outcome = self.executor.begin_abort(queue_key)
                self._event("COMMAND", component,
                            "Executor abort requested: "
                            f"{outcome['aborted_queued']} queued task(s) aborted; "
                            f"{outcome['abort_requested_running']} running task(s) signalled")
        else:
            # Preserve the legacy simplified-profile behaviour exactly.
            for record in active:
                self.executor.abort(record.command_id, self.profile.abort_messages["in_flight"])
                self._event("COMMAND", record.component, f"In-flight {record.command} ABORTED",
                            command_id=record.command_id)

    # ------------------------------------------------------------------ fan-out
    def _fan_out(self, command: str, components: tuple[str, ...] | list[str],
                 abort_after_polls: int | None = None, interruptible: bool = False) -> Steps:
        """Submit ``command`` to each component, then poll until done, timeout or Abort trigger."""
        targets = self._expand_targets(components)
        branches: dict[str, dict[str, Any]] = {}
        pending: dict[str, LRCCommand] = {}

        for target in targets:
            branch = {
                "subarray_id": self.config.subarray_id,
                "command": command,
                "component": target,
                "command_id": None,
                "status": None,
                "issued_at_ms": self.clock.now_ms,
            }
            branches[target] = branch
            self.branches.append(branch)
            state = self.states[target]
            behaviour = self._behaviour(target, command)

            # Payload rules apply only when no explicit fault was injected for this attempt.
            if self.config.payload_validation and behaviour.outcome == "success":
                rule = first_violation(command, _base(target), self.payloads, self.profile.key)
                if rule is not None:
                    behaviour = Behaviour(rule.outcome, 1, rule.message)
                    self._event("PAYLOAD", target, rule.message, command=command, rule=rule.description)

            if _base(target) in self._comm_lost:
                behaviour = Behaviour("unavailable")

            gate_ok, gate_reason = self._check_operational_gate(target, command)
            # simplified: refused at submission; pinned release: queued, then NOT_ALLOWED at execution
            refuse = "reject" if self.profile.state_gate == "submit" else "not_allowed"
            if not gate_ok and behaviour.outcome != "unavailable":
                behaviour = Behaviour(refuse, reason=gate_reason)
            elif state not in self.allowed_from[command] and behaviour.outcome != "unavailable":
                behaviour = Behaviour(refuse, reason=f"{command} not allowed from obsState {state}")
            elif _base(target) == "MCCS" and command == "AssignResources" and behaviour.outcome not in {"unavailable", "reject"}:
                try:
                    self.mccs_subarray.allocate_resources(exclusive=self.profile.mccs_exclusive_stations)
                except MCCSResourceConflictError as exc:
                    behaviour = Behaviour("reject", reason=str(exc))

            try:
                queue_key = (f"{self.config.subarray_id}:{target}"
                             if self.profile.key == "ska-low-32.5.0" else None)
                record = self.executor.submit(target, command, behaviour, queue_key=queue_key)
            except CommunicationError as exc:
                branch["status"] = "COMMUNICATION_FAILED"
                self._event("FAULT", target, str(exc), command=command)
                continue

            branch["command_id"] = record.command_id
            self._issued_command_ids.append(record.command_id)
            self._event("COMMAND", target, f"{command} submitted", command_id=record.command_id,
                        lrc_state=record.state)
            if record.state == REJECTED:
                branch["status"] = "REJECTED"
                self._event("FAULT", target, record.message, command_id=record.command_id)
                continue
            if self.transitional[command] and behaviour.outcome != "not_allowed":
                self._transition(target, self.transitional[command], f"{command} accepted")
                if self.config.leaf_node_fanout and target in PARENT_OF:
                    self._transition(PARENT_OF[target], self.transitional[command], f"{target} {command} accepted")
            pending[target] = record

        polls = 0
        interrupted = False
        while pending:
            # one simulated tick: every in-flight LRC (any subarray) may progress
            yield from self._tick()
            polls += 1
            for target, record in list(pending.items()):
                if _base(target) in self._comm_lost:
                    # TMC cannot reach the leaf; the LRC keeps running on the device.
                    self._event("POLL", target, f"{command} status unknown: ConnectionFailed (communication lost)",
                                command_id=record.command_id, poll=polls, lrc_state="UNREACHABLE")
                    continue
                status = self.executor.check_status(record.command_id)
                self._event("POLL", target, f"{command} status: {status['status']}",
                            command_id=record.command_id, poll=polls, lrc_state=status["status"])
                if status["status"] != IN_PROGRESS:
                    branches[target]["status"] = status["status"]
                    self._apply_leaf_result(record)
                    if status["status"] == COMPLETED and self.states[target] == "FAULT" \
                            and command not in {"Restart", "ObsReset"}:
                        branches[target]["status"] = "FAILED"  # TMC sees the leaf obsState, not just the LRC
                    del pending[target]
            if pending and ((abort_after_polls is not None and polls >= abort_after_polls)
                            or (interruptible and self._abort_requested)):
                interrupted = True
                for target in pending:
                    branches[target]["status"] = "INTERRUPTED"
                break
            budget = (self.config.abort_timeout_polls
                      if command == "Abort" and self.config.abort_timeout_polls else self.config.timeout_polls)
            if pending and polls >= budget:
                for target, record in pending.items():
                    branches[target]["status"] = "TIMED_OUT"
                    self._event("TIMEOUT", target,
                                f"TMC gave up on {command} after {polls} polls; LRC still IN_PROGRESS",
                                command_id=record.command_id)
                    self.findings.append(f"{target} {command} timed out after {polls} polls (TMC budget).")
                break

        self._sync_parent_from_leaf_nodes(command, components)
        return {"command": command, "branches": branches, "interrupted": interrupted, "polls": polls}

    def _observe_late(self, fan_out: dict[str, Any]) -> Steps:
        """After TMC times out, keep the clock running to catch late leaf results."""
        watching = {b["component"]: self.executor.commands[b["command_id"]]
                    for b in fan_out["branches"].values()
                    if b["status"] == "TIMED_OUT" and b["command_id"]}
        reported: set[str] = set()
        for _ in range(self.config.late_window_polls):
            if not any(r.state == IN_PROGRESS for r in watching.values()):
                break
            yield from self._tick()
            for record in watching.values():
                if record.command_id in reported or record.state not in {COMPLETED, FAILED}:
                    continue
                reported.add(record.command_id)
                self._event("LATE_COMPLETION", record.component,
                            f"{record.command} reached {record.state} after TMC timeout",
                            command_id=record.command_id)
                self._apply_leaf_result(record, late=True)
                self._sync_parent_from_leaf_nodes(record.command, self.active_leaves)
                self.findings.append(
                    f"Late completion: {record.component} {record.command} reached {record.state} "
                    f"after TMC timed out; {record.component} is {self.states[record.component]} "
                    f"while TMC is {self.states['TMC']}.")
        for component, record in watching.items():
            if record.state == IN_PROGRESS:
                self.findings.append(f"{component} {record.command} ({record.command_id}) is still "
                                     f"IN_PROGRESS after the late-observation window (hung).")

    def _aggregate(self, command: str, fan_out: dict[str, Any], tmc_target: str) -> Steps:
        """Derive the TMC state from downstream branch outcomes and the failure policy."""
        failed = [c for c, b in fan_out["branches"].items() if b["status"] != BRANCH_OK]
        if not failed:
            self._transition("TMC", tmc_target, f"All downstream {command} branches completed")
            return True
        detail = ", ".join(f"{c}={fan_out['branches'][c]['status']}" for c in failed)
        self._failure_detected(command, failed, f"{command} failed downstream: {detail}")
        if len(failed) < len(fan_out["branches"]):
            self.findings.append(f"Partial {command}: succeeded on "
                                 f"{', '.join(c for c in fan_out['branches'] if c not in failed)}; "
                                 f"failed on {detail}.")
        if self.config.tmc_failure_policy == "FAULT":
            self._transition("TMC", "FAULT", f"{command} aggregation failed ({detail})")
        else:
            self._event("INFO", "TMC", f"Policy STUCK: TMC remains {self.states['TMC']}", command=command)
        yield from self._observe_late(fan_out)
        return False

    def _finish_from_aggregate(self, rec: dict[str, Any], ok: bool, fan_out: dict[str, Any]) -> None:
        if ok:
            self._tmc_finish(rec, "COMPLETED", "OK", self.profile.tmc_ok_message)
        elif self.config.tmc_failure_policy == "FAULT" or self.states["TMC"] == "FAULT":
            detail = ", ".join(f"{c}={b['status']}" for c, b in fan_out["branches"].items() if b["status"] != BRANCH_OK)
            self._tmc_finish(rec, "FAILED", "FAILED", f"{rec['command']} failed downstream: {detail}")
        # policy STUCK: TMC never reports a result; the LRC stays IN_PROGRESS (as seen when TMC hangs)

    # ------------------------------------------------------------------ stages
    def _reject_at_tmc(self, command: str, reason: str | None = None) -> None:
        msg = reason or f"{command} rejected: not allowed from {self.states['TMC']}"
        self._tmc_reject(command, msg)
        self._event("COMMAND", "TMC", msg, command=command)
        self._failure_detected(command, ["TMC"], f"TMC rejected {command} ({msg})")

    def _run_stage(self, command: str, abort_after_polls: int | None) -> Steps:
        """Returns (succeeded, interrupted_by_abort)."""
        gate_ok, gate_reason = self._check_operational_gate("TMC", command)
        if not gate_ok:
            self._reject_at_tmc(command, gate_reason)
            return False, False
        if self.states["TMC"] not in self.allowed_from[command]:
            self._reject_at_tmc(command)
            return False, False
        if command == "Scan" and self.profile.key == "ska-low-32.5.0":
            if self.config.beam_locked_percent < self.config.ready_to_scan_threshold:
                self._reject_at_tmc(
                    command,
                    f"Scan rejected: readyToScan is false (beam_locked_percent="
                    f"{self.config.beam_locked_percent:g}, threshold={self.config.ready_to_scan_threshold:g})")
                return False, False
            self._event("QUALITY_GATE", "TMC", "readyToScan accepted",
                        beam_locked_percent=self.config.beam_locked_percent,
                        threshold=self.config.ready_to_scan_threshold)
        if self.config.payload_validation:
            rule = first_violation(command, "TMC", self.payloads, self.profile.key)
            if rule is not None:
                self._event("PAYLOAD", "TMC", rule.message, command=command, rule=rule.description)
                self._reject_at_tmc(command, rule.message)
                return False, False
        leaves = self.observing if command in {"Configure", "Scan", "EndScan", "End"} else self.active_leaves
        route = self.central_node.route(command, self.config.subarray_id)
        if route is not None:
            self._event("CENTRAL_NODE_ROUTE", route.endpoint,
                        f"{command} routed via simulated CentralNode for {route.subarray_id}",
                        command=command, subarray_id=route.subarray_id, accepted=route.accepted)
        tmc_rec = self._tmc_start(command)
        if self.transitional[command]:
            self._transition("TMC", self.transitional[command], f"TMC {command} accepted")
        self._event("COMMAND", "TMC", f"{command} accepted by TMC; fan-out to {', '.join(leaves)}",
                    command_id=tmc_rec["command_id"])

        if self.config.mccs_mode == "prerequisite" and command in {"AssignResources", "Configure"}:
            mccs = self._behaviour("MCCS", command)
            if "MCCS" in self._comm_lost:
                mccs = Behaviour("unavailable")
            if mccs.outcome in {"fail", "unavailable"}:
                new_state = "UNAVAILABLE" if mccs.outcome == "unavailable" else "FAULT"
                self._transition("MCCS", new_state, f"MCCS prerequisite check failed during {command}")
                self._failure_detected(command, ["MCCS"], f"MCCS prerequisite failed ({mccs.outcome})")
                if self.config.tmc_failure_policy == "FAULT":
                    self._transition("TMC", "FAULT", f"MCCS prerequisite failed during {command}")
                    self._tmc_finish(tmc_rec, "FAILED", "FAILED", f"MCCS prerequisite failed ({mccs.outcome})")
                return False, False

        fan_out = yield from self._fan_out(command, leaves, abort_after_polls, interruptible=True)
        if fan_out["interrupted"]:
            self._event("INFO", "TMC", f"Abort requested during {command}")
            self._tmc_finish(tmc_rec, "ABORTED", "ABORTED", "Command has been aborted")
            return False, True
        ok = yield from self._aggregate(command, fan_out, self.target[command])
        self._finish_from_aggregate(tmc_rec, ok, fan_out)
        if ok:
            self.completed_stages.append(command)
            if command == "ReleaseAllResources" and self.config.mccs_mode == "subarray":
                self.mccs_subarray.release_resources()
        return ok, False

    def _run_abort(self) -> Steps:
        if self.states["TMC"] not in self.allowed_from["Abort"]:
            self._reject_at_tmc("Abort")
            return False
        rec = self._tmc_start("Abort")
        rec["immediate_return"] = ["STARTED", rec["command_id"]]
        for open_rec in self.tmc_commands:
            if open_rec["status"] == "IN_PROGRESS" and open_rec is not rec:
                self._tmc_finish(open_rec, "ABORTED", "ABORTED", "Command has been aborted")
        self._transition("TMC", "ABORTING", f"TMC Abort accepted; fan-out to {', '.join(self.active_leaves)}")
        self._abort_in_flight()
        fan_out = yield from self._fan_out("Abort", self.active_leaves)
        ok = yield from self._aggregate("Abort", fan_out, "ABORTED")
        self._finish_from_aggregate(rec, ok, fan_out)
        return ok

    # ------------------------------------------------------------------ recovery
    def _retry(self) -> Steps:
        failure = self.last_failure
        if not failure or failure["components"] == ["TMC"] or (
                self.config.mccs_mode == "prerequisite" and failure["components"] == ["MCCS"]):
            self._event("RECOVERY", "TMC", "Retry not applicable to this failure")
            return False
        if self.states["TMC"] == "FAULT":
            self._event("RECOVERY", "TMC", "Retry not permitted: TMC is FAULT (model requires Restart)")
            return False
        command = failure["command"]
        remaining = list(failure["components"])
        for attempt in range(1, self.config.max_retries + 1):
            retryable = [c for c in remaining if self.states[c] in self.allowed_from[command]]
            for c in set(remaining) - set(retryable):
                self._event("RECOVERY", c, f"Retry of {command} not permitted from {self.states[c]}")
            if not retryable:
                break
            self.retries_used += 1
            self._event("RECOVERY", "TMC", f"Retry {attempt}: re-issuing {command} to {', '.join(retryable)}")
            fan_out = yield from self._fan_out(command, retryable)
            remaining = [c for c, b in fan_out["branches"].items() if b["status"] != BRANCH_OK]
            if not remaining:
                break
        if remaining:
            return False
        if all(self.states[c] == self.target[command] for c in self.active_leaves):
            self._transition("TMC", self.target[command], f"{command} completed on all branches after retry")
            return True
        return False

    def _restart(self) -> Steps:
        if self.states["TMC"] in self.allowed_from["Abort"]:
            self._event("RECOVERY", "TMC", "Restart recovery: Abort required first")
            yield from self._run_abort()
        if self.states["TMC"] not in self.allowed_from["Restart"]:
            self._event("RECOVERY", "TMC", f"Restart not permitted from TMC {self.states['TMC']}")
            return False
        rec = self._tmc_start("Restart")
        self._transition("TMC", "RESTARTING", "TMC Restart accepted")
        to_abort = [c for c in self.active_leaves if self.states[c] in self.allowed_from["Abort"]]
        if to_abort:
            yield from self._fan_out("Abort", to_abort)
        to_restart = [c for c in self.active_leaves if self.states[c] != "EMPTY"]
        fan_out = (yield from self._fan_out("Restart", to_restart)) if to_restart else {"branches": {}}
        if all(self.states[c] == "EMPTY" for c in self.active_leaves):
            if self.config.mccs_mode == "subarray":
                self.mccs_subarray.release_resources()
            self._transition("TMC", "EMPTY", "Restart completed; subarray released")
            self._tmc_finish(rec, "COMPLETED", "OK", self.profile.tmc_ok_message)
            return True
        failed = [c for c, b in fan_out["branches"].items() if b["status"] != BRANCH_OK]
        self._transition("TMC", "FAULT", f"Restart failed on {', '.join(failed) or 'leaf state'}")
        self._tmc_finish(rec, "FAILED", "FAILED", f"Restart failed on {', '.join(failed) or 'leaf state'}")
        return False

    def _obsreset(self) -> Steps:
        """Abort if needed, then ObsReset every leaf back to IDLE, keeping resources.

        Simplified model: succeeds only if every active leaf reaches IDLE. A leaf that
        never got resources (still EMPTY) cannot be reset to IDLE, so failures during
        AssignResources need the ``restart`` strategy instead.
        """
        if self.states["TMC"] in self.allowed_from["Abort"]:
            self._event("RECOVERY", "TMC", "ObsReset recovery: Abort required first")
            yield from self._run_abort()
        if self.states["TMC"] not in self.allowed_from["ObsReset"]:
            self._event("RECOVERY", "TMC", f"ObsReset not permitted from TMC {self.states['TMC']}")
            return False
        gate_ok, gate_reason = self._check_operational_gate("TMC", "ObsReset")
        if not gate_ok:
            self._reject_at_tmc("ObsReset", gate_reason)
            return False
        rec = self._tmc_start("ObsReset")
        self._transition("TMC", "RESETTING", "TMC ObsReset accepted")
        to_abort = [c for c in self.active_leaves if self.states[c] in self.allowed_from["Abort"]]
        if to_abort:
            self._abort_in_flight()
            yield from self._fan_out("Abort", to_abort)
        to_reset = [c for c in self.active_leaves if self.states[c] in self.allowed_from["ObsReset"]]
        fan_out = (yield from self._fan_out("ObsReset", to_reset)) if to_reset else {"branches": {}}
        leaf_states = {self.states[c] for c in self.active_leaves}
        ok_states = [{"IDLE"}, {"EMPTY"}] if self.profile.obsreset_unresourced_to_empty else [{"IDLE"}]
        if leaf_states in ok_states:
            tmc_target = leaf_states.pop()
            self._transition("TMC", tmc_target, "ObsReset completed" + ("; resources retained" if tmc_target == "IDLE" else ""))
            self._tmc_finish(rec, "COMPLETED", "OK", self.profile.tmc_ok_message)
            return True
        if leaf_states <= {"IDLE", "EMPTY"}:
            mixed = ", ".join(f"{c}={self.states[c]}" for c in self.active_leaves)
            self.findings.append(f"ObsReset left leaves inconsistent ({mixed}): leaves that never held "
                                 f"resources reset to EMPTY. Restart is needed to realign the subarray.")
        failed = [c for c, b in fan_out["branches"].items() if b["status"] != BRANCH_OK]
        not_idle = [f"{c}={self.states[c]}" for c in self.active_leaves if self.states[c] != "IDLE"]
        self._transition("TMC", "FAULT", f"ObsReset failed ({', '.join(failed or not_idle)})")
        self._tmc_finish(rec, "FAILED", "FAILED", f"ObsReset failed ({', '.join(failed or not_idle)})")
        return False

    def _recover(self) -> Steps:
        if self.config.recovery == "none":
            return
        if self.first_failure_ms is None:
            self._event("RECOVERY", "TMC", "No failure detected; recovery not required")
            return
        self._event("RECOVERY", "TMC", f"Recovery strategy '{self.config.recovery}' started")
        strategy = {"retry": self._retry, "restart": self._restart, "obsreset": self._obsreset}[self.config.recovery]
        ok = yield from strategy()
        self.recovery_status = "recovered" if ok else "failed"
        if ok:
            self.recovered_at_ms = self.clock.now_ms
        self._event("RECOVERY", "TMC", f"Recovery {self.recovery_status}; TMC is {self.states['TMC']}")

    # ------------------------------------------------------------------ run
    def steps(self) -> Steps:
        """Generator form of ``run()``: yields once per required clock tick."""
        cfg = self.config
        started = _utc_now()
        self._apply_due_events()  # events at poll 0
        if cfg.start_after_polls:
            self._event("INFO", "TMC", f"Session start delayed by {cfg.start_after_polls} polls")
            for _ in range(cfg.start_after_polls):
                yield from self._tick()
        last = STAGES.index(cfg.run_through)
        for stage in STAGES[:last + 1]:
            if self._abort_requested:
                break
            if stage == "EndScan" and self._scan_auto_ended:
                self._event("INFO", "TMC", "Scan already ended after its duration (ADR-132); EndScan not sent")
                continue
            trigger = cfg.abort_after_polls if (cfg.abort == "during" and stage == cfg.run_through) else None
            ok, interrupted = yield from self._run_stage(stage, trigger)
            if interrupted or not ok:
                break
            if stage == "Scan" and cfg.scan_duration_polls:
                self._event("INFO", "TMC", f"Scanning for {cfg.scan_duration_polls} polls")
                for _ in range(cfg.scan_duration_polls):
                    yield from self._tick()
                    if self._abort_requested:
                        self._event("INFO", "TMC", "Abort requested during scan")
                        break
                else:
                    if self.profile.scan_auto_end and self.states["TMC"] == "SCANNING":
                        self._auto_end_scan()
        if cfg.abort != "none" or self._abort_requested:
            yield from self._run_abort()
        yield from self._recover()
        self.report = self._report(started)
        return self.report

    def run(self) -> dict[str, Any]:
        return self._drive(self.steps())

    def _auto_end_scan(self) -> None:
        """Scan duration elapsed: scanning leaves and TMC return to READY by themselves (ADR-132)."""
        names = [n for c in self.observing for n in dict.fromkeys([LEAF_NODE_MAP[c], c]) if n in self.states]
        for name in names:
            if self.states[name] == "SCANNING":
                self._transition(name, "READY", "Scan duration elapsed (ADR-132)")
        if all(self.states[c] == "READY" for c in self.observing):
            self._transition("TMC", "READY", "Scan duration elapsed on all subsystems (ADR-132)")
            self._scan_auto_ended = True

    def execute_lifecycle(self, command: str) -> bool:
        """Execute one lifecycle command (EndScan, End, ReleaseAllResources, ObsReset)
        after ``run()``, as fanned-out LRCs on this session's executor.

        The simplified transition rules are simulation semantics, not a release-exact contract.
        """
        if command not in LIFECYCLE:
            raise ValueError(f"Unsupported lifecycle command: {command}")
        if command == "ObsReset":
            # As a direct command, ObsReset is only accepted from ABORTED/FAULT; the
            # Abort-first behaviour belongs to the 'obsreset' recovery strategy only.
            if self.states["TMC"] not in self.allowed_from["ObsReset"]:
                self._reject_at_tmc("ObsReset")
                return False
            return self._drive(self._obsreset())
        ok, _ = self._drive(self._run_stage(command, None))
        return ok

    def _report(self, started: str) -> dict[str, Any]:
        cfg = self.config
        tmc = self.states["TMC"]
        recovered = self.recovery_status == "recovered"
        def expected(c: str) -> str:
            return "IDLE" if c not in self.observing and tmc in {"READY", "SCANNING"} else tmc
        mismatches = [c for c in self.active_leaves if tmc in SETTLED_STATES and self.states[c] != expected(c)]
        if tmc not in SETTLED_STATES and tmc != "FAULT":
            self.findings.append(f"TMC ended in transitional state {tmc} (policy {cfg.tmc_failure_policy}).")
        for c in self.active_leaves:
            if tmc == "FAULT" and self.states[c] in SETTLED_STATES - {"EMPTY"}:
                self.findings.append(f"State mismatch: TMC is FAULT while {c} is {self.states[c]}.")

        owned_set = set(self._issued_command_ids)
        commands = [r.to_dict() for r in self.executor.commands.values() if r.command_id in owned_set]
        logged_ids = {e["details"].get("command_id") for e in self.timeline}
        checks = [
            {"name": "TMC aggregate consistent with downstream states", "passed": not mismatches,
             "expected": "Leaves match settled TMC state", "observed": ", ".join(
                 f"{c}={self.states[c]}" for c in self.active_leaves) + f", TMC={tmc}"},
            {"name": "Every LRC appears in the experiment timeline",
             "passed": all(c["command_id"] in logged_ids for c in commands),
             "expected": f"{len(commands)} command IDs", "observed": f"{len(logged_ids & {c['command_id'] for c in commands})} logged"},
        ]
        if cfg.expected_tmc_final is not None:
            checks.insert(0, {"name": "TMC final state matches expectation",
                              "passed": tmc == cfg.expected_tmc_final,
                              "expected": cfg.expected_tmc_final, "observed": tmc})
        if cfg.expected_recovered is not None:
            checks.insert(1, {"name": "Recovery outcome matches expectation",
                              "passed": recovered == cfg.expected_recovered,
                              "expected": "recovered" if cfg.expected_recovered else "not recovered",
                              "observed": self.recovery_status})
        passed = all(c["passed"] for c in checks)
        failed_branches = sorted({f"{b['component']}:{b['command']}" for b in self.branches
                                  if b["status"] in BRANCH_FAILURES})
        summary = (f"TMC ended {tmc}"
                   + (f" (expected {cfg.expected_tmc_final})" if cfg.expected_tmc_final else "")
                   + f"; recovery {self.recovery_status.replace('_', ' ')}; "
                   + (f"failed branches: {', '.join(failed_branches)}." if failed_branches
                      else "no downstream failures."))
        report = {
            "experiment_id": str(uuid.uuid4()),
            "subarray_id": cfg.subarray_id,
            "scenario_name": f"Session: {cfg.name}",
            "kind": "observation_session",
            "release_profile": {"key": self.profile.key, "title": self.profile.title},
            "started_at": started, "completed_at": _utc_now(),
            "passed": passed, "summary": summary,
            "config": asdict(cfg),
            "initial_states": self.initial_states, "final_states": dict(self.states),
            "completed_stages": list(self.completed_stages),
            "mccs_details": self.mccs_subarray.to_dict(),
            "payloads": ({"validation": True, "schema": schema_id(self.profile.key), "effective": self.payloads,
                          "violations": validate_all(self.payloads, self.profile.key)}
                         if cfg.payload_validation else {"validation": False}),
            "tmc_commands": self.tmc_commands,
            "branches": self.branches, "commands": commands,
            "lrc_diagnostics": {
                "simulator_only": True,
                "protocol_snapshot": self.executor.protocol_snapshot(),
                "lifecycle": self.executor.lifecycle_snapshot(),
                "command_timelines": {c["command_id"]: self.executor.command_timeline(c["command_id"])
                                      for c in commands},
            },
            "timeline": self.timeline, "transitions": self.transitions,
            "checks": checks, "findings": self.findings,
            "metrics": {
                "simulated_duration_ms": self.clock.now_ms,
                "poll_interval_ms": cfg.poll_interval_ms,
                "total_status_polls": sum(c["poll_count"] for c in commands),
                "lrc_commands": len(commands),
                "failed_branches": failed_branches,
                "first_failure_ms": self.first_failure_ms,
                "recovery_status": self.recovery_status,
                "recovery_time_ms": (self.recovered_at_ms - self.first_failure_ms
                                     if recovered and self.first_failure_ms is not None else None),
                "retries_used": self.retries_used,
                "timed_events_fired": len(self._fired_events),
                "timed_events_pending": len(cfg.events) - len(self._fired_events),
                "lrc_queue": self.executor.queue_snapshot(),
                "lrc_lifecycle_events": len(self.executor.lifecycle_events),
            },
        }
        from ..scenarios.scoring import resilience_score  # local import avoids a cycle
        report["resilience"] = resilience_score(report)
        return report
