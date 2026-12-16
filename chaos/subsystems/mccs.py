"""MCCS Subarray state machine, station/beam resource allocation, and AdminMode/DevState gates.

Informed by SKA-Low MCCS subarray and station/beam concepts, deliberately simplified
for deterministic chaos simulation. Not a release-exact SKA Tango device contract.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class DevState(str, Enum):
    ON = "ON"
    OFF = "OFF"
    FAULT = "FAULT"
    DISABLE = "DISABLE"
    ALARM = "ALARM"
    UNKNOWN = "UNKNOWN"


class AdminMode(str, Enum):
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    ENGINEERING = "ENGINEERING"
    NOT_FITTED = "NOT_FITTED"


class MCCSResourceConflictError(RuntimeError):
    """Raised when two concurrent subarrays request overlapping MCCS stations or beams."""


@dataclass
class MCCSAllocation:
    subarray_id: str
    station_ids: list[int] = field(default_factory=list)
    subarray_beam_ids: list[int] = field(default_factory=list)


class MCCSResourcePool:
    """Shared MCCS station and subarray-beam registry across parallel subarrays."""

    def __init__(self, total_stations: int = 8, total_beams: int = 8) -> None:
        self.total_stations = total_stations
        self.total_beams = total_beams
        self.allocated_stations: dict[int, str] = {}  # station_id -> subarray_id
        self.allocated_beams: dict[int, str] = {}     # beam_id -> subarray_id
        # v0.8: stations also used by further subarrays when allocation is non-exclusive
        self.shared_stations: dict[int, list[str]] = {}

    def allocate(self, subarray_id: str, station_ids: list[int], beam_ids: list[int],
                 exclusive: bool = True) -> MCCSAllocation:
        """Allocate stations and subarray beams.

        ``exclusive=False`` (ska-low-32.5.0 profile) lets a station that another subarray
        already holds be shared, as BADGER two_subarrays.feature expects; beam IDs are then
        per-subarray and not checked for conflicts.
        """
        if not exclusive:
            for st in station_ids:
                if st < 1 or st > self.total_stations:
                    raise ValueError(f"Station ID {st} out of range (1..{self.total_stations})")
                owner = self.allocated_stations.setdefault(st, subarray_id)
                if owner != subarray_id and subarray_id not in self.shared_stations.setdefault(st, []):
                    self.shared_stations[st].append(subarray_id)
            return MCCSAllocation(subarray_id=subarray_id, station_ids=list(station_ids), subarray_beam_ids=list(beam_ids))
        for st in station_ids:
            if st < 1 or st > self.total_stations:
                raise ValueError(f"Station ID {st} out of range (1..{self.total_stations})")
            owner = self.allocated_stations.get(st)
            if owner is not None and owner != subarray_id:
                raise MCCSResourceConflictError(
                    f"MCCS station {st} already allocated to {owner}; cannot assign to {subarray_id}"
                )
        for bm in beam_ids:
            if bm < 1 or bm > self.total_beams:
                raise ValueError(f"Subarray beam ID {bm} out of range (1..{self.total_beams})")
            owner = self.allocated_beams.get(bm)
            if owner is not None and owner != subarray_id:
                raise MCCSResourceConflictError(
                    f"MCCS subarray beam {bm} already allocated to {owner}; cannot assign to {subarray_id}"
                )
        for st in station_ids:
            self.allocated_stations[st] = subarray_id
        for bm in beam_ids:
            self.allocated_beams[bm] = subarray_id
        return MCCSAllocation(subarray_id=subarray_id, station_ids=list(station_ids), subarray_beam_ids=list(beam_ids))

    def release(self, subarray_id: str) -> None:
        for st, sharers in list(self.shared_stations.items()):
            if subarray_id in sharers:
                sharers.remove(subarray_id)
            if self.allocated_stations.get(st) == subarray_id and sharers:
                self.allocated_stations[st] = sharers.pop(0)   # hand ownership to a sharer
            if not sharers:
                del self.shared_stations[st]
        self.allocated_stations = {k: v for k, v in self.allocated_stations.items() if v != subarray_id}
        self.allocated_beams = {k: v for k, v in self.allocated_beams.items() if v != subarray_id}

    def snapshot(self) -> dict[str, Any]:
        snap = {
            "allocated_stations": dict(sorted(self.allocated_stations.items())),
            "allocated_beams": dict(sorted(self.allocated_beams.items())),
        }
        if self.shared_stations:
            snap["shared_stations"] = {k: list(v) for k, v in sorted(self.shared_stations.items())}
        return snap


class MCCSSubarrayModel:
    """Tracks MCCS subarray operational gates (AdminMode, DevState) and station/beam allocations."""

    def __init__(
        self,
        subarray_id: str = "subarray-01",
        admin_mode: AdminMode = AdminMode.ONLINE,
        dev_state: DevState = DevState.ON,
        station_ids: list[int] | None = None,
        beam_ids: list[int] | None = None,
        pool: MCCSResourcePool | None = None,
    ) -> None:
        self.subarray_id = subarray_id
        self.admin_mode = AdminMode(admin_mode)
        self.dev_state = DevState(dev_state)
        self.requested_stations = list(station_ids) if station_ids is not None else [1, 2]
        self.requested_beams = list(beam_ids) if beam_ids is not None else [1]
        self.pool = pool or MCCSResourcePool()
        self.allocation: MCCSAllocation | None = None

    def check_operational_gate(self, command: str) -> tuple[bool, str]:
        """Validate whether MCCS accepts commands under current AdminMode and DevState."""
        if self.admin_mode not in {AdminMode.ONLINE, AdminMode.ENGINEERING}:
            return False, f"MCCS {command} rejected: adminMode is {self.admin_mode.value} (must be ONLINE or ENGINEERING)"
        if self.dev_state != DevState.ON and command not in {"Abort", "Restart", "ObsReset"}:
            return False, f"MCCS {command} rejected: devState is {self.dev_state.value}"
        return True, "Operational gate passed"

    def allocate_resources(self, exclusive: bool = True) -> MCCSAllocation:
        self.allocation = self.pool.allocate(self.subarray_id, self.requested_stations, self.requested_beams,
                                             exclusive=exclusive)
        return self.allocation

    def release_resources(self) -> None:
        self.pool.release(self.subarray_id)
        self.allocation = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "subarray_id": self.subarray_id,
            "admin_mode": self.admin_mode.value,
            "dev_state": self.dev_state.value,
            "requested_stations": list(self.requested_stations),
            "requested_beams": list(self.requested_beams),
            "allocated": (
                {"station_ids": self.allocation.station_ids, "subarray_beam_ids": self.allocation.subarray_beam_ids}
                if self.allocation else None
            ),
        }
