"""Validated JSON persistence for custom simulation scenarios (v0.7).

File format (``data/custom_scenarios.json``)::

    {"<name>": {"name": "<name>", "kind": "session" | "parallel", "config": {...}}}

``kind`` defaults to ``session`` for entries written before it existed. Every
entry is validated before it is written, and writes are atomic (temp file +
replace) so a crash cannot leave a half-written library.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from ..parallel.coordinator import ParallelRunConfig
from ..session.observation import SessionConfig

KINDS = ("session", "parallel")


class ScenarioRepository:
    def __init__(self, path: str | Path = "data/custom_scenarios.json"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({})

    # ------------------------------------------------------------------ io
    def _write(self, data: dict[str, Any]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".scenarios-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def all(self) -> dict[str, dict[str, Any]]:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def names(self, kind: str | None = None) -> list[str]:
        return sorted(n for n, e in self.all().items() if kind is None or e.get("kind", "session") == kind)

    # ------------------------------------------------------------------ validation
    @staticmethod
    def validate(kind: str, config: dict[str, Any]) -> None:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        if kind == "session":
            SessionConfig.from_dict(config).validate()
        else:
            ParallelRunConfig.from_dict(config).validate()

    # ------------------------------------------------------------------ crud
    def save(self, name: str, config: dict[str, Any], kind: str = "session") -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise ValueError("Scenario name cannot be empty")
        self.validate(kind, config)
        data = self.all()
        data[name] = {"name": name, "kind": kind, "config": config}
        self._write(data)
        return data[name]

    def entry(self, name: str) -> dict[str, Any]:
        data = self.all()
        if name not in data:
            raise KeyError(name)
        return {"kind": "session", **data[name]}

    def load(self, name: str) -> SessionConfig:
        entry = self.entry(name)
        if entry["kind"] != "session":
            raise ValueError(f"'{name}' is a {entry['kind']} scenario; use load_parallel()")
        return SessionConfig.from_dict(entry["config"])

    def load_parallel(self, name: str) -> ParallelRunConfig:
        entry = self.entry(name)
        if entry["kind"] != "parallel":
            raise ValueError(f"'{name}' is a {entry['kind']} scenario; use load()")
        return ParallelRunConfig.from_dict(entry["config"])

    def delete(self, name: str) -> None:
        data = self.all()
        if name not in data:
            raise KeyError(name)
        del data[name]
        self._write(data)
