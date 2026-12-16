"""Cooperative tick-by-tick multi-subarray simulator (v0.7).

Every subarray is a full ``ObservationSession`` (gates, fan-out, payloads, Abort,
recovery, lifecycle commands, late-completion tracking) driven through its
``steps()`` generator. All sessions share one ``SimClock``, one
``SimulatedLRCExecutor`` and one ``MCCSResourcePool``.

Scheduling rule (deterministic): in each round, every still-running session is
resumed once, in configuration order, and runs until it next needs the clock to
advance. Only then does the shared clock tick once. So two subarrays that both
submit at tick N do so in configuration order, and a command in one subarray can
complete, time out or be aborted while a peer's command is still in flight.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from typing import Any

from ..lrc.executor import SimClock, SimulatedLRCExecutor
from ..release import get_profile
from ..session.observation import ObservationSession, SessionConfig, _utc_now
from ..subsystems.mccs import MCCSResourcePool

# Safety valve: a hung session is bounded by its own timeouts, so this should never
# trigger; it protects the UI from a configuration that would loop for ever.
MAX_TICKS = 10_000


@dataclass
class ParallelRunConfig:
    subarrays: list[SessionConfig]
    total_mccs_stations: int = 8
    total_mccs_beams: int = 8
    # When set, overrides every subarray's TMC per-branch timeout budget.
    timeout_polls: int | None = None
    poll_interval_ms: int = 100
    name: str = "v0.7 Interleaved Parallel Subarrays"
    description: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParallelRunConfig":
        data = dict(data)
        data["subarrays"] = [s if isinstance(s, SessionConfig) else SessionConfig.from_dict(s)
                             for s in data.get("subarrays", [])]
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in known})

    def validate(self) -> None:
        if len(self.subarrays) < 2:
            raise ValueError("At least two subarrays are required")
        ids = [s.subarray_id for s in self.subarrays]
        if len(ids) != len(set(ids)):
            raise ValueError("subarray_id values must be unique")
        if min(self.poll_interval_ms, self.total_mccs_stations, self.total_mccs_beams) < 1:
            raise ValueError("poll interval and resource capacities must be >= 1")
        if self.timeout_polls is not None and self.timeout_polls < 1:
            raise ValueError("timeout_polls must be >= 1 when set")
        for s in self.subarrays:
            s.validate()
        if len({s.release_profile for s in self.subarrays}) > 1:
            raise ValueError("All subarrays in one interleaved run must use the same release_profile")


class InterleavedCoordinator:
    def __init__(self, config: ParallelRunConfig):
        config.validate()
        self.config = config
        self.clock = SimClock(config.poll_interval_ms)
        profile = get_profile(config.subarrays[0].release_profile)
        self.executor = SimulatedLRCExecutor(
            self.clock, id_style=profile.command_id_style,
            queue_enabled=profile.key == "ska-low-32.5.0", max_queued=32, max_executing=1)
        self.pool = MCCSResourcePool(config.total_mccs_stations, config.total_mccs_beams)
        self.timeline: list[dict[str, Any]] = []  # shared, causal order across subarrays

    def _session_config(self, cfg: SessionConfig) -> SessionConfig:
        copy = SessionConfig.from_dict(asdict(cfg))
        copy.poll_interval_ms = self.config.poll_interval_ms
        if self.config.timeout_polls is not None:
            copy.timeout_polls = self.config.timeout_polls
        return copy

    def run(self) -> dict[str, Any]:
        started = _utc_now()
        sessions = {
            cfg.subarray_id: ObservationSession(self._session_config(cfg), clock=self.clock,
                                                executor=self.executor, mccs_pool=self.pool,
                                                event_sink=self.timeline)
            for cfg in self.config.subarrays
        }
        running = {sid: s.steps() for sid, s in sessions.items()}

        while running:
            for sid in list(running):          # configuration order = deterministic tie-break
                try:
                    next(running[sid])         # run until this session needs a tick
                except StopIteration:
                    del running[sid]
            if running:
                if self.clock.ticks >= MAX_TICKS:
                    raise RuntimeError(f"Interleaved run exceeded {MAX_TICKS} ticks")
                self.executor.tick()

        for seq, event in enumerate(self.timeline, start=1):
            event["global_seq"] = seq
        return self._report(started, sessions)

    def _report(self, started: str, sessions: dict[str, ObservationSession]) -> dict[str, Any]:
        reports = {sid: s.report for sid, s in sessions.items()}

        # Cross-subarray checks: shared clock, causal ordering, and LRC ownership isolation.
        ids_by_sid = {sid: {c["command_id"] for c in rep["commands"]} for sid, rep in reports.items()}
        all_ids = [cid for ids in ids_by_sid.values() for cid in ids]
        ticks = [e["global_tick"] for e in self.timeline]
        cross_aborts = [
            e for e in self.timeline
            if e["message"].startswith("In-flight") and e["details"].get("command_id") not in ids_by_sid[e["subarray_id"]]
        ]
        checks: list[dict[str, Any]] = [
            {"subarray_id": None, "name": "Interleaved events share one global clock (non-decreasing ticks)",
             "passed": ticks == sorted(ticks), "expected": "Monotonic global_tick",
             "observed": f"{self.clock.ticks} ticks, {len(self.timeline)} events"},
            {"subarray_id": None, "name": "Every LRC is owned by exactly one subarray",
             "passed": len(all_ids) == len(set(all_ids)) == len(self.executor.commands),
             "expected": f"{len(self.executor.commands)} commands", "observed": f"{len(set(all_ids))} owned"},
            {"subarray_id": None, "name": "No subarray aborted a peer's in-flight LRC",
             "passed": not cross_aborts, "expected": "0", "observed": str(len(cross_aborts))},
        ]
        for sid, rep in reports.items():
            for chk in rep["checks"]:
                checks.append({"subarray_id": sid, "name": f"[{sid}] {chk['name']}", "passed": chk["passed"],
                               "expected": chk["expected"], "observed": chk["observed"]})
        findings = [f"[{sid}] {f}" for sid, rep in reports.items() for f in rep["findings"]]
        passed = all(c["passed"] for c in checks)
        summary = "Interleaved subarrays — " + ", ".join(
            f"{sid}: TMC={rep['final_states']['TMC']}" for sid, rep in reports.items()) + "."
        cfg = asdict(self.config)
        report = {
            "experiment_id": str(uuid.uuid4()),
            "kind": "interleaved_multi_subarray",
            "scenario_name": f"Interleaved: {self.config.name}",
            "started_at": started, "completed_at": _utc_now(),
            "passed": passed, "summary": summary, "config": cfg,
            "subarrays": reports, "timeline": self.timeline, "checks": checks, "findings": findings,
            "mccs_pool": self.pool.snapshot(),
            "lrc_diagnostics": {
                "simulator_only": True,
                "protocol_snapshot": self.executor.protocol_snapshot(),
                "lifecycle": self.executor.lifecycle_snapshot(),
                "command_timelines": {cid: self.executor.command_timeline(cid)
                                      for cid in self.executor.commands},
            },
            "metrics": {
                "subarray_count": len(reports),
                "simulated_duration_ms": self.clock.now_ms,
                "ticks": self.clock.ticks,
                "lrc_commands": len(self.executor.commands),
                "polls": sum(c.poll_count for c in self.executor.commands.values()),
                "lrc_lifecycle_events": len(self.executor.lifecycle_events),
                "lrc_queue": self.executor.queue_snapshot(),
            },
        }
        from ..scenarios.scoring import resilience_score
        report["resilience"] = resilience_score(report)
        return report
