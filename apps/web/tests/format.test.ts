import { describe, expect, it } from "vitest";

import {
  activeRunStatus,
  formatDate,
  formatDuration,
  gateTone,
  humanize,
  severityLabel,
  severityTone,
  shortSha,
  statusTone,
} from "@/lib/format";

describe("format helpers", () => {
  it("formats durations across units", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(42)).toBe("42 ms");
    expect(formatDuration(1500)).toBe("1.5 s");
    expect(formatDuration(65_000)).toBe("1m 5s");
  });

  it("formats severity labels and accessible tones", () => {
    expect(severityLabel("critical")).toBe("Critical");
    expect(severityLabel("low")).toBe("Low");
    expect(severityTone("high")).toContain("red");
    expect(gateTone("pass")).toContain("emerald");
    expect(gateTone("inconclusive")).toContain("amber");
    expect(statusTone("cancelled")).toContain("amber");
    expect(statusTone("completed")).toContain("emerald");
  });

  it("humanizes enum values and shortens SHAs", () => {
    expect(humanize("false_positive")).toBe("False Positive");
    expect(shortSha("a".repeat(40))).toBe("aaaaaaaaaa");
    expect(shortSha(null)).toBe("—");
  });

  it("detects active run statuses", () => {
    for (const status of ["queued", "fetching", "scanning", "ai_review", "validating"]) {
      expect(activeRunStatus(status)).toBe(true);
    }
    for (const status of ["completed", "partial", "failed", "cancelled", "superseded"]) {
      expect(activeRunStatus(status)).toBe(false);
    }
  });

  it("handles invalid dates safely", () => {
    expect(formatDate("not-a-date")).toBe("—");
    expect(formatDate("2026-01-01T00:00:00Z")).not.toBe("—");
  });
});
