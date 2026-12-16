"""Deterministic parameter sweeps over session and interleaved configurations.

A sweep takes a base configuration and a mapping of *parameter paths* to candidate
values, runs the Cartesian product, and tabulates the outcome of each run.

Session sweeps (``run_parameter_sweep``, v0.7) — dotted paths into ``SessionConfig``:

- a top-level field:          ``timeout_polls``, ``scan_duration_polls``, ``tmc_failure_policy``
- a field of a fault / event: ``faults.0.delay_polls``, ``events.0.at_poll``
- a free-form override value: ``payload_overrides.Configure.csp.receive_addresses``

Interleaved sweeps (``run_interleaved_sweep``, v0.8) — dotted paths into ``ParallelRunConfig``:

- ``timeout_polls``, ``poll_interval_ms``
- ``subarrays.<i>.<any session path>``, e.g. ``subarrays.1.start_after_polls`` or
  ``subarrays.0.faults.0.delay_polls``

For a single-parameter sweep, ``boundaries`` lists the adjacent values where the
outcome (TMC final state, or the tuple of per-subarray TMC final states) changes.
"""
from __future__ import annotations

import copy
import uuid
from dataclasses import asdict
from itertools import product
from typing import Any, Callable

from ..parallel.coordinator import InterleavedCoordinator, ParallelRunConfig
from ..session.observation import ObservationSession, SessionConfig, _utc_now
from .scoring import resilience_score

MAX_RUNS = 500
# Dict fields whose keys are free-form (sweeping may create new keys beneath them).
_FREEFORM = {"payload_overrides", "admin_modes", "dev_states"}
# Fields that may only be swept through one of their sub-fields.
_NOT_WHOLE = {"name", "description", "faults", "events", "subarrays"} | _FREEFORM


def _set_path(data: dict[str, Any], path: str, value: Any) -> None:
    """Assign ``value`` at dotted ``path`` inside ``data`` (a config dict), validating the path."""
    parts = path.split(".")
    node: Any = data
    freeform = False
    for i, key in enumerate(parts):
        last = i == len(parts) - 1
        if isinstance(node, list):
            if not key.isdigit() or int(key) >= len(node):
                raise ValueError(f"'{path}': index '{key}' is out of range (base has {len(node)} item(s))")
            if last:
                raise ValueError(f"'{path}': cannot replace a whole list item; sweep one of its fields")
            node = node[int(key)]
            continue
        if not isinstance(node, dict):
            raise ValueError(f"'{path}': '{parts[i - 1]}' has no sub-fields")
        if key not in node and not freeform:
            raise ValueError(f"Unknown sweep parameter '{path}'")
        if last:
            if key in _NOT_WHOLE and not freeform:
                raise ValueError(f"'{key}' cannot be swept as a whole; sweep one of its fields instead")
            node[key] = value
            return
        if key in _FREEFORM:
            freeform = True
        if freeform and not isinstance(node.get(key), dict):
            node[key] = {}
        node = node[key]


def _boundaries(key: str, rows: list[dict[str, Any]], outcome: Callable[[dict[str, Any]], Any],
                label: str) -> list[dict[str, Any]]:
    ok = [r for r in rows if not r.get("error")]
    return [{"parameter": key, "from_value": a[key], "to_value": b[key],
             f"{label}_from": outcome(a), f"{label}_to": outcome(b)}
            for a, b in zip(ok, ok[1:]) if outcome(a) != outcome(b)]


