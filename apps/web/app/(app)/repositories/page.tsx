"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, RefreshCw, Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Badge, Button, Card, ErrorBanner, Field, Input, Select, Skeleton, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate, shortSha } from "@/lib/format";
import { useMe } from "@/lib/hooks";

interface UploadedFile {
  path: string;
  content: string;
}

export default function RepositoriesPage() {
  const meQuery = useMe();
  const queryClient = useQueryClient();
  const reposQuery = useQuery({ queryKey: ["repositories"], queryFn: () => api.getRepositories({ limit: 100 }) });
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [importTitle, setImportTitle] = useState("");
  const [importDiff, setImportDiff] = useState("");
  const [importRepoId, setImportRepoId] = useState("");
  const [baseFiles, setBaseFiles] = useState<UploadedFile[]>([]);
  const [headFiles, setHeadFiles] = useState<UploadedFile[]>([]);
  const [importResult, setImportResult] = useState<{
    review_run_id: string;
    warnings: string[];
    changed_files: number;
  } | null>(null);

  const settingsMutation = useMutation({
    mutationFn: ({
      repositoryId,
      patch,
    }: {
      repositoryId: string;
      patch: { enabled?: boolean; auto_review?: boolean; notify_on_complete?: boolean; publish_enabled?: boolean };
    }) => api.patchRepositorySettings(repositoryId, patch),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["repositories"] });
      setError(null);
    },
    onError: (err) => setError(err),
  });

  const syncMutation = useMutation({
    mutationFn: (repositoryId: string) => api.syncRepository(repositoryId),
    onSuccess: (result) => {
      setMessage(`${result.message} (${result.pull_requests_seen} seen, ${result.updated} updated, ${result.skipped} skipped)`);
      queryClient.invalidateQueries({ queryKey: ["repositories"] });
    },
    onError: (err) => setError(err),
  });

  const syncGithubMutation = useMutation({
    mutationFn: () => api.syncGitHubApp(),
    onSuccess: (result) => {
      setMessage(
        `GitHub App sync (${result.mode}): ${result.installations_added} installation(s) added, ` +
          `${result.repositories_added} repository(ies) added, ${result.skipped_not_allowed} skipped by allowlist, ` +
          `${result.skipped_cross_workspace} skipped for workspace ownership.`,
      );
      queryClient.invalidateQueries({ queryKey: ["repositories"] });
      queryClient.invalidateQueries({ queryKey: ["github-status"] });
      setError(null);
    },
    onError: (err) => setError(err),
  });

  const disconnectMutation = useMutation({
    mutationFn: (repositoryId: string) => api.disconnectRepository(repositoryId),
    onSuccess: () => {
      setMessage("Repository disconnected. Pending publications were revoked and ingestion is disabled.");
      queryClient.invalidateQueries({ queryKey: ["repositories"] });
    },
    onError: (err) => setError(err),
  });

  const importMutation = useMutation({
    mutationFn: () =>
      api.demoImport({
        title: importTitle.trim(),
        diff: importDiff,
        repository_id: importRepoId || undefined,
        base_files: baseFiles,
        head_files: headFiles,
      }),
    onSuccess: (result) => {
      setImportResult({
        review_run_id: result.review_run_id,
        warnings: result.warnings,
        changed_files: result.changed_files,
      });
      setError(null);
      queryClient.invalidateQueries({ queryKey: ["repositories"] });
    },
    onError: (err) => setError(err),
  });

  async function handleFileSelection(
    files: FileList | null,
    setter: (files: UploadedFile[]) => void,
  ) {
    if (!files) return;
    const uploaded: UploadedFile[] = [];
    for (const file of Array.from(files).slice(0, 50)) {
      if (file.size > 1024 * 1024) {
        setError(new Error(`File ${file.name} exceeds the 1 MiB individual text file bound.`));
        return;
      }
      const content = await file.text();
      uploaded.push({ path: file.name.replace(/^.*[\\/]/, ""), content });
    }
    setter(uploaded);
  }

  if (reposQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-40" />
        <Skeleton className="h-40" />
      </div>
    );
  }
  if (reposQuery.isError || !reposQuery.data) {
    return (
      <ErrorBanner
        title="Could not load repositories"
        error={reposQuery.error}
        onRetry={() => reposQuery.refetch()}
      />
    );
  }
  const me = meQuery.data;
  const isOwner = Boolean(me?.capabilities.can_manage_policy);
  const canManage = Boolean(me?.capabilities.can_review);
  const demoMode = Boolean(me?.demo_mode);
  const githubMode = me?.github_mode ?? "local";
  const canPublish = githubMode === "github_publish";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-950">Repositories</h1>
          <p className="mt-1 text-sm text-slate-600">
            Connected repositories, policy revisions and connection health.
          </p>
        </div>
        {!demoMode && isOwner && githubMode !== "local" ? (
          <Button
            variant="secondary"
            onClick={() => syncGithubMutation.mutate()}
            loading={syncGithubMutation.isPending}
          >
            <RefreshCw aria-hidden="true" className="size-4" />
            Sync GitHub App
          </Button>
        ) : null}
      </div>
      {error ? <ErrorBanner error={error} onRetry={() => setError(null)} /> : null}
      {message ? (
        <div role="status" className="rounded-md border border-emerald-300 bg-emerald-50 px-4 py-2 text-sm text-emerald-900">
          {message}
        </div>
      ) : null}

      <div className="space-y-4">
        {reposQuery.data.items.map((repo) => (
          <Card key={repo.id} className="p-5">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-lg font-semibold text-slate-950">{repo.slug}</h2>
                  <Badge>{repo.source}</Badge>
                  <Badge>{repo.connection_status}</Badge>
                  <Badge tone={repo.enabled ? "bg-emerald-100 text-emerald-900 border-emerald-300" : "bg-slate-100 text-slate-700 border-slate-300"}>
                    {repo.enabled ? "enabled" : "disabled"}
                  </Badge>
                </div>
                <dl className="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
                  <div>
                    <dt className="text-xs text-slate-500">Language mix</dt>
                    <dd>
                      {Object.entries(repo.language_mix)
                        .map(([lang, count]) => `${lang} (${count})`)
                        .join(", ") || "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Policy revision</dt>
                    <dd>{repo.policy_revision ?? "—"}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Installation</dt>
                    <dd>{repo.installation_state ?? "local/demo"}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Last synchronized</dt>
                    <dd>{formatDate(repo.last_synced_at)}</dd>
                  </div>
                </dl>
                {repo.last_review ? (
                  <p className="mt-3 text-sm text-slate-700">
                    Last review{" "}
                    <Link
                      href={`/reviews/${repo.last_review.id}`}
                      className="font-medium underline underline-offset-2"
                    >
                      {repo.last_review.status}
                    </Link>{" "}
                    · gate {repo.last_review.gate_state ?? "pending"} · head{" "}
                    <span className="font-mono text-xs">{shortSha(repo.last_review.head_sha)}</span> ·{" "}
                    {formatDate(repo.last_review.created_at)}
                  </p>
                ) : (
                  <p className="mt-3 text-sm text-slate-500">No review runs yet for this repository.</p>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Link
                  href={`/repositories/${repo.id}/pull-requests`}
                  className="inline-flex h-10 items-center gap-2 rounded-md bg-slate-900 px-4 text-sm font-medium text-white hover:bg-slate-700"
                >
                  Pull requests
                  <ExternalLink aria-hidden="true" className="size-4" />
                </Link>
                <Button
                  variant="secondary"
                  onClick={() => syncMutation.mutate(repo.id)}
                  loading={syncMutation.isPending}
                  disabled={!canManage}
                >
                  <RefreshCw aria-hidden="true" className="size-4" />
                  Sync
                </Button>
                {isOwner ? (
                  <Button
                    variant="danger"
                    onClick={() => {
                      if (window.confirm(`Disconnect ${repo.slug}? Pending publications will be revoked.`)) {
                        disconnectMutation.mutate(repo.id);
                      }
                    }}
                    loading={disconnectMutation.isPending}
                  >
                    Disconnect
                  </Button>
                ) : null}
              </div>
            </div>
            <div className="mt-4 flex flex-wrap gap-4 border-t border-slate-100 pt-4 text-sm">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={repo.enabled}
                  disabled={!canManage || settingsMutation.isPending}
                  onChange={(event) =>
                    settingsMutation.mutate({ repositoryId: repo.id, patch: { enabled: event.target.checked } })
                  }
                />
                Enabled for ingestion
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={Boolean(repo.settings.auto_review)}
                  disabled={!canManage || settingsMutation.isPending}
                  onChange={(event) =>
                    settingsMutation.mutate({
                      repositoryId: repo.id,
                      patch: { auto_review: event.target.checked },
                    })
                  }
                />
                Automatic review on PR events
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={Boolean(repo.settings.notify_on_complete)}
                  disabled={!canManage || settingsMutation.isPending}
                  onChange={(event) =>
                    settingsMutation.mutate({
                      repositoryId: repo.id,
                      patch: { notify_on_complete: event.target.checked },
                    })
                  }
                />
                Completion notifications
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={Boolean(repo.settings.publish_enabled)}
                  disabled={!canManage || !canPublish || settingsMutation.isPending}
                  title={canPublish ? undefined : "Publishing is disabled in the current GitHub mode."}
                  onChange={(event) =>
                    settingsMutation.mutate({
                      repositoryId: repo.id,
                      patch: { publish_enabled: event.target.checked },
                    })
                  }
                />
                Publishing preference
              </label>
            </div>
          </Card>
        ))}
      </div>

      {demoMode ? (
        <Card>
          <div className="border-b border-slate-200 px-5 py-4">
            <h2 className="flex items-center gap-2 text-base font-semibold text-slate-950">
              <Upload aria-hidden="true" className="size-4" />
              Demo fixture import (local only)
            </h2>
            <p className="mt-1 text-sm text-slate-600">
              Import a bounded unified diff. Provide head file contents for full evidence validation and
              scanner context; a diff-only import is explicitly marked reduced-context with an
              inconclusive gate.
            </p>
          </div>
          <form
            className="space-y-4 p-5"
            onSubmit={(event) => {
              event.preventDefault();
              setImportResult(null);
              importMutation.mutate();
            }}
          >
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="Pull request title" htmlFor="import-title">
                <Input
                  id="import-title"
                  required
                  value={importTitle}
                  onChange={(event) => setImportTitle(event.target.value)}
                  placeholder="Add bounded diff fixture"
                />
              </Field>
              <Field label="Target demo repository" htmlFor="import-repo">
                <Select
                  id="import-repo"
                  value={importRepoId}
                  onChange={(event) => setImportRepoId(event.target.value)}
                >
                  <option value="">Create/reuse demo/imports</option>
                  {reposQuery.data.items.map((repo) => (
                    <option key={repo.id} value={repo.id}>
                      {repo.slug}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <Field
              label="Unified diff (max 5 MiB)"
              htmlFor="import-diff"
              hint="The diff is parsed with the same strict path validation as GitHub PR patches."
            >
              <Textarea
                id="import-diff"
                required
                rows={10}
                value={importDiff}
                onChange={(event) => setImportDiff(event.target.value)}
                placeholder={"diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 1\n+x = 2"}
              />
            </Field>
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2">
                <Field
                  label="Optional base files (text)"
                  htmlFor="base-files"
                  hint={`${baseFiles.length} base file(s) loaded locally`}
                >
                  <input
                    id="base-files"
                    type="file"
                    multiple
                    onChange={(event) => void handleFileSelection(event.target.files, setBaseFiles)}
                    className="block w-full text-sm text-slate-700"
                  />
                </Field>
                {baseFiles.map((file, index) => (
                  <div key={`base-${index}`} className="flex items-center gap-2">
                    <Input
                      aria-label={`Base file path ${index + 1}`}
                      value={file.path}
                      onChange={(event) => {
                        const updated = [...baseFiles];
                        updated[index] = { ...file, path: event.target.value };
                        setBaseFiles(updated);
                      }}
                    />
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => setBaseFiles(baseFiles.filter((_, i) => i !== index))}
                    >
                      Remove
                    </Button>
                  </div>
                ))}
              </div>
              <div className="space-y-2">
                <Field
                  label="Optional head files (text)"
                  htmlFor="head-files"
                  hint={`${headFiles.length} head file(s) loaded locally`}
                >
                  <input
                    id="head-files"
                    type="file"
                    multiple
                    onChange={(event) => void handleFileSelection(event.target.files, setHeadFiles)}
                    className="block w-full text-sm text-slate-700"
                  />
                </Field>
                {headFiles.map((file, index) => (
                  <div key={`head-${index}`} className="flex items-center gap-2">
                    <Input
                      aria-label={`Head file path ${index + 1}`}
                      value={file.path}
                      onChange={(event) => {
                        const updated = [...headFiles];
                        updated[index] = { ...file, path: event.target.value };
                        setHeadFiles(updated);
                      }}
                    />
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => setHeadFiles(headFiles.filter((_, i) => i !== index))}
                    >
                      Remove
                    </Button>
                  </div>
                ))}
              </div>
            </div>
            <Button type="submit" loading={importMutation.isPending}>
              Import fixture and queue review
            </Button>
          </form>
          {importResult ? (
            <div
              role="status"
              className="border-t border-slate-200 bg-slate-50 px-5 py-4 text-sm"
            >
              <p className="font-medium text-slate-900">
                Imported {importResult.changed_files} changed file(s).
              </p>
              {importResult.warnings.length > 0 ? (
                <ul className="mt-2 list-disc space-y-1 pl-5 text-amber-900">
                  {importResult.warnings.map((warning) => (
                    <li key={warning}>{warning}</li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1 text-emerald-800">Full fixture context provided.</p>
              )}
              <Link
                href={`/reviews/${importResult.review_run_id}`}
                className="mt-3 inline-flex h-10 items-center rounded-md bg-slate-900 px-4 text-sm font-medium text-white hover:bg-slate-700"
              >
                Open review
              </Link>
            </div>
          ) : null}
        </Card>
      ) : null}
    </div>
  );
}
