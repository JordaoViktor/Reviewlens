"""Export the OpenAPI document for the ReviewLens API.

Usage (from repository root):
    apps/api/.venv/bin/python apps/api/scripts/export_openapi.py
"""
from __future__ import annotations

import json
from pathlib import Path

from reviewlens.api.app import app

ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / "packages" / "contracts" / "openapi.json"


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document = app.openapi()
    OUTPUT.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