def _sweep(kind: str, name: str, base_dict: dict[str, Any], parameters: dict[str, list[Any]], max_runs: int,
           run_one: Callable[[dict[str, Any]], dict[str, Any]],
           to_row: Callable[[dict[str, Any]], dict[str, Any]],
           outcome: Callable[[dict[str, Any]], Any], label: str) -> dict[str, Any]:
    if not parameters:
        raise ValueError("Select at least one sweep parameter")
    if any(not isinstance(values, list) or not values for values in parameters.values()):
        raise ValueError("Every sweep parameter must have at least one candidate value")
    total = 1
    for values in parameters.values():
        total *= len(values)
    if total > max_runs:
        raise ValueError(f"Sweep would run {total} configurations; the limit is {max_runs}")
    keys = list(parameters)
    probe = copy.deepcopy(base_dict)  # fail fast on bad paths before running anything
    for key in keys:
        _set_path(probe, key, parameters[key][0])

    started = _utc_now()
    rows: list[dict[str, Any]] = []
    for values in product(*(parameters[k] for k in keys)):
        data = copy.deepcopy(base_dict)
        point = dict(zip(keys, values))
        for key, value in point.items():
            _set_path(data, key, value)
        try:
            report = run_one(data)
        except (ValueError, TypeError) as exc:
            rows.append({**point, "error": str(exc)})
            continue
        rows.append({**point, **to_row(report)})

    good = [r for r in rows if not r.get("error")]
    counts: dict[str, int] = {}
    for r in good:
        key_str = str(outcome(r))
        counts[key_str] = counts.get(key_str, 0) + 1
    scored = [r["resilience_score"] for r in good]
    errors = len(rows) - len(good)
    return {
        "experiment_id": str(uuid.uuid4()),
        "kind": kind,
        "scenario_name": f"Sweep: {name} over {', '.join(keys)}",
        "started_at": started, "completed_at": _utc_now(),
        "passed": errors == 0 and all(r["passed"] for r in good),
        "base_config": base_dict,
        "parameters": parameters, "count": len(rows), "results": rows,
        "summary": {"outcome_counts": counts, "tmc_final_counts": counts, "errors": errors,
                    "score_min": min(scored) if scored else None,
                    "score_max": max(scored) if scored else None},
        "boundaries": _boundaries(keys[0], rows, outcome, label) if len(keys) == 1 else [],
    }


def run_parameter_sweep(base: SessionConfig, parameters: dict[str, list[Any]],
                        max_runs: int = MAX_RUNS) -> dict[str, Any]:
    def row(report: dict[str, Any]) -> dict[str, Any]:
        score = resilience_score(report)
        return {"passed": report["passed"], "tmc_final": report["final_states"]["TMC"],
                "recovery_status": report["metrics"]["recovery_status"],
                "failed_branches": ", ".join(report["metrics"]["failed_branches"]),
                "findings": len(report["findings"]),
                "simulated_duration_ms": report["metrics"]["simulated_duration_ms"],
                "resilience_score": score["score"], "grade": score["grade"],
                "experiment_id": report["experiment_id"]}

    return _sweep("parameter_sweep", base.name, asdict(base), parameters, max_runs,
                  lambda d: ObservationSession(SessionConfig.from_dict(d)).run(), row,
                  lambda r: r["tmc_final"], "tmc_final")


def run_interleaved_sweep(base: ParallelRunConfig, parameters: dict[str, list[Any]],
                          max_runs: int = MAX_RUNS) -> dict[str, Any]:
    sids = [s.subarray_id for s in base.subarrays]

    def row(report: dict[str, Any]) -> dict[str, Any]:
        res = report["resilience"]
        return {"passed": report["passed"],
                **{f"TMC[{sid}]": report["subarrays"][sid]["final_states"]["TMC"] for sid in report["subarrays"]},
                "stations": ", ".join(f"{st}→{owner}" for st, owner in report["mccs_pool"]["allocated_stations"].items()),
                "ticks": report["metrics"]["ticks"],
                "resilience_score": res["score"], "min_subarray_score": res["min_score"], "grade": res["grade"],
                "experiment_id": report["experiment_id"]}

    def outcome(r: dict[str, Any]) -> str:
        return ", ".join(f"{sid}={r.get(f'TMC[{sid}]')}" for sid in sids)

    return _sweep("interleaved_sweep", base.name, asdict(base), parameters, max_runs,
                  lambda d: InterleavedCoordinator(ParallelRunConfig.from_dict(d)).run(), row, outcome,
                  "outcome")
