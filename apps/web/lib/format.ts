export const SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"] as const;

export function severityLabel(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

export function humanize(value: string): string {
  return value
    .replaceAll("_", " ")
    .replaceAll("-", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString();
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = ms / 1000;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.round(seconds % 60);
  return `${minutes}m ${remainder}s`;
}

export function shortSha(sha: string | null | undefined): string {
  if (!sha) return "—";
  return sha.slice(0, 10);
}

export function activeRunStatus(status: string): boolean {
  return ["queued", "fetching", "scanning", "ai_review", "validating"].includes(status);
}

export function severityTone(value: string): string {
  switch (value) {
    case "critical":
      return "bg-red-950 text-red-100 border-red-700";
    case "high":
      return "bg-red-100 text-red-900 border-red-300";
    case "medium":
      return "bg-amber-100 text-amber-900 border-amber-300";
    case "low":
      return "bg-sky-100 text-sky-900 border-sky-300";
    default:
      return "bg-slate-100 text-slate-700 border-slate-300";
  }
}

export function gateTone(value: string | null | undefined): string {
  switch (value) {
    case "pass":
      return "bg-emerald-100 text-emerald-900 border-emerald-300";
    case "fail":
      return "bg-red-100 text-red-900 border-red-300";
    case "inconclusive":
      return "bg-amber-100 text-amber-900 border-amber-300";
    default:
      return "bg-slate-100 text-slate-700 border-slate-300";
  }
}

export function statusTone(value: string): string {
  switch (value) {
    case "completed":
    case "published":
    case "succeeded":
    case "verified":
    case "pass":
      return "bg-emerald-100 text-emerald-900 border-emerald-300";
    case "failed":
    case "refused":
    case "fail":
      return "bg-red-100 text-red-900 border-red-300";
    case "partial":
    case "unknown":
    case "inconclusive":
    case "cancelled":
    case "superseded":
      return "bg-amber-100 text-amber-900 border-amber-300";
    default:
      return "bg-slate-100 text-slate-700 border-slate-300";
  }
}
