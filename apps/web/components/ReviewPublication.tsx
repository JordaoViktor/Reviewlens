"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, Send } from "lucide-react";
import { useMemo, useState } from "react";

import { SeverityBadge } from "@/components/Badges";
import { StatusBadge } from "@/components/Badges";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorBanner,
  Modal,
  Skeleton,
} from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate, shortSha } from "@/lib/format";
import type { PublicationPreview, ReviewRun } from "@/lib/schemas";

export function ReviewPublication({
  review,
  canPublish,
  demoMode,
}: {
  review: ReviewRun;
  canPublish: boolean;
  demoMode: boolean;
}) {
  const queryClient = useQueryClient();
  const [selectedOverride, setSelectedOverride] = useState<string[] | null>(null);
  const [preview, setPreview] = useState<PublicationPreview | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [confirmError, setConfirmError] = useState<unknown>(null);
  const [publishMessage, setPublishMessage] = useState<string | null>(null);

  const terminal = ["completed", "partial"].includes(review.status);

  const findingsQuery = useQuery({
    queryKey: ["findings-all", review.id],
    queryFn: () => api.getFindings(review.id, { limit: 100, sort: "severity", order: "desc" }),
    enabled: terminal,
  });

  const publicationsQuery = useQuery({
    queryKey: ["publications", review.id],
    queryFn: () => api.getPublications(review.id),
    enabled: true,
    refetchInterval: 5000,
  });

  const publishable = useMemo(
    () =>
      (findingsQuery.data?.items ?? []).filter(
        (finding) => !["dismissed", "false_positive"].includes(finding.status),
      ),
    [findingsQuery.data],
  );

  const publishableFingerprints = useMemo(
    () => publishable.map((finding) => finding.fingerprint),
    [publishable],
  );
  const selected = useMemo(() => {
    const publishableSet = new Set(publishableFingerprints);
    return (selectedOverride ?? publishableFingerprints).filter((item) => publishableSet.has(item));
  }, [selectedOverride, publishableFingerprints]);

  const previewMutation = useMutation({
    mutationFn: () => api.previewPublication(review.id, selected),
    onSuccess: (result) => {
      setPreview(result);
      setError(null);
      setConfirmError(null);
      setPublishMessage(null);
    },
    onError: (err) => setError(err),
  });

  const publishMutation = useMutation({
    mutationFn: (token: string) => api.publishReview(review.id, token),
    onSuccess: (publication) => {
      queryClient.invalidateQueries({ queryKey: ["publications", review.id] });
      setPreview(null);
      setPublishMessage(`Publication ${publication.id} queued with state ${publication.state}.`);
      setConfirmError(null);
    },
    onError: (err) => setConfirmError(err),
  });

  function toggleFingerprint(fingerprint: string, checked: boolean) {
    setSelectedOverride((previous) => {
      const base = previous ?? publishableFingerprints;
      return checked
        ? [...new Set([...base, fingerprint])]
        : base.filter((item) => item !== fingerprint);
    });
  }

  if (findingsQuery.isLoading) {
    return (
      <Card className="p-4">
        <Skeleton className="h-24" />
      </Card>
    );
  }
  if (findingsQuery.isError) {
    return (
      <ErrorBanner
        title="Could not load publication findings"
        error={findingsQuery.error}
        onRetry={() => findingsQuery.refetch()}
      />
    );
  }

  const publications = publicationsQuery.data?.items ?? [];
  const blockedReason = demoMode
    ? "Publishing is disabled in demo mode. No GitHub requests are made."
    : !canPublish
      ? "Your role cannot publish reviews."
      : null;

  return (
    <Card>
      <CardHeader
        title="Human-approved publication"
        description="Preview the exact redacted comments and target commit before explicitly confirming. Only COMMENT reviews are supported; nothing is approved or merged."
      />
      <div className="space-y-4 p-5">
        {error ? <ErrorBanner error={error} onRetry={() => setError(null)} /> : null}
        {publishMessage ? (
          <div role="status" className="rounded-md border border-emerald-300 bg-emerald-50 px-3 py-2 text-sm text-emerald-900">
            {publishMessage}
          </div>
        ) : null}
        {!terminal ? (
          <p className="text-sm text-slate-600">Publication is available after the review completes.</p>
        ) : publishable.length === 0 ? (
          <EmptyState
            title="No publishable findings"
            description="All findings are dismissed or marked as false positives."
          />
        ) : (
          <>
            <div>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-slate-900">
                  Select findings to publish ({selected.length} of {publishable.length})
                </h3>
                <div className="flex gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => setSelectedOverride(publishableFingerprints)}
                  >
                    Select all
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setSelectedOverride([])}>
                    Clear
                  </Button>
                </div>
              </div>
              <ul className="max-h-64 divide-y divide-slate-100 overflow-y-auto rounded-md border border-slate-200">
                {publishable.map((finding) => (
                  <li key={finding.id} className="flex items-start gap-2 p-2.5 text-sm">
                    <input
                      id={`publish-${finding.fingerprint}`}
                      type="checkbox"
                      className="mt-1 size-4"
                      checked={selected.includes(finding.fingerprint)}
                      onChange={(event) => toggleFingerprint(finding.fingerprint, event.target.checked)}
                    />
                    <label htmlFor={`publish-${finding.fingerprint}`} className="min-w-0 flex-1 cursor-pointer">
                      <span className="flex flex-wrap items-center gap-2">
                        <SeverityBadge severity={finding.severity} />
                        <span className="font-medium text-slate-900">{finding.title}</span>
                        {finding.is_contextual ? <Badge>summary only</Badge> : null}
                      </span>
                      <span className="mt-0.5 block text-xs text-slate-600">
                        <span className="font-mono">{finding.path}</span>:{finding.start_line} ·{" "}
                        {finding.rule_id}
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </div>
            {blockedReason ? (
              <p className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950">
                {blockedReason}
              </p>
            ) : null}
            <Button
              onClick={() => previewMutation.mutate()}
              loading={previewMutation.isPending}
              disabled={selected.length === 0}
            >
              <Eye aria-hidden="true" className="size-4" />
              Preview publication
            </Button>
          </>
        )}

        <div className="border-t border-slate-200 pt-4">
          <h3 className="mb-2 text-sm font-semibold text-slate-900">Publication history</h3>
          {publicationsQuery.isLoading ? (
            <Skeleton className="h-16" />
          ) : publicationsQuery.isError ? (
            <ErrorBanner error={publicationsQuery.error} onRetry={() => publicationsQuery.refetch()} />
          ) : publications.length === 0 ? (
            <p className="text-sm text-slate-600">No publication records for this run.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                  <tr>
                    <th className="py-2 pr-4 font-medium">State</th>
                    <th className="py-2 pr-4 font-medium">Head</th>
                    <th className="py-2 pr-4 font-medium">Selected</th>
                    <th className="py-2 pr-4 font-medium">Attempts</th>
                    <th className="py-2 pr-4 font-medium">Remote</th>
                    <th className="py-2 font-medium">Updated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {publications.map((publication) => (
                    <tr key={publication.id}>
                      <td className="py-2 pr-4">
                        <StatusBadge status={publication.state} />
                        {publication.error_code ? (
                          <p className="mt-1 text-xs text-red-800">
                            {publication.error_code}: {publication.error_message}
                          </p>
                        ) : null}
                      </td>
                      <td className="py-2 pr-4 font-mono text-xs">{shortSha(publication.head_sha)}</td>
                      <td className="py-2 pr-4">{publication.selected_fingerprints.length}</td>
                      <td className="py-2 pr-4">{publication.attempts}</td>
                      <td className="py-2 pr-4 text-xs">
                        {publication.remote_url && publication.remote_url.startsWith("https://") ? (
                          <a
                            href={publication.remote_url}
                            target="_blank"
                            rel="noreferrer noopener"
                            className="underline underline-offset-2"
                          >
                            Review {publication.remote_review_id}
                          </a>
                        ) : (
                          publication.remote_review_id ?? "—"
                        )}
                      </td>
                      <td className="py-2 text-xs text-slate-600">{formatDate(publication.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      <Modal
        open={preview !== null}
        onClose={() => setPreview(null)}
        title="Publication preview"
        wide
        footer={
          <>
            <Button variant="secondary" onClick={() => setPreview(null)}>
              Cancel
            </Button>
            <Button
              onClick={() => {
                if (preview) publishMutation.mutate(preview.preview_token);
              }}
              loading={publishMutation.isPending}
              disabled={!preview || preview.demonstration_blocked || !canPublish}
            >
              <Send aria-hidden="true" className="size-4" />
              Confirm publish (COMMENT review)
            </Button>
          </>
        }
      >
        {preview ? (
          <div className="space-y-4 text-sm">
            {confirmError ? <ErrorBanner title="Publish failed" error={confirmError} /> : null}
            {preview.demonstration_blocked ? (
              <div role="note" className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-amber-950">
                Demonstration blocked: publishing is disabled in the current configuration
                {demoMode ? " (demo mode)." : " (publishing disabled)."} This preview shows the exact
                payload that would be published after explicit confirmation in an authorized GitHub
                deployment.
              </div>
            ) : (
              <div role="note" className="rounded-md border border-sky-300 bg-sky-50 px-3 py-2 text-sky-950">
                Confirming publishes a COMMENT review to {preview.destination} against commit{" "}
                <code>{preview.head_sha}</code>. This cannot be undone.
              </div>
            )}
            <dl className="grid gap-3 sm:grid-cols-3">
              <div>
                <dt className="text-xs text-slate-500">Destination</dt>
                <dd className="font-medium">{preview.destination}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Target commit</dt>
                <dd className="font-mono text-xs">{preview.head_sha}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Selected findings</dt>
                <dd className="font-medium">
                  {preview.selected_count} ({preview.inline_count} inline, {preview.summary_count} in
                  summary)
                </dd>
              </div>
            </dl>
            {preview.warnings.map((warning) => (
              <p key={warning} className="text-xs text-amber-900">
                Warning: {warning}
              </p>
            ))}
            <div>
              <h4 className="mb-2 text-sm font-semibold text-slate-900">
                Inline comments ({preview.inline_comments.length})
              </h4>
              <div className="space-y-2">
                {preview.inline_comments.map((comment) => (
                  <div key={`${comment.fingerprint}-${comment.path}-${comment.line}`} className="rounded-md border border-slate-200 p-3">
                    <p className="text-xs font-medium text-slate-700">
                      {comment.path}:{comment.line} ({comment.side})
                    </p>
                    <pre className="mt-2 whitespace-pre-wrap break-words bg-slate-50 p-2 text-xs text-slate-900">
                      {comment.body}
                    </pre>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <h4 className="mb-2 text-sm font-semibold text-slate-900">Review summary body</h4>
              <pre className="whitespace-pre-wrap break-words rounded-md border border-slate-200 bg-slate-50 p-3 text-xs text-slate-900">
                {preview.summary_body}
              </pre>
            </div>
          </div>
        ) : null}
      </Modal>
    </Card>
  );
}
