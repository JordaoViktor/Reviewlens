"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Crosshair, Flag, X } from "lucide-react";
import { useState } from "react";

import { SeverityBadge } from "@/components/Badges";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Field,
  Modal,
  Select,
  Skeleton,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import type { Finding } from "@/lib/schemas";

const SEVERITIES = ["critical", "high", "medium", "low", "info"];
const CATEGORIES = ["security", "secrets", "reliability", "performance", "quality", "testing", "style"];
const CONFIDENCES = ["high", "medium", "low"];
const STATUSES = ["draft", "accepted", "dismissed", "false_positive"];

export function ReviewFindings({
  reviewId,
  sources,
  canReview,
  onLocate,
}: {
  reviewId: string;
  sources: string[];
  canReview: boolean;
  onLocate: (finding: Finding) => void;
}) {
  const queryClient = useQueryClient();
  const [filters, setFilters] = useState({
    severity: "",
    category: "",
    confidence: "",
    status: "",
    source: "",
  });
  const [error, setError] = useState<unknown>(null);
  const [decisionDialog, setDecisionDialog] = useState<{
    finding: Finding;
    decision: "dismiss" | "false_positive";
  } | null>(null);
  const [reason, setReason] = useState("");

  const findingsQuery = useQuery({
    queryKey: ["findings", reviewId, filters],
    queryFn: () =>
      api.getFindings(reviewId, {
        limit: 100,
        sort: "severity",
        order: "desc",
        severity: filters.severity || undefined,
        category: filters.category || undefined,
        confidence: filters.confidence || undefined,
        status: filters.status || undefined,
        source: filters.source || undefined,
      }),
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data) return false;
      return false;
    },
  });

  const decisionMutation = useMutation({
    mutationFn: ({
      findingId,
      decision,
      reasonText,
    }: {
      findingId: string;
      decision: "accept" | "dismiss" | "false_positive";
      reasonText: string;
    }) => api.decideFinding(findingId, decision, reasonText),
    onSuccess: () => {
      setError(null);
      setDecisionDialog(null);
      setReason("");
      queryClient.invalidateQueries({ queryKey: ["findings", reviewId] });
      queryClient.invalidateQueries({ queryKey: ["findings-all", reviewId] });
      queryClient.invalidateQueries({ queryKey: ["review", reviewId] });
      queryClient.invalidateQueries({ queryKey: ["analytics"] });
    },
    onError: (err) => setError(err),
  });

  function updateFilter(key: keyof typeof filters, value: string) {
    setFilters((previous) => ({ ...previous, [key]: value }));
  }

  if (findingsQuery.isLoading) {
    return (
      <Card className="space-y-3 p-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-32" />
        <Skeleton className="h-32" />
      </Card>
    );
  }
  if (findingsQuery.isError || !findingsQuery.data) {
    return (
      <ErrorBanner
        title="Could not load findings"
        error={findingsQuery.error}
        onRetry={() => findingsQuery.refetch()}
      />
    );
  }
  const data = findingsQuery.data;
  const findings = data.items;

  return (
    <Card>
      <div className="border-b border-slate-200 px-5 py-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-950">Findings</h2>
            <p className="mt-1 text-sm text-slate-600">
              {data.total} finding(s) matching filters. Evidence is redacted and validated against the
              reviewed snapshot.
            </p>
          </div>
          <div className="flex flex-wrap gap-1 text-xs text-slate-600">
            {Object.entries(data.summary)
              .filter(([key]) => !key.startsWith("status:"))
              .map(([severity, count]) => (
                <Badge key={severity}>
                  {severity}: {count}
                </Badge>
              ))}
          </div>
        </div>
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <label htmlFor="filter-severity" className="mb-1 block text-xs font-medium text-slate-600">
              Severity filter
            </label>
            <Select
              id="filter-severity"
              value={filters.severity}
              onChange={(event) => updateFilter("severity", event.target.value)}
            >
              <option value="">All severities</option>
              {SEVERITIES.map((severity) => (
                <option key={severity} value={severity}>
                  {severity}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label htmlFor="filter-category" className="mb-1 block text-xs font-medium text-slate-600">
              Category filter
            </label>
            <Select
              id="filter-category"
              value={filters.category}
              onChange={(event) => updateFilter("category", event.target.value)}
            >
              <option value="">All categories</option>
              {CATEGORIES.map((category) => (
                <option key={category} value={category}>
                  {category}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label htmlFor="filter-source" className="mb-1 block text-xs font-medium text-slate-600">
              Source filter
            </label>
            <Select
              id="filter-source"
              value={filters.source}
              onChange={(event) => updateFilter("source", event.target.value)}
            >
              <option value="">All sources</option>
              {sources.map((source) => (
                <option key={source} value={source}>
                  {source}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label htmlFor="filter-confidence" className="mb-1 block text-xs font-medium text-slate-600">
              Confidence filter
            </label>
            <Select
              id="filter-confidence"
              value={filters.confidence}
              onChange={(event) => updateFilter("confidence", event.target.value)}
            >
              <option value="">All confidence</option>
              {CONFIDENCES.map((confidence) => (
                <option key={confidence} value={confidence}>
                  {confidence}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label htmlFor="filter-status" className="mb-1 block text-xs font-medium text-slate-600">
              Status filter
            </label>
            <Select
              id="filter-status"
              value={filters.status}
              onChange={(event) => updateFilter("status", event.target.value)}
            >
              <option value="">All statuses</option>
              {STATUSES.map((status) => (
                <option key={status} value={status}>
                  {status}
                </option>
              ))}
            </Select>
          </div>
        </div>
      </div>

      {error ? (
        <div className="p-4">
          <ErrorBanner error={error} onRetry={() => setError(null)} />
        </div>
      ) : null}

      {findings.length === 0 ? (
        <EmptyState
          title="No findings match the current filters"
          description="Adjust filters or inspect scanner diagnostics above."
        />
      ) : (
        <ul className="divide-y divide-slate-100">
          {findings.map((finding) => (
            <li key={finding.id} className="p-5" data-finding-id={finding.id}>
              <article className="space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <SeverityBadge severity={finding.severity} />
                      <Badge>{finding.category}</Badge>
                      <Badge>{finding.confidence} confidence</Badge>
                      {finding.status !== "draft" ? (
                        <Badge
                          tone={
                            finding.status === "accepted"
                              ? "bg-emerald-100 text-emerald-900 border-emerald-300"
                              : "bg-slate-200 text-slate-800 border-slate-300"
                          }
                        >
                          {finding.status === "accepted"
                            ? "Confirmed by reviewer"
                            : finding.status.replace("_", " ")}
                        </Badge>
                      ) : null}
                      {finding.is_contextual ? (
                        <Badge tone="bg-slate-100 text-slate-600 border-slate-300">contextual</Badge>
                      ) : finding.anchorable ? (
                        <Badge tone="bg-sky-100 text-sky-900 border-sky-300">inline-anchorable</Badge>
                      ) : null}
                    </div>
                    <h3 className="text-sm font-semibold text-slate-950">{finding.title}</h3>
                    <p className="text-xs text-slate-600">
                      <span className="font-mono">{finding.path}</span>:{finding.start_line}
                      {finding.end_line !== finding.start_line ? `-${finding.end_line}` : ""} ·{" "}
                      {finding.side} · rule <code>{finding.rule_id}</code>
                      {finding.symbol ? (
                        <>
                          {" "}
                          · symbol <code>{finding.symbol}</code>
                        </>
                      ) : null}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => onLocate(finding)}
                    >
                      <Crosshair aria-hidden="true" className="size-3.5" />
                      Locate in diff
                    </Button>
                  </div>
                </div>
                <p className="text-sm text-slate-800">{finding.message}</p>
                <div>
                  <p className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">
                    Redacted evidence
                  </p>
                  <pre className="overflow-x-auto whitespace-pre-wrap break-words rounded-md border border-slate-200 bg-slate-50 p-3 text-xs text-slate-900">
                    {finding.evidence}
                  </pre>
                </div>
                {finding.suggestion ? (
                  <p className="text-sm text-slate-700">
                    <span className="font-medium">Suggestion:</span> {finding.suggestion}
                  </p>
                ) : null}
                <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
                  <span>Sources:</span>
                  {(finding.sources.length > 0 ? finding.sources : [finding.source]).map((source) => (
                    <Badge key={source}>{source}</Badge>
                  ))}
                  <span>Digest: <code>{finding.evidence_digest.slice(0, 12)}…</code></span>
                </div>
                {canReview ? (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={decisionMutation.isPending}
                      onClick={() =>
                        decisionMutation.mutate({
                          findingId: finding.id,
                          decision: "accept",
                          reasonText: "Confirmed by reviewer",
                        })
                      }
                    >
                      <Check aria-hidden="true" className="size-3.5" />
                      Accept finding
                    </Button>
                    <Button
                      size="sm"
                      variant="subtle"
                      disabled={decisionMutation.isPending}
                      onClick={() => {
                        setReason("");
                        setDecisionDialog({ finding, decision: "dismiss" });
                      }}
                    >
                      <X aria-hidden="true" className="size-3.5" />
                      Dismiss finding
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={decisionMutation.isPending}
                      onClick={() => {
                        setReason("");
                        setDecisionDialog({ finding, decision: "false_positive" });
                      }}
                    >
                      <Flag aria-hidden="true" className="size-3.5" />
                      Mark false positive
                    </Button>
                  </div>
                ) : null}
              </article>
            </li>
          ))}
        </ul>
      )}

      <Modal
        open={decisionDialog !== null}
        onClose={() => setDecisionDialog(null)}
        title={
          decisionDialog?.decision === "false_positive"
            ? "Mark finding as false positive"
            : "Dismiss finding"
        }
        footer={
          <>
            <Button variant="secondary" onClick={() => setDecisionDialog(null)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={decisionMutation.isPending}
              disabled={reason.trim().length < 3}
              onClick={() => {
                if (!decisionDialog) return;
                decisionMutation.mutate({
                  findingId: decisionDialog.finding.id,
                  decision: decisionDialog.decision,
                  reasonText: reason.trim(),
                });
              }}
            >
              Save decision
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <p className="text-sm text-slate-700">
            {decisionDialog?.finding.title} — <code>{decisionDialog?.finding.path}</code>:
            {decisionDialog?.finding.start_line}
          </p>
          <Field label="Reason (required)" htmlFor="decision-reason">
            <Textarea
              id="decision-reason"
              rows={3}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="Explain why this finding is dismissed or a false positive."
            />
          </Field>
        </div>
      </Modal>
    </Card>
  );
}
