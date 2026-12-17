"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, AlertTriangle, CheckCircle2, Clock, GitPullRequest } from "lucide-react";
import Link from "next/link";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { GateBadge, ReviewStatusBadge } from "@/components/Badges";
import {
  Card,
  CardHeader,
  EmptyState,
  ErrorBanner,
  Skeleton,
} from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate, formatDuration, shortSha } from "@/lib/format";

const SEVERITY_COLORS: Record<string, string> = {
  critical: "#7f1d1d",
  high: "#dc2626",
  medium: "#d97706",
  low: "#0284c7",
  info: "#64748b",
};

const GATE_COLORS: Record<string, string> = {
  pass: "#059669",
  fail: "#dc2626",
  inconclusive: "#d97706",
};

export default function OverviewPage() {
  const analyticsQuery = useQuery({
    queryKey: ["analytics"],
    queryFn: api.getAnalytics,
    refetchInterval: 10_000,
  });

  if (analyticsQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-56" />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, index) => (
            <Skeleton key={index} className="h-28" />
          ))}
        </div>
        <Skeleton className="h-72" />
      </div>
    );
  }
  if (analyticsQuery.isError || !analyticsQuery.data) {
    return (
      <ErrorBanner
        title="Could not load overview"
        error={analyticsQuery.error}
        onRetry={() => analyticsQuery.refetch()}
      />
    );
  }
  const data = analyticsQuery.data;
  const severityData = Object.entries(data.findings_by_severity).map(([severity, count]) => ({
    severity: severity.charAt(0).toUpperCase() + severity.slice(1),
    rawSeverity: severity,
    count,
  }));
  const gateData = Object.entries(data.gate_states).map(([state, count]) => ({
    state: state.charAt(0).toUpperCase() + state.slice(1),
    rawState: state,
    count,
  }));
  const hasReviews = data.totals.reviews > 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-950">Workspace overview</h1>
          <p className="mt-1 text-sm text-slate-600">
            All metrics are computed from stored review runs, findings and scanner results.
          </p>
        </div>
        <p className="text-xs text-slate-500">Updated {formatDate(data.generated_at)}</p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Reviews"
          value={data.totals.reviews}
          detail={`${data.totals.active_reviews} active · ${data.totals.failed_reviews} failed`}
          icon={GitPullRequest}
        />
        <StatCard
          label="Open findings"
          value={data.totals.open_findings}
          detail={`${data.totals.completed_reviews} completed · ${data.totals.partial_reviews} partial`}
          icon={AlertTriangle}
        />
        <StatCard
          label="Median duration"
          value={formatDuration(data.review_duration_ms.p50)}
          detail={`p95 ${formatDuration(data.review_duration_ms.p95)} · ${data.review_duration_ms.count} measured`}
          icon={Clock}
        />
        <StatCard
          label="Published reviews"
          value={data.totals.published_publications}
          detail={`${data.totals.publications} publication record(s)`}
          icon={CheckCircle2}
        />
      </div>

      {!hasReviews ? (
        <Card>
          <EmptyState
            title="No review runs yet"
            description="Seed the local demo and run a fixture review to populate real scanner findings and quality-gate results."
            action={
              <Link
                href="/repositories"
                className="inline-flex h-10 items-center rounded-md bg-slate-900 px-4 text-sm font-medium text-white hover:bg-slate-700"
              >
                Open repositories
              </Link>
            }
          />
        </Card>
      ) : (
        <>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader
                title="Open findings by severity"
                description="Excludes dismissed and false-positive findings."
              />
              <div className="h-64 p-4">
                {severityData.length === 0 ? (
                  <p className="text-sm text-slate-600">No open findings in stored results.</p>
                ) : (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={severityData} margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="severity" fontSize={12} />
                      <YAxis allowDecimals={false} fontSize={12} />
                      <Tooltip />
                      <Bar dataKey="count" name="Findings" radius={[4, 4, 0, 0]}>
                        {severityData.map((entry) => (
                          <Cell
                            key={entry.rawSeverity}
                            fill={SEVERITY_COLORS[entry.rawSeverity] ?? "#64748b"}
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </div>
            </Card>
            <Card>
              <CardHeader
                title="Quality gate outcomes"
                description="Deterministic gate results recorded per review run."
              />
              <div className="h-64 p-4">
                {gateData.length === 0 ? (
                  <p className="text-sm text-slate-600">No evaluated gate states yet.</p>
                ) : (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={gateData} margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="state" fontSize={12} />
                      <YAxis allowDecimals={false} fontSize={12} />
                      <Tooltip />
                      <Bar dataKey="count" name="Runs" radius={[4, 4, 0, 0]}>
                        {gateData.map((entry) => (
                          <Cell
                            key={entry.rawState}
                            fill={GATE_COLORS[entry.rawState] ?? "#64748b"}
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </div>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader
                title="Recent reviews"
                description="Latest review runs with stored gate state and finding counts."
              />
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="px-4 py-2 font-medium">Repository / PR</th>
                      <th className="px-4 py-2 font-medium">Head</th>
                      <th className="px-4 py-2 font-medium">Status</th>
                      <th className="px-4 py-2 font-medium">Gate</th>
                      <th className="px-4 py-2 font-medium">Findings</th>
                      <th className="px-4 py-2 font-medium">Created</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.recent_reviews.map((review) => (
                      <tr key={String(review.id)} className="hover:bg-slate-50">
                        <td className="px-4 py-2.5">
                          <Link
                            href={`/reviews/${String(review.id)}`}
                            className="font-medium text-slate-900 underline-offset-2 hover:underline"
                          >
                            {String(review.repository_slug)}#{String(review.pull_request_number)}
                          </Link>
                          <p className="text-xs text-slate-500">
                            {String(review.pull_request_title ?? "")}
                          </p>
                        </td>
                        <td className="px-4 py-2.5 font-mono text-xs text-slate-600">
                          {shortSha(String(review.head_sha))}
                        </td>
                        <td className="px-4 py-2.5">
                          <ReviewStatusBadge status={String(review.status)} />
                        </td>
                        <td className="px-4 py-2.5">
                          <GateBadge state={review.gate_state as string | null} />
                        </td>
                        <td className="px-4 py-2.5">{String(review.findings ?? 0)}</td>
                        <td className="px-4 py-2.5 text-xs text-slate-600">
                          {formatDate(String(review.created_at))}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>

            <div className="space-y-4">
              <Card>
                <CardHeader title="Scanner availability" description="Latest recorded run per adapter." />
                <div className="space-y-2 p-4">
                  {data.scanner_availability.length === 0 ? (
                    <p className="text-sm text-slate-600">No scanner runs recorded yet.</p>
                  ) : (
                    data.scanner_availability.map((scanner) => (
                      <div
                        key={scanner.adapter}
                        className="flex items-center justify-between gap-2 text-sm"
                      >
                        <div>
                          <p className="font-medium text-slate-900">{scanner.adapter}</p>
                          <p className="text-xs text-slate-500">{scanner.adapter_version}</p>
                        </div>
                        <span className="text-xs font-medium text-slate-700">{scanner.status}</span>
                      </div>
                    ))
                  )}
                </div>
              </Card>
              <Card>
                <CardHeader title="LLM availability" description="Optional enrichment status from stored agent runs." />
                <div className="space-y-2 p-4 text-sm">
                  <p className="font-medium text-slate-900">
                    {data.llm_availability.configured_provider} ·{" "}
                    {data.llm_availability.configured_model}
                  </p>
                  <p className="text-slate-600">Status: {data.llm_availability.status}</p>
                  <p className="text-xs text-slate-500">
                    AI suggestions never block gates by default and never publish without explicit
                    human approval.
                  </p>
                </div>
              </Card>
              <Card>
                <CardHeader title="Analysis coverage" />
                <dl className="grid grid-cols-2 gap-3 p-4 text-sm">
                  <div>
                    <dt className="text-xs text-slate-500">Changed files</dt>
                    <dd className="font-semibold">{data.coverage.files_changed_total}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Scanned files</dt>
                    <dd className="font-semibold">{data.coverage.files_scanned_total}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Excluded files</dt>
                    <dd className="font-semibold">{data.coverage.excluded_files_total}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Rejected candidates</dt>
                    <dd className="font-semibold">{data.coverage.rejected_candidates_total}</dd>
                  </div>
                </dl>
                {Object.keys(data.coverage.failure_breakdown).length > 0 ? (
                  <div className="border-t border-slate-200 p-4 text-xs text-slate-600">
                    <p className="mb-1 font-medium text-slate-800">Failure breakdown</p>
                    {Object.entries(data.coverage.failure_breakdown).map(([code, count]) => (
                      <p key={code}>
                        {code}: {count}
                      </p>
                    ))}
                  </div>
                ) : null}
              </Card>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function StatCard({
  label,
  value,
  detail,
  icon: Icon,
}: {
  label: string;
  value: string | number;
  detail: string;
  icon: typeof Activity;
}) {
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
          <p className="mt-1 text-2xl font-semibold text-slate-950">{value}</p>
          <p className="mt-1 text-xs text-slate-600">{detail}</p>
        </div>
        <Icon aria-hidden="true" className="size-5 text-slate-400" />
      </div>
    </Card>
  );
}
