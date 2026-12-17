import type { Finding } from "@/lib/schemas";

export interface FindingFilterState {
  severity: string;
  category: string;
  source: string;
  confidence: string;
  status: string;
  filePath?: string;
}

export const EMPTY_FINDING_FILTERS: FindingFilterState = {
  severity: "",
  category: "",
  source: "",
  confidence: "",
  status: "",
};

export function filterFindings(findings: Finding[], filters: FindingFilterState): Finding[] {
  return findings.filter((finding) => {
    if (filters.severity && finding.severity !== filters.severity) return false;
    if (filters.category && finding.category !== filters.category) return false;
    if (filters.confidence && finding.confidence !== filters.confidence) return false;
    if (filters.status && finding.status !== filters.status) return false;
    if (filters.filePath && finding.path !== filters.filePath) return false;
    if (filters.source) {
      const sources = finding.sources.length > 0 ? finding.sources : [finding.source];
      if (!sources.some((source) => source === filters.source || source.startsWith(filters.source))) {
        return false;
      }
    }
    return true;
  });
}

export function sortFindings(findings: Finding[]): Finding[] {
  const rank: Record<string, number> = { critical: 5, high: 4, medium: 3, low: 2, info: 1 };
  return [...findings].sort((a, b) => {
    const sev = (rank[b.severity] ?? 0) - (rank[a.severity] ?? 0);
    if (sev !== 0) return sev;
    const path = a.path.localeCompare(b.path);
    if (path !== 0) return path;
    const line = a.start_line - b.start_line;
    if (line !== 0) return line;
    return a.rule_id.localeCompare(b.rule_id);
  });
}

export function availableSources(findings: Finding[]): string[] {
  const sources = new Set<string>();
  for (const finding of findings) {
    for (const source of finding.sources.length > 0 ? finding.sources : [finding.source]) {
      sources.add(source);
    }
  }
  return [...sources].sort();
}
