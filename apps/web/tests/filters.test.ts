import { describe, expect, it } from "vitest";

import { availableSources, EMPTY_FINDING_FILTERS, filterFindings, sortFindings } from "@/lib/filters";
import type { Finding } from "@/lib/schemas";

function finding(overrides: Partial<Finding> = {}): Finding {
  return {
    id: "f1",
    run_id: "r1",
    fingerprint: "fp1",
    path: "app.py",
    symbol: "run",
    start_line: 10,
    end_line: 10,
    old_start_line: null,
    old_end_line: null,
    side: "RIGHT",
    category: "security",
    severity: "high",
    rule_id: "rule.one",
    source: "python_ast",
    sources: ["python_ast", "ruff"],
    confidence: "high",
    title: "Title",
    message: "Message",
    evidence: "eval(x)",
    evidence_digest: "digest",
    suggestion: "Fix",
    provenance: [],
    status: "draft",
    is_contextual: false,
    anchorable: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("finding filters", () => {
  const items = [
    finding({ id: "a", severity: "high", category: "security", status: "draft" }),
    finding({
      id: "b",
      severity: "low",
      category: "testing",
      status: "dismissed",
      source: "ai.testing",
      sources: ["ai.testing"],
      path: "tests/test_a.py",
    }),
    finding({
      id: "c",
      severity: "medium",
      category: "reliability",
      status: "accepted",
      source: "bandit",
      sources: ["bandit"],
      confidence: "medium",
      path: "app.py",
    }),
  ];

  it("filters by severity, category, status, confidence, path and source prefix", () => {
    expect(filterFindings(items, { ...EMPTY_FINDING_FILTERS, severity: "high" }).map((f) => f.id)).toEqual(["a"]);
    expect(filterFindings(items, { ...EMPTY_FINDING_FILTERS, category: "testing" }).map((f) => f.id)).toEqual(["b"]);
    expect(filterFindings(items, { ...EMPTY_FINDING_FILTERS, status: "accepted" }).map((f) => f.id)).toEqual(["c"]);
    expect(filterFindings(items, { ...EMPTY_FINDING_FILTERS, confidence: "medium" }).map((f) => f.id)).toEqual(["c"]);
    expect(filterFindings(items, { ...EMPTY_FINDING_FILTERS, filePath: "tests/test_a.py" }).map((f) => f.id)).toEqual(["b"]);
    expect(filterFindings(items, { ...EMPTY_FINDING_FILTERS, source: "ruff" }).map((f) => f.id)).toEqual(["a"]);
    expect(filterFindings(items, { ...EMPTY_FINDING_FILTERS, source: "ai" }).map((f) => f.id)).toEqual(["b"]);
    expect(filterFindings(items, EMPTY_FINDING_FILTERS)).toHaveLength(3);
  });

  it("sorts deterministically by severity then path and line", () => {
    const ordered = sortFindings(items).map((f) => f.id);
    expect(ordered).toEqual(["a", "c", "b"]);
    const sameSeverity = sortFindings([
      finding({ id: "z", path: "b.py", start_line: 1 }),
      finding({ id: "y", path: "a.py", start_line: 5 }),
      finding({ id: "x", path: "a.py", start_line: 2 }),
    ]).map((f) => f.id);
    expect(sameSeverity).toEqual(["x", "y", "z"]);
  });

  it("collects unique available sources", () => {
    expect(availableSources(items)).toEqual(["ai.testing", "bandit", "python_ast", "ruff"]);
  });
});
