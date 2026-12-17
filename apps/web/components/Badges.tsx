import { Badge } from "@/components/ui";
import { gateTone, humanize, severityLabel, severityTone, statusTone } from "@/lib/format";

export function SeverityBadge({ severity }: { severity: string }) {
  return (
    <Badge tone={severityTone(severity)} aria-label={`Severity: ${severityLabel(severity)}`}>
      {severityLabel(severity)}
    </Badge>
  );
}

export function GateBadge({ state }: { state: string | null | undefined }) {
  const label = state ? humanize(state) : "Not evaluated";
  return (
    <Badge tone={gateTone(state)} aria-label={`Quality gate: ${label}`}>
      Gate: {label}
    </Badge>
  );
}

export function StatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={statusTone(status)} aria-label={`Status: ${humanize(status)}`}>
      {humanize(status)}
    </Badge>
  );
}

export function ReviewStatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={statusTone(status)} aria-label={`Review status: ${humanize(status)}`}>
      {humanize(status)}
    </Badge>
  );
}
