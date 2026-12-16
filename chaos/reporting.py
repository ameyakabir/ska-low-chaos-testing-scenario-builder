import json
from pathlib import Path
from typing import Dict, Any


def export_json(result: Dict[str, Any], destination: str) -> str:
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return str(path)
