import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List


class ExperimentStore:
    def __init__(self, db_path: str = "data/experiments.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    def _connect(self):
        return sqlite3.connect(self.db_path)

    def _initialise(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS experiments (
                    experiment_id TEXT PRIMARY KEY,
                    scenario_name TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    result_json TEXT NOT NULL
                )"""
            )

    def save(self, result: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO experiments VALUES (?, ?, ?, ?, ?)",
                (
                    result["experiment_id"],
                    result["scenario_name"],
                    result["started_at"],
                    int(result["passed"]),
                    json.dumps(result),
                ),
            )

    def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT result_json FROM experiments ORDER BY started_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]
