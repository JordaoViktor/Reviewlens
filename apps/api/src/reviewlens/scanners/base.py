from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from reviewlens.review.evidence import RawFinding
from reviewlens.review.snapshot import Snapshot


@dataclass
class ScannerContext:
    snapshot: Snapshot
    diffs: list[object]
    files_to_scan: list[str]
    workspace_id: str
    run_id: str
    scratch_root: Path | None = None
    snapshot_dir: Path | None = None
    reports_dir: Path | None = None
    tmp_dir: Path | None = None
    timeout_seconds: float = 60.0
    max_output_bytes: int = 1_000_000
    custom_rules: list[dict[str, object]] = field(default_factory=list)
    language_filter: str | None = None


@dataclass
class AdapterOutput:
    adapter: str
    adapter_version: str
    status: str
    elapsed_ms: int = 0
    findings: list[RawFinding] = field(default_factory=list)
    coverage: dict[str, object] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)
    error_code: str | None = None
    rejected_candidates: int = 0


class ScannerAdapter(Protocol):
    name: str

    def version(self) -> str: ...

    def is_available(self) -> bool: ...

    def applicable(self, files: list[str]) -> list[str]: ...

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput: ...
