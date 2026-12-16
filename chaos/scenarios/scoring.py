"""Transparent resilience scoring for simulation reports (v0.7).

The score answers "how well did the *simulated system* tolerate the injected
faults?" It is deliberately separate from ``passed``, which answers "did the run
match the scenario's declared expectations?". A scenario that correctly predicts
TMC going FAULT passes, but still scores lower than one where the system recovers.

Session score (0-100) = outcome (30) + recovery (30) + consistency (20) + hygiene (20):

- outcome:     TMC ends in a settled non-FAULT state = 30; FAULT (fail-safe) = 12;
               stuck in a transitional state = 0.
- recovery:    no failure = 30; recovered = 15 + 15 / (1 + recovery_polls / 10);
               failure with no recovery configured = 5; recovery failed = 0.
- consistency: 20, minus 10 if the TMC/leaf consistency check failed, minus 5 per
               "State mismatch" finding (floor 0).
- hygiene:     20, minus 7 per hung LRC, 5 per late completion, 3 per partial
               command (floor 0).

Multi-subarray reports score each subarray and take the mean (the minimum is
reported too). Reports from the v0.2-v0.4 simulators, which lack these fields,
fall back to the check-pass-rate method.

This is a v0.7 heuristic for comparing simulated runs, not an SKA metric.
"""
from __future__ import annotations

from typing import Any

SETTLED = {"EMPTY", "IDLE", "READY", "SCANNING", "ABORTED"}
SESSION_METHOD = ("outcome (30) + recovery (30) + consistency (20) + hygiene (20); "
                  "see chaos/scenarios/scoring.py for the exact rules")
LEGACY_METHOD = ("100 × check pass rate, then deductions for an unsuccessful run (-20), failed recovery (-15), "
                 "failed branches (5 each, capped at -20), late completion (-5) and hung commands (-10); "
                 "clamped to 0–100.")


def _grade(score: float) -> str:
    return "Excellent" if score >= 90 else "Good" if score >= 75 else "Degraded" if score >= 50 else "Critical"


def _count(findings: list[str], needle: str) -> int:
    return sum(needle in str(f).lower() for f in findings)


def _check_totals(checks: list[dict[str, Any]]) -> tuple[int, int]:
    return sum(bool(c.get("passed")) for c in checks), len(checks)


def score_session(report: dict[str, Any]) -> dict[str, Any]:
    tmc = report["final_states"]["TMC"]
    metrics = report.get("metrics", {})
    findings = report.get("findings", [])
    checks = report.get("checks", [])
    deductions: list[str] = []

    if tmc in SETTLED:
        outcome = 30.0
    elif tmc == "FAULT":
        outcome = 12.0
        deductions.append("TMC ended FAULT (fail-safe): outcome 12/30")
    else:
        outcome = 0.0
        deductions.append(f"TMC stuck in transitional state {tmc}: outcome 0/30")

    status = metrics.get("recovery_status")
    failure_seen = metrics.get("first_failure_ms") is not None
    if not failure_seen:
        recovery = 30.0
    elif status == "recovered":
        interval = metrics.get("poll_interval_ms") or 1
        polls = (metrics.get("recovery_time_ms") or 0) / interval
        recovery = 15 + 15 / (1 + polls / 10)
        deductions.append(f"Recovered after {polls:g} polls: recovery {recovery:.1f}/30")
    elif status == "failed":
        recovery = 0.0
        deductions.append("Recovery attempted and failed: recovery 0/30")
    else:
        recovery = 5.0
        deductions.append("Failure with no recovery strategy: recovery 5/30")

    consistency = 20.0
    consistency_check = next((c for c in checks if c.get("name", "").startswith("TMC aggregate consistent")), None)
    if consistency_check and not consistency_check["passed"]:
        consistency -= 10
        deductions.append("TMC/leaf consistency check failed: -10")
    mismatches = _count(findings, "state mismatch")
    if mismatches:
        consistency -= 5 * mismatches
        deductions.append(f"{mismatches} state mismatch finding(s): -{5 * mismatches}")
    consistency = max(0.0, consistency)

    hung, late, partial = _count(findings, "(hung)"), _count(findings, "late completion"), _count(findings, "partial ")
    hygiene = max(0.0, 20.0 - 7 * hung - 5 * late - 3 * partial)
    for n, label, pts in ((hung, "hung LRC", 7), (late, "late completion", 5), (partial, "partial command", 3)):
        if n:
            deductions.append(f"{n} {label}(s): -{pts * n}")

    score = round(max(0.0, min(100.0, outcome + recovery + consistency + hygiene)), 1)
    passed, total = _check_totals(checks)
    return {
        "score": score, "grade": _grade(score),
        "components": {"outcome": round(outcome, 1), "recovery": round(recovery, 1),
                       "consistency": round(consistency, 1), "hygiene": round(hygiene, 1)},
        "expectation_met": bool(report.get("passed")),
        "checks_passed": passed, "checks_total": total,
        "deductions": deductions, "method": SESSION_METHOD,
    }


def _legacy_score(report: dict[str, Any]) -> dict[str, Any]:
    checks = report.get("checks", [])
    passed, total = _check_totals(checks)
    check_rate = (passed / total) if total else (1.0 if report.get("passed") else 0.0)
    metrics = report.get("metrics", {})
    findings = report.get("findings", [])
    score = 100.0 * check_rate
    deductions = []
    if report.get("passed") is False:
        score -= 20
        deductions.append("Overall run did not meet its declared checks: -20")
    if metrics.get("recovery_status") == "failed":
        score -= 15
        deductions.append("Recovery failed: -15")
    failed = metrics.get("failed_branches", [])
    if failed:
        score -= min(20, 5 * len(failed))
        deductions.append(f"Failed branches ({len(failed)}): up to -20")
    if _count(findings, "late completion"):
        score -= 5
        deductions.append("Late completion: -5")
    if _count(findings, "hung"):
        score -= 10
        deductions.append("Hung command: -10")
    score = max(0, min(100, round(score, 1)))
    return {"score": score, "grade": _grade(score), "checks_passed": passed, "checks_total": total,
            "deductions": deductions, "method": LEGACY_METHOD}


def resilience_score(report: dict[str, Any]) -> dict[str, Any]:
    kind = report.get("kind")
    if kind in {"multi_subarray_session", "interleaved_multi_subarray"} and report.get("subarrays"):
        per = {sid: score_session(rep) for sid, rep in report["subarrays"].items()}
        scores = [p["score"] for p in per.values()]
        mean = round(sum(scores) / len(scores), 1)
        passed, total = _check_totals(report.get("checks", []))
        return {"score": mean, "grade": _grade(mean), "min_score": min(scores),
                "per_subarray": {sid: {"score": p["score"], "grade": p["grade"], "components": p["components"]}
                                 for sid, p in per.items()},
                "expectation_met": bool(report.get("passed")),
                "checks_passed": passed, "checks_total": total,
                "deductions": [f"[{sid}] {d}" for sid, p in per.items() for d in p["deductions"]],
                "method": "mean of per-subarray session scores; " + SESSION_METHOD}
    if isinstance(report.get("final_states"), dict) and "TMC" in report["final_states"] and "metrics" in report \
            and kind == "observation_session":
        return score_session(report)
    return _legacy_score(report)
