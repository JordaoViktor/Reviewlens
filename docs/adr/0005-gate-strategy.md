# ADR 0005: Deterministic quality gate

## Status
Accepted.

## Context
A gate that silently passes on incomplete analysis is dangerous, and LLM prose must not block merges.

## Decision
The gate is deterministic and versioned per policy snapshot. `pass` requires completed required scans
and no undisposed blocking deterministic findings. `fail` means a blocking severity/rule threshold was
exceeded by eligible deterministic or human-confirmed findings. `inconclusive` means a required scanner
failed, the snapshot is partial, the policy is unavailable or coverage is missing. AI-only findings do
not block by default; an owner may explicitly enable human-confirmed AI blocking.

## Consequences
- Partial or unavailable analysis is visible and never silently passes.
- Reviewer decisions (accept/dismiss/false positive) are recomputed into the stored gate state.
- Scores remain interpretable and are never advertised as proof of correctness.
