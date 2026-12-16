"""Simulated command payloads and payload-level fault rules (v0.7).

Each AssignResources / Configure / Scan command carries a minimal JSON payload.
When ``SessionConfig.payload_validation`` is on, the session checks the payload
before each leaf command and turns a violated rule into that leaf's injected
outcome (``fail`` or ``reject``) with a realistic message. This reproduces
integration-test failures such as CSP Configure "Receive addresses is empty".

IMPORTANT: the ``simplified`` payload shape and rules are a *placeholder*
simulation schema (``SCHEMA_ID``), not the SKA telmodel interface schemas.

v0.8 adds a second payload set for the ``ska-low-32.5.0`` release profile
(``PINNED_PAYLOADS`` / ``PINNED_RULES``). Its payloads copy the structure and
interface URIs of the BADGER rel-3079 scheduling block ``1-aperture-1-station``
(tests/low_new/data/1-aperture-1-station: assign 4.0, configure 4.0, scan 4.2),
trimmed for size. Its rules are informed by ska-telmodel 1.33.0 (TM/tmc/schema.py)
and the ska-low unhappy-path tests, but they are simulator rules: real telmodel
schema validation is not run.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Callable

SCHEMA_ID = "sim-payload/0.1 (placeholder, not an SKA schema)"

DEFAULT_PAYLOADS: dict[str, dict[str, Any]] = {
    "AssignResources": {
        "interface": SCHEMA_ID,
        "csp": {"subarray_config_defined": True, "subarray_id": 1},
        "sdp": {"execution_block_id": "eb-sim-00001", "processing_blocks": ["pb-sim-00001"]},
    },
    "Configure": {
        "interface": SCHEMA_ID,
        "csp": {"config_id": "sim-config-1", "receive_addresses": ["sim-recv-0:9000"]},
        "sdp": {"scan_type": "science"},
        "mccs": {"subarray_beams": [{"subarray_beam_id": 1}]},
    },
    "Scan": {"interface": SCHEMA_ID, "scan_id": 1},
}


@dataclass(frozen=True)
class PayloadRule:
    command: str
    component: str          # TMC (whole command refused by TMC) | CSP | SDP | MCCS
    description: str
    check: Callable[[dict[str, Any]], bool]   # returns True when the payload is VALID
    outcome: str            # "fail" (accepted, then fails) or "reject" (refused at submission)
    message: str
    # Optional cross-command check (payload, all payloads) -> valid; overrides ``check``.
    check_all: Callable[[dict[str, Any], dict[str, dict[str, Any]]], bool] | None = None
    source: str = ""

    def valid(self, payload: dict[str, Any], payloads: dict[str, dict[str, Any]]) -> bool:
        return self.check_all(payload, payloads) if self.check_all else self.check(payload)


def _get(payload: dict[str, Any], *path: str) -> Any:
    node: Any = payload
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _non_empty(value: Any) -> bool:
    return bool(value) if isinstance(value, (str, list, dict)) else value is not None


RULES: tuple[PayloadRule, ...] = (
    # Seen in integration testing: CSP subarray configuration missing in a simulated environment.
    PayloadRule("AssignResources", "CSP", "csp.subarray_config_defined is true",
                lambda p: _get(p, "csp", "subarray_config_defined") is True, "fail",
                "CSP AssignResources failed: CSP subarray configuration is undefined (simulated)"),
    PayloadRule("AssignResources", "SDP", "sdp.execution_block_id is non-empty",
                lambda p: _non_empty(_get(p, "sdp", "execution_block_id")), "reject",
                "SDP AssignResources rejected: execution_block_id missing (simulated payload validation)"),
    PayloadRule("AssignResources", "SDP", "sdp.processing_blocks is non-empty",
                lambda p: _non_empty(_get(p, "sdp", "processing_blocks")), "reject",
                "SDP AssignResources rejected: no processing blocks (simulated payload validation)"),
    # Seen in integration testing: CSP Configure fails because receive addresses are empty.
    PayloadRule("Configure", "CSP", "csp.receive_addresses is non-empty",
                lambda p: _non_empty(_get(p, "csp", "receive_addresses")), "fail",
                "CSP Configure failed: Receive addresses is empty (simulated)"),
    PayloadRule("Configure", "CSP", "csp.config_id is non-empty",
                lambda p: _non_empty(_get(p, "csp", "config_id")), "reject",
                "CSP Configure rejected: config_id missing (simulated payload validation)"),
    PayloadRule("Configure", "SDP", "sdp.scan_type is non-empty",
                lambda p: _non_empty(_get(p, "sdp", "scan_type")), "reject",
                "SDP Configure rejected: scan_type missing (simulated payload validation)"),
    PayloadRule("Configure", "MCCS", "mccs.subarray_beams is non-empty",
                lambda p: _non_empty(_get(p, "mccs", "subarray_beams")), "reject",
                "MCCS Configure rejected: no subarray beams configured (simulated payload validation)"),
    *(PayloadRule("Scan", comp, "scan_id is a positive integer",
                  lambda p: isinstance(p.get("scan_id"), int) and not isinstance(p.get("scan_id"), bool)
                  and p["scan_id"] > 0, "reject",
                  f"{comp} Scan rejected: scan_id must be a positive integer (simulated payload validation)")
      for comp in ("CSP", "SDP", "MCCS")),
)


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return ``base`` with ``override`` merged in recursively (override wins; lists replace)."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


# ---------------------------------------------------------------- ska-low-32.5.0 payloads
_TMC = "https://schema.skao.int/"
PINNED_SCHEMA_ID = "BADGER 1-aperture-1-station shapes (TMC assign 4.0, configure 4.0, scan 4.2)"
PINNED_PAYLOADS: dict[str, dict[str, Any]] = {
    "AssignResources": {
        "interface": _TMC + "ska-low-tmc-assignresources/4.0",
        "subarray_id": 1,
        "csp": {},
        "sdp": {
            "interface": _TMC + "ska-sdp-assignres/0.4",
            "execution_block": {
                "eb_id": "eb-sim-20261202-00001", "max_length": 10000.0, "context": {},
                "beams": [{"beam_id": "vis0", "function": "visibilities"}],
                "scan_types": [{"scan_type_id": "science1",
                                "beams": {"vis0": {"field_id": "47 Tuc", "channels_id": "vis_channels",
                                                   "polarisations_id": "all"}}}],
            },
            "resources": {"receptors": ["C1"], "receive_nodes": 1},
            "processing_blocks": [{"pb_id": "pb-sim-20261202-00001", "parameters": {"dry_run": True},
                                   "script": {"kind": "realtime", "name": "vis-receive", "version": "6.1.0"}}],
        },
        "mccs": {
            "interface": _TMC + "ska-low-mccs-controller-allocate/3.0",
            "subarray_beams": [{"subarray_beam_id": 1, "apertures": [{"station_id": 1, "aperture_id": "AP001.01"}],
                                "number_of_channels": 96}],
        },
    },
    "Configure": {
        "interface": _TMC + "ska-low-tmc-configure/4.0",
        "sdp": {"interface": _TMC + "ska-sdp-configure/0.4", "scan_type": "science1"},
        "csp": {
            "interface": _TMC + "ska-low-csp-configure/3.2",
            "common": {"config_id": "csp config 1"},
            "lowcbf": {"stations": {"stns": [[345, 1], [350, 1]], "stn_beams": [{"beam_id": 1, "freq_ids": [208, 209]}]},
                       "vis": {"fsp": {"fsp_ids": [1], "firmware": ""},
                               "stn_beams": [{"stn_beam_id": 1, "integration_ms": 849}]}},
        },
        "mccs": {"subarray_beams": [{"subarray_beam_id": 1, "update_rate": 0.0,
                                     "logical_bands": [{"start_channel": 80, "number_of_channels": 16}],
                                     "apertures": [{"aperture_id": "AP001.01", "weighting_key_ref": "aperture2"}]}]},
        "tmc": {"scan_duration": 10.0},
    },
    "Scan": {"interface": _TMC + "ska-low-tmc-scan/4.2", "transaction_id": "txn-sim-00001", "scan_id": 1,
             "duration": 10.0},
}


def _scan_types(payloads: dict[str, dict[str, Any]]) -> set[str]:
    eb = _get(payloads.get("AssignResources", {}), "sdp", "execution_block") or {}
    return {st.get("scan_type_id") for st in eb.get("scan_types", []) if isinstance(st, dict)}


def _interface(prefix: str) -> Callable[[dict[str, Any]], bool]:
    return lambda p: isinstance(p.get("interface"), str) and p["interface"].startswith(_TMC + prefix + "/")


PINNED_RULES: tuple[PayloadRule, ...] = (
    # TMC-level: TMC validates the JSON and refuses the command before any fan-out.
    PayloadRule("AssignResources", "TMC", "interface is ska-low-tmc-assignresources/*",
                _interface("ska-low-tmc-assignresources"), "reject",
                "TMC AssignResources rejected: unsupported or missing interface", source="TM/tmc/version.py:6-15"),
    PayloadRule("AssignResources", "TMC", "subarray_id is an integer 1-16",
                lambda p: isinstance(p.get("subarray_id"), int) and not isinstance(p.get("subarray_id"), bool)
                and 1 <= p["subarray_id"] <= 16, "reject",
                "TMC AssignResources rejected: invalid subarray_id", source="TM/tmc/schema.py:150-359"),
    PayloadRule("Configure", "TMC", "interface is ska-low-tmc-configure/*", _interface("ska-low-tmc-configure"),
                "reject", "TMC Configure rejected: unsupported or missing interface", source="TM/tmc/version.py:6-15"),
    PayloadRule("Configure", "TMC", "tmc.scan_duration >= 0 when present",
                lambda p: _get(p, "tmc", "scan_duration") is None
                or (isinstance(_get(p, "tmc", "scan_duration"), (int, float)) and _get(p, "tmc", "scan_duration") >= 0),
                "reject", "TMC Configure rejected: tmc.scan_duration must be >= 0", source="TM/tmc/schema.py:362-447"),
    PayloadRule("Scan", "TMC", "scan_id is an integer", lambda p: isinstance(p.get("scan_id"), int)
                and not isinstance(p.get("scan_id"), bool), "reject",
                "TMC Scan rejected: scan_id must be an integer", source="TM/tmc/schema.py:450-490"),
    # Leaf-level
    PayloadRule("AssignResources", "SDP", "sdp.execution_block.eb_id is non-empty",
                lambda p: _non_empty(_get(p, "sdp", "execution_block", "eb_id")), "reject",
                "SDP AssignResources rejected: execution block has no eb_id", source="TM/sdp/schemas"),
    PayloadRule("AssignResources", "SDP", "sdp.processing_blocks is non-empty",
                lambda p: _non_empty(_get(p, "sdp", "processing_blocks")), "fail",
                "SDP AssignResources failed: no processing blocks to deploy", source="TM/sdp/schemas"),
    PayloadRule("AssignResources", "MCCS", "every mccs.subarray_beams[] has apertures",
                lambda p: _non_empty(_get(p, "mccs", "subarray_beams"))
                and all(_non_empty(b.get("apertures")) for b in _get(p, "mccs", "subarray_beams")), "reject",
                "MCCS allocate rejected: subarray beam without apertures", source="TM/mccs/schema.py:160-227"),
    PayloadRule("Configure", "SDP", "sdp.scan_type is defined in the assigned execution block", lambda p: True,
                "fail", "SDP Configure failed: scan_type is not defined in the execution block",
                check_all=lambda p, allp: _get(p, "sdp", "scan_type") in _scan_types(allp),
                source="TM/sdp/schemas/v0_3.py:247-265 (scan_type required)"),
    PayloadRule("Configure", "CSP", "csp.common.config_id is non-empty",
                lambda p: _non_empty(_get(p, "csp", "common", "config_id")), "reject",
                "CSP Configure rejected: common.config_id missing", source="TM/csp/low_schema.py:111-175"),
    PayloadRule("Configure", "CSP", "csp.lowcbf.vis.fsp.firmware is empty or a valid version",
                lambda p: (_get(p, "csp", "lowcbf", "vis", "fsp", "firmware") or "") in {""}
                or str(_get(p, "csp", "lowcbf", "vis", "fsp", "firmware")).startswith("ska-low-cbf-fw-corr"), "fail",
                "CSP Configure failed: firmware version not found (CSP subarray FAULT)",
                source="ska-low tests/functional/test_unhappy_path.py:124-136"),
    PayloadRule("Configure", "MCCS", "mccs.subarray_beams is non-empty",
                lambda p: _non_empty(_get(p, "mccs", "subarray_beams")), "reject",
                "MCCS Configure rejected: no subarray beams", source="TM/tmc/schema.py:1253-1504"),
)

PAYLOAD_SETS: dict[str, tuple[dict[str, dict[str, Any]], tuple[PayloadRule, ...], str]] = {
    "simplified": (DEFAULT_PAYLOADS, RULES, SCHEMA_ID),
    "ska-low-32.5.0": (PINNED_PAYLOADS, PINNED_RULES, PINNED_SCHEMA_ID),
    "adr-obsstate": (PINNED_PAYLOADS, PINNED_RULES, PINNED_SCHEMA_ID),
}


def _set(profile: str):
    try:
        return PAYLOAD_SETS[profile]
    except KeyError:
        raise ValueError(f"No payload set for profile '{profile}'") from None


def effective_payloads(overrides: dict[str, dict[str, Any]] | None,
                       profile: str = "simplified") -> dict[str, dict[str, Any]]:
    defaults, _, _ = _set(profile)
    overrides = overrides or {}
    unknown = set(overrides) - set(defaults)
    if unknown:
        raise ValueError(f"payload_overrides keys must be among {sorted(defaults)}; got {sorted(unknown)}")
    return {cmd: deep_merge(payload, overrides.get(cmd, {})) for cmd, payload in defaults.items()}


def first_violation(command: str, component: str, payloads: dict[str, dict[str, Any]],
                    profile: str = "simplified") -> PayloadRule | None:
    """First rule violated by ``component``'s view of ``command``'s payload, if any."""
    payload = payloads.get(command)
    if payload is None:
        return None
    for rule in _set(profile)[1]:
        if rule.command == command and rule.component == component and not rule.valid(payload, payloads):
            return rule
    return None


def validate_all(payloads: dict[str, dict[str, Any]], profile: str = "simplified") -> list[dict[str, str]]:
    """Every violated rule, for reporting (independent of which leaves are active)."""
    return [{"command": r.command, "component": r.component, "rule": r.description,
             "outcome": r.outcome, "message": r.message}
            for r in _set(profile)[1] if not r.valid(payloads.get(r.command, {}), payloads)]


def schema_id(profile: str = "simplified") -> str:
    return _set(profile)[2]
