"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Play, RotateCcw, Square } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useMemo, useState } from "react";

import { GateBadge, ReviewStatusBadge, StatusBadge } from "@/components/Badges";
import { DiffViewer } from "@/components/DiffViewer";
import { ReviewFindings } from "@/components/ReviewFindings";
import { ReviewPublication } from "@/components/ReviewPublication";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorBanner,
  Skeleton,
} from "@/components/ui";
import { api } from "@/lib/api";
import { activeRunStatus, formatDate, formatDuration, shortSha } from "@/lib/format";
import { useMe } from "@/lib/hooks";
import type { Finding } from "@/lib/schemas";

const STAGE_PROGRESS: Record<string, number> = {
  queued: 5,
  fetching: 20,
  scanning: 45,
  ai_review: 70,
  validating: 90,
  completed: 100,
  partial: 100,
};

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export default function ReviewDetailPage() {
  const params = useParams<{ id: string }>();
  const reviewId = params.id;
  const router = useRouter();
  const queryClient = useQueryClient();
  const meQuery = useMe();
  const [selectedFileId, setSelectedFileId] = useState<string>("");
  const [sideBySide, setSideBySide] = useState(true);
  const [highlightLine, setHighlightLine] = useState<number | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);

  const reviewQuery = useQuery({
    queryKey: ["review", reviewId],
    queryFn: () => api.getReview(reviewId),
    refetchInterval: (query) =>
      query.state.data && activeRunStatus(query.state.data.status) ? 1500 : false,
  });
  const review = reviewQuery.data;
  const terminal = Boolean(review && !activeRunStatus(review.status));

  const filesQuery = useQuery({
    queryKey: ["review-files", reviewId],
    queryFn: () => api.getReviewFiles(reviewId, 1, 100),
    enabled: terminal,
  });
  const files = filesQuery.data?.items ?? [];
  const activeFileId = files.some((file) => file.file_id === selectedFileId)
    ? selectedFileId
    : (files[0]?.file_id ?? "");

  const fileDetailQuery = useQuery({
    queryKey: ["review-file", reviewId, activeFileId],
    queryFn: () => api.getReviewFileDetail(reviewId, activeFileId),
    enabled: Boolean(activeFileId) && terminal,
  });

  const allFindingsQuery = useQuery({
    queryKey: ["findings-all", reviewId],
    queryFn: () => api.getFindings(reviewId, { limit: 100, sort: "severity", order: "desc" }),
    enabled: terminal,
  });

  const sources = useMemo(() => {
    const found = new Set<string>();
    for (const finding of allFindingsQuery.data?.items ?? []) {
      for (const source of finding.sources.length > 0 ? finding.sources : [finding.source]) {
        found.add(source);
      }
    }
    return [...found].sort();
  }, [allFindingsQuery.data]);

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelReview(reviewId),
    onSuccess: () => {
      setActionError(null);
      queryClient.invalidateQueries({ queryKey: ["review", reviewId] });
    },
    onError: (err) => setActionError(err),
  });

  const rerunMutation = useMutation({
    mutationFn: () => api.requestReview(review?.pull_request.id ?? "", true),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ["pull-requests"] });
      router.push(`/reviews/${result.review_run_id}`);
    },
    onError: (err) => setActionError(err),
  });

  function locateFinding(finding: Finding) {
    const match = files.find(
      (file) =>
        file.path === finding.path ||
        file.new_path === finding.path ||
        file.old_path === finding.path,
    );
    if (match) {
      setSelectedFileId(match.file_id);
      setHighlightLine(finding.start_line);
    }
  }

  if (reviewQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-28" />
        <Skeleton className="h-72" />
        <Skeleton className="h-48" />
      </div>
    );
  }
  if (reviewQuery.isError || !review) {
    return (
      <ErrorBanner
        title="Could not load review"
        error={reviewQuery.error}
        onRetry={() => reviewQuery.refetch()}
      />
    );
  }

  const coverage = record(review.coverage);
  const progress = record(review.progress);
  const stage = String(progress.stage ?? review.status);
  const progressValue = STAGE_PROGRESS[stage] ?? (terminal ? 100 : 10);
  const partialReasons = Array.isArray(coverage.partial_reasons)
    ? (coverage.partial_reasons as string[])
    : [];
  const analysisPartialReasons = Array.isArray(coverage.analysis_partial_reasons)
    ? (coverage.analysis_partial_reasons as string[])
    : [];
  const excludedReasons = Array.isArray(coverage.excluded_reasons)
    ? (coverage.excluded_reasons as { path: string; reason: string }[])
    : [];
  const canReview = Boolean(meQuery.data?.capabilities.can_review);
  const canPublish = Boolean(meQuery.data?.capabilities.can_publish);
  const demoMode = Boolean(meQuery.data?.demo_mode);

  return (
    <div className="space-y-5">
      <Card className="p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Link href="/repositories" className="text-slate-600 underline-offset-2 hover:underline">
                Repositories
              </Link>
              <span className="text-slate-400">/</span>
              <Link
                href={`/repositories/${review.repository_id}/pull-requests`}
                className="text-slate-600 underline-offset-2 hover:underline"
              >
                {review.repository.slug}
              </Link>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-semibold text-slate-950">
                {review.repository.slug}#{review.pull_request.number} — {review.pull_request.title}
              </h1>
              <ReviewStatusBadge status={review.status} />
              <GateBadge state={review.gate_state} />
              <Badge>Attempt {review.attempt}</Badge>
              <Badge>Source: {review.source}</Badge>
            </div>
            <dl className="grid gap-x-6 gap-y-1 text-xs text-slate-600 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="inline text-slate-500">Head SHA: </dt>
                <dd className="inline font-mono" title={review.head_sha}>
                  {shortSha(review.head_sha)}
                </dd>
              </div>
              <div>
                <dt className="inline text-slate-500">Base SHA: </dt>
                <dd className="inline font-mono" title={review.base_sha}>
                  {shortSha(review.base_sha)}
                </dd>
              </div>
              <div>
                <dt className="inline text-slate-500">Created: </dt>
                <dd className="inline">{formatDate(review.created_at)}</dd>
              </div>
              <div>
                <dt className="inline text-slate-500">Duration: </dt>
                <dd className="inline">
                  {review.started_at && review.completed_at
                    ? formatDuration(
                        new Date(review.completed_at).getTime() -
                          new Date(review.started_at).getTime(),
                      )
                    : "in progress"}
                </dd>
              </div>
            </dl>
          </div>
          <div className="flex flex-wrap gap-2">
            {activeRunStatus(review.status) && canReview ? (
              <Button
                variant="danger"
                onClick={() => cancelMutation.mutate()}
                loading={cancelMutation.isPending}
              >
                <Square aria-hidden="true" className="size-4" />
                Cancel review
              </Button>
            ) : null}
            {terminal && canReview ? (
              <Button
                variant="secondary"
                onClick={() => rerunMutation.mutate()}
                loading={rerunMutation.isPending}
              >
                <RotateCcw aria-hidden="true" className="size-4" />
                Request new run
              </Button>
            ) : null}
          </div>
        </div>

        {review.is_stale ? (
          <div
            role="alert"
            className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950"
          >
            <span className="flex items-center gap-2">
              <AlertTriangle aria-hidden="true" className="size-4" />
              Stale review: the pull request head changed after this run. Publishing is refused until a
              fresh review is completed.
            </span>
            {canReview ? (
              <Button size="sm" variant="secondary" onClick={() => rerunMutation.mutate()}>
                <Play aria-hidden="true" className="size-3.5" />
                Run fresh review
              </Button>
            ) : null}
          </div>
        ) : null}

        {actionError ? (
          <div className="mt-4">
            <ErrorBanner error={actionError} onRetry={() => setActionError(null)} />
          </div>
        ) : null}

        {review.error_code ? (
          <div role="alert" className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-900">
            <p className="font-medium">
              {review.status === "failed" ? "Review failed" : "Review diagnostic"}: {review.error_code}
            </p>
            {review.error_message ? <p className="mt-1">{review.error_message}</p> : null}
          </div>
        ) : null}

        <div className="mt-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <span className="font-medium text-slate-800">
              {activeRunStatus(review.status) ? `Running stage: ${stage}` : `Stage: ${stage}`}
            </span>
            {review.summary ? <span className="text-slate-700">{review.summary}</span> : null}
          </div>
          <div
            role="progressbar"
            aria-label="Review progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={progressValue}
            className="h-2 overflow-hidden rounded-full bg-slate-200"
          >
            <div
              className="h-full rounded-full bg-slate-900 transition-all"
              style={{ width: `${progressValue}%` }}
            />
          </div>
          {partialReasons.length > 0 || analysisPartialReasons.length > 0 ? (
            <div className="flex flex-wrap gap-2 pt-1">
              {[...partialReasons, ...analysisPartialReasons].map((reason) => (
                <Badge key={reason} tone="bg-amber-100 text-amber-900 border-amber-300">
                  partial: {reason}
                </Badge>
              ))}
            </div>
          ) : null}
          {excludedReasons.length > 0 ? (
            <p className="text-xs text-slate-600">
              Excluded/skipped files:{" "}
              {excludedReasons
                .slice(0, 6)
                .map((entry) => `${entry.path} (${entry.reason})`)
                .join(", ")}
              {excludedReasons.length > 6 ? `, +${excludedReasons.length - 6} more` : ""}
            </p>
          ) : null}
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Changed files and diff"
          description="Read-only Monaco diff with accessible unified hunks and finding anchors."
          actions={
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={sideBySide}
                onChange={(event) => setSideBySide(event.target.checked)}
              />
              Side-by-side view
            </label>
          }
        />
        {!terminal ? (
          <EmptyState
            title="Review is still running"
            description="Files and findings appear after the snapshot is fetched and analysis completes. Progress is polled from durable database state."
          />
        ) : filesQuery.isLoading ? (
          <div className="p-5">
            <Skeleton className="h-64" />
          </div>
        ) : filesQuery.isError ? (
          <div className="p-5">
            <ErrorBanner error={filesQuery.error} onRetry={() => filesQuery.refetch()} />
          </div>
        ) : files.length === 0 ? (
          <EmptyState title="No diff files" description="The review snapshot contains no changed files." />
        ) : (
          <div className="grid gap-0 lg:grid-cols-[280px_1fr]">
            <div className="border-b border-slate-200 p-3 lg:border-r lg:border-b-0">
              <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-500">
                Files ({files.length})
              </p>
              <ul className="space-y-1">
                {files.map((file) => (
                  <li key={file.file_id}>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFileId(file.file_id);
                        setHighlightLine(null);
                      }}
                      aria-current={activeFileId === file.file_id ? "true" : undefined}
                      className={`w-full rounded-md px-2 py-2 text-left text-xs ${
                        activeFileId === file.file_id
                          ? "bg-slate-900 text-white"
                          : "text-slate-800 hover:bg-slate-100"
                      }`}
                    >
                      <span className="block truncate font-mono">{file.path}</span>
                      <span
                        className={`mt-0.5 block ${
                          activeFileId === file.file_id ? "text-slate-300" : "text-slate-500"
                        }`}
                      >
                        {file.status} · +{file.additions} -{file.deletions}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
            <div className="min-w-0 p-4">
              {fileDetailQuery.isLoading ? (
                <Skeleton className="h-80" />
              ) : fileDetailQuery.isError ? (
                <ErrorBanner error={fileDetailQuery.error} onRetry={() => fileDetailQuery.refetch()} />
              ) : fileDetailQuery.data ? (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="font-mono text-sm font-semibold text-slate-900">
                      {fileDetailQuery.data.path}
                    </h3>
                    <Badge>{fileDetailQuery.data.status}</Badge>
                    <Badge>{fileDetailQuery.data.language}</Badge>
                    {fileDetailQuery.data.old_path &&
                    fileDetailQuery.data.old_path !== fileDetailQuery.data.path ? (
                      <Badge>from {fileDetailQuery.data.old_path}</Badge>
                    ) : null}
                  </div>
                  <DiffViewer
                    file={fileDetailQuery.data}
                    sideBySide={sideBySide}
                    highlightLine={highlightLine}
                  />
                </div>
              ) : (
                <EmptyState title="Select a file" />
              )}
            </div>
          </div>
        )}
      </Card>

      {terminal ? (
        <ReviewFindings
          reviewId={reviewId}
          sources={sources}
          canReview={canReview}
          onLocate={locateFinding}
        />
      ) : null}

      <ReviewPublication review={review} canPublish={canPublish} demoMode={demoMode} />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Scanner diagnostics" description="Adapter outcomes are recorded even when a tool is unavailable or fails." />
          <div className="overflow-x-auto">
            {review.scanners.length === 0 ? (
              <EmptyState title="No scanner runs yet" />
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 text-slate-500">
                  <tr>
                    <th className="px-4 py-2 font-medium">Adapter</th>
                    <th className="px-4 py-2 font-medium">Status</th>
                    <th className="px-4 py-2 font-medium">Version</th>
                    <th className="px-4 py-2 font-medium">Findings</th>
                    <th className="px-4 py-2 font-medium">Elapsed</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {review.scanners.map((scanner) => (
                    <tr key={scanner.id}>
                      <td className="px-4 py-2 font-medium text-slate-900">{scanner.adapter}</td>
                      <td className="px-4 py-2">
                        <StatusBadge status={scanner.status} />
                        {scanner.error_code ? (
                          <p className="mt-1 text-red-800">{scanner.error_code}</p>
                        ) : null}
                      </td>
                      <td className="px-4 py-2 text-slate-600">{scanner.adapter_version || "—"}</td>
                      <td className="px-4 py-2">{scanner.finding_count}</td>
                      <td className="px-4 py-2">{formatDuration(scanner.elapsed_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Card>
        <Card>
          <CardHeader title="AI agent diagnostics" description="Optional enrichment with prompt version, model provenance and bounded failures." />
          <div className="overflow-x-auto">
            {review.agents.length === 0 ? (
              <EmptyState title="No AI agent runs" description="AI is disabled or the graph did not run for this review." />
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 text-slate-500">
                  <tr>
                    <th className="px-4 py-2 font-medium">Agent</th>
                    <th className="px-4 py-2 font-medium">Status</th>
                    <th className="px-4 py-2 font-medium">Model</th>
                    <th className="px-4 py-2 font-medium">Prompt</th>
                    <th className="px-4 py-2 font-medium">Candidates</th>
                    <th className="px-4 py-2 font-medium">Tokens in/out</th>
                    <th className="px-4 py-2 font-medium">Errors</th>
                    <th className="px-4 py-2 font-medium">Elapsed</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {review.agents.map((agent) => (
                    <tr key={agent.id}>
                      <td className="px-4 py-2 font-medium text-slate-900">{agent.agent}</td>
                      <td className="px-4 py-2">
                        <StatusBadge status={agent.status} />
                        {agent.error_code ? <p className="mt-1 text-red-800">{agent.error_code}</p> : null}
                      </td>
                      <td className="px-4 py-2 text-slate-600" title={agent.model_digest || undefined}>
                        {agent.model || "—"}
                      </td>
                      <td className="px-4 py-2 text-slate-600" title={agent.prompt_hash || undefined}>
                        {agent.prompt_version || "—"}
                        {agent.prompt_hash ? (
                          <span className="block font-mono text-[10px] text-slate-400">
                            {agent.prompt_hash.slice(0, 12)}…
                          </span>
                        ) : null}
                      </td>
                      <td className="px-4 py-2">{agent.candidate_count}</td>
                      <td className="px-4 py-2">
                        {agent.input_token_estimate}/{agent.output_token_estimate}
                        <span className="block text-[10px] text-slate-400">
                          total {agent.token_estimate}
                        </span>
                      </td>
                      <td className="px-4 py-2">
                        schema {agent.schema_failure_count} · validation {agent.validation_error_count}
                      </td>
                      <td className="px-4 py-2">{formatDuration(agent.elapsed_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader title="Previous runs" description="Historical runs remain accessible after new heads or re-runs." />
        {review.previous_runs.length === 0 ? (
          <EmptyState title="No previous runs" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {review.previous_runs.map((previous) => (
              <li key={previous.id} className="flex flex-wrap items-center justify-between gap-2 px-5 py-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    href={`/reviews/${previous.id}`}
                    className="font-medium underline underline-offset-2"
                  >
                    Attempt {previous.attempt}
                  </Link>
                  <Badge>head {shortSha(previous.head_sha)}</Badge>
                  <ReviewStatusBadge status={previous.status} />
                  <GateBadge state={previous.gate_state} />
                </div>
                <span className="text-xs text-slate-600">
                  {formatDate(previous.created_at)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
