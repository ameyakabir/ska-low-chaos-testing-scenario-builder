"""Multi-subarray simulation coordinator (v0.6).

Runs two or more SKA-Low subarrays (e.g. ``subarray-01`` and ``subarray-02``)
against a shared ``SimClock``, shared ``SimulatedLRCExecutor``, and shared
``MCCSResourcePool`` so experiments can verify:
1. Fault isolation: a fault or Abort hang in Subarray 01 does not corrupt Subarray 02.
2. Shared resource contention: overlapping MCCS station/beam allocations cause a
   deterministic conflict rejection on the contending subarray without crashing the
   already-allocated subarray.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from ..lrc.executor import SimClock, SimulatedLRCExecutor
from ..session.observation import ObservationSession, SessionConfig, _utc_now
from ..subsystems.mccs import MCCSResourcePool


@dataclass
class MultiSubarrayConfig:
    name: str = "Parallel subarrays experiment"
    description: str = ""
    poll_interval_ms: int = 100
    total_mccs_stations: int = 8
    total_mccs_beams: int = 8
    subarrays: list[SessionConfig] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MultiSubarrayConfig":
        data = dict(data)
        subarrays = [
            s if isinstance(s, SessionConfig) else SessionConfig.from_dict(s)
            for s in data.get("subarrays", [])
        ]
        data["subarrays"] = subarrays
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in known})

    def validate(self) -> None:
        if len(self.subarrays) < 2:
            raise ValueError("MultiSubarrayConfig requires at least 2 subarrays")
        if self.poll_interval_ms < 1 or self.total_mccs_stations < 1 or self.total_mccs_beams < 1:
            raise ValueError("poll_interval_ms, total_mccs_stations and total_mccs_beams must be >= 1")
        seen_ids: set[str] = set()
        for sub in self.subarrays:
            sub.validate()
            if sub.subarray_id in seen_ids:
                raise ValueError(f"Duplicate subarray_id: {sub.subarray_id}")
            seen_ids.add(sub.subarray_id)


class MultiSubarrayCoordinator:
    """Executes multiple subarray sessions on a shared clock and MCCS resource pool."""

    def __init__(self, config: MultiSubarrayConfig) -> None:
        config.validate()
        self.config = config
        self.clock = SimClock(config.poll_interval_ms)
        self.executor = SimulatedLRCExecutor(self.clock)
        self.mccs_pool = MCCSResourcePool(
            total_stations=config.total_mccs_stations,
            total_beams=config.total_mccs_beams,
        )

    def run(self) -> dict[str, Any]:
        started = _utc_now()
        subarray_reports: dict[str, dict[str, Any]] = {}
        combined_timeline: list[dict[str, Any]] = []
        combined_checks: list[dict[str, Any]] = []
        combined_findings: list[str] = []

        for sub_cfg in self.config.subarrays:
            # Align poll interval to shared clock
            sub_cfg_copy = SessionConfig.from_dict(asdict(sub_cfg))
            sub_cfg_copy.poll_interval_ms = self.config.poll_interval_ms
            session = ObservationSession(
                sub_cfg_copy,
                clock=self.clock,
                executor=self.executor,
                mccs_pool=self.mccs_pool,
            )
            rep = session.run()
            subarray_reports[sub_cfg_copy.subarray_id] = rep
            combined_timeline.extend(rep["timeline"])
            for chk in rep["checks"]:
                combined_checks.append({
                    "subarray_id": sub_cfg_copy.subarray_id,
                    "name": f"[{sub_cfg_copy.subarray_id}] {chk['name']}",
                    "passed": chk["passed"],
                    "expected": chk["expected"],
                    "observed": chk["observed"],
                })
            for finding in rep["findings"]:
                combined_findings.append(f"[{sub_cfg_copy.subarray_id}] {finding}")

        combined_timeline.sort(key=lambda e: (e["sim_time_ms"], e["seq"]))
        for idx, item in enumerate(combined_timeline, start=1):
            item["global_seq"] = idx

        passed = all(c["passed"] for c in combined_checks)
        summary_parts = [
            f"{sid}: TMC={rep['final_states']['TMC']}"
            for sid, rep in subarray_reports.items()
        ]
        summary = "Parallel subarrays completed — " + ", ".join(summary_parts) + "."

        report = {
            "experiment_id": str(uuid.uuid4()),
            "scenario_name": f"Multi-Subarray: {self.config.name}",
            "kind": "multi_subarray_session",
            "started_at": started,
            "completed_at": _utc_now(),
            "passed": passed,
            "summary": summary,
            "config": asdict(self.config),
            "subarrays": subarray_reports,
            "mccs_pool": self.mccs_pool.snapshot(),
            "timeline": combined_timeline,
            "checks": combined_checks,
            "findings": combined_findings,
            "metrics": {
                "subarray_count": len(subarray_reports),
                "simulated_duration_ms": self.clock.now_ms,
                "total_lrc_commands": sum(r["metrics"]["lrc_commands"] for r in subarray_reports.values()),
                "total_status_polls": sum(r["metrics"]["total_status_polls"] for r in subarray_reports.values()),
            },
        }
        from ..scenarios.scoring import resilience_score
        report["resilience"] = resilience_score(report)
        return report
