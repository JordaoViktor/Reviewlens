from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from reviewlens.config import Settings
from reviewlens.review.redaction import redact_text


@dataclass
class PreparedBatch:
    batch_id: int
    text: str
    context: dict[str, Any]
    token_estimate: int


@dataclass
class PreparedContext:
    batches: list[PreparedBatch] = field(default_factory=list)
    partial: bool = False
    partial_reasons: list[str] = field(default_factory=list)
    token_estimate: int = 0


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _payload_size(entries: list[dict[str, Any]], findings: list[dict[str, Any]]) -> int:
    payload = {
        "untrusted_repository_data": True,
        "changed_files": entries,
        "static_findings": findings,
    }
    return len(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def prepare_context(
    *,
    snapshot_files: dict[str, str],
    redacted_files: dict[str, str],
    diffs: list[Any],
    static_findings: list[dict[str, Any]],
    settings: Settings,
) -> PreparedContext:
    from reviewlens.review.symbols import extract_symbols, symbol_at

    del snapshot_files
    symbols_by_file: dict[str, list[Any]] = {}
    for diff in diffs:
        path = diff.new_path or diff.old_path
        if path and path in redacted_files and path not in symbols_by_file:
            symbols, _ = extract_symbols(redacted_files[path], path)
            symbols_by_file[path] = symbols

    changed_entries: list[dict[str, Any]] = []
    for diff in diffs:
        path = diff.new_path or diff.old_path
        if not path or path not in redacted_files:
            continue
        hunk_lines: list[dict[str, Any]] = []
        for hunk in diff.hunks:
            for line in hunk.lines:
                if line.kind == "del" and not line.content.strip():
                    continue
                hunk_lines.append(
                    {
                        "kind": line.kind,
                        "new_line": line.new_line,
                        "old_line": line.old_line,
                        "content": redact_text(line.content)[:500],
                    }
                )
        symbols = symbols_by_file.get(path, [])
        changed_entries.append(
            {
                "path": path,
                "language": getattr(diff, "language", "other"),
                "status": getattr(diff, "status", "modified"),
                "symbols": [
                    symbol_at(symbols, line) for line in sorted(diff.added_new_lines())
                ][:20],
                "lines": hunk_lines[:400],
            }
        )

    finding_entries = [
        {
            "path": str(f.get("path", "")),
            "start_line": int(f.get("start_line", 0) or 0),
            "category": str(f.get("category", "")),
            "severity": str(f.get("severity", "")),
            "rule_id": str(f.get("rule_id", "")),
            "message": redact_text(str(f.get("message", "")))[:400],
            "evidence": redact_text(str(f.get("evidence", "")))[:400],
        }
        for f in static_findings[:60]
    ]

    context = PreparedContext()
    max_tokens = max(1000, settings.llm_max_input_tokens)
    budget_chars = max_tokens * 4
    max_batches = max(1, settings.llm_max_batches_per_run)

    def findings_for(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        paths = {entry["path"] for entry in entries}
        relevant = [f for f in finding_entries if f["path"] in paths]
        return (relevant or finding_entries[:10])[:30]

    current: list[dict[str, Any]] = []

    def flush() -> None:
        nonlocal current
        if not current:
            return
        findings = findings_for(current)
        payload = {
            "untrusted_repository_data": True,
            "changed_files": current,
            "static_findings": findings,
        }
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        context.batches.append(
            PreparedBatch(
                batch_id=len(context.batches),
                text=text,
                context=payload,
                token_estimate=_estimate_tokens(text),
            )
        )
        current = []

    for original in changed_entries:
        entry = dict(original)
        entry["lines"] = list(original["lines"])
        if _payload_size([entry], findings_for([entry])) > budget_chars // 2:
            context.partial = True
            context.partial_reasons.append(f"ai_context_truncated:{entry['path']}")
            entry["lines"] = entry["lines"][:60]
            entry["truncated"] = True
        if current and _payload_size([*current, entry], findings_for([*current, entry])) > budget_chars:
            if len(context.batches) + 1 >= max_batches:
                context.partial = True
                context.partial_reasons.append("ai_max_batches_reached")
                break
            flush()
        if _payload_size([entry], findings_for([entry])) > budget_chars:
            context.partial = True
            context.partial_reasons.append(f"ai_context_truncated:{entry['path']}")
            entry["lines"] = entry["lines"][: max(5, len(entry["lines"]) // 4)]
            entry["truncated"] = True
            if _payload_size([entry], findings_for([entry])) > budget_chars:
                continue
        current = [*current, entry]

    flush()
    if len(context.batches) > max_batches:
        context.batches = context.batches[:max_batches]
        context.partial = True
        context.partial_reasons.append("ai_max_batches_reached")
    for batch in context.batches:
        context.token_estimate += batch.token_estimate
    context.partial_reasons = sorted(set(context.partial_reasons))[:10]
    return context


def shard_digest(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.encode())
        digest.update(b"\0")
        digest.update(files[path].encode())
        digest.update(b"\0")
    return digest.hexdigest()


_SAFE = re.compile(r"[^a-zA-Z0-9_.-]+")


def safe_rule_component(value: str) -> str:
    cleaned = _SAFE.sub("-", value.strip().lower()).strip("-")
    return cleaned[:60] or "finding"
