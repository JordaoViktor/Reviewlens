# ADR 0003: Model trust and evidence validation

## Status
Accepted.

## Context
LLMs can fabricate paths, lines and evidence, and repository text can contain prompt injection.

## Decision
AI is optional enrichment. Providers implement a narrow `review()` contract with structured output;
every candidate is schema-validated, path/line/evidence-validated against the snapshot, redacted,
rule-ID-namespaced and capped. The model has no tools, shell, filesystem write, network, GitHub
credentials or MCP write access. The orchestrator, not the model, decides state transitions and
publishing. AI-only findings do not block gates unless an owner explicitly opts into human-confirmed AI
blocking.

## Consequences
- Invalid or ungrounded candidates are rejected and counted.
- Deterministic scanners remain the security authority; their findings survive model disagreement.
- The fake provider keeps CI deterministic; local Ollama is opt-in and measured separately.
