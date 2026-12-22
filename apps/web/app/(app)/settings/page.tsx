"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Save } from "lucide-react";
import { useState } from "react";

import { Button, Card, CardHeader, Checkbox, ErrorBanner, Field, Input, Select, Skeleton, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { useMe } from "@/lib/hooks";
import type { Policy } from "@/lib/schemas";

const SEVERITIES = ["critical", "high", "medium", "low", "info"];

interface PolicyFormState {
  ai_enabled: boolean;
  max_inline_comments: number;
  retention_days: number;
  human_confirmed_ai_blocks: boolean;
  blocking_severities: string[];
  blocking_rule_ids: string;
  excluded_paths: string;
  severity_overrides: string;
  custom_rules: string;
  required_scanners_by_language: string;
}

function formFromPolicy(policy: Policy): PolicyFormState {
  const p = policy.policy;
  return {
    ai_enabled: p.ai_enabled,
    max_inline_comments: p.max_inline_comments,
    retention_days: p.retention_days,
    human_confirmed_ai_blocks: p.human_confirmed_ai_blocks,
    blocking_severities: p.blocking_severities,
    blocking_rule_ids: p.blocking_rule_ids.join("\n"),
    excluded_paths: p.excluded_paths.join("\n"),
    severity_overrides: Object.entries(p.severity_overrides)
      .map(([key, value]) => `${key}=${value}`)
      .join("\n"),
    custom_rules: JSON.stringify(p.custom_rules ?? [], null, 2),
    required_scanners_by_language: JSON.stringify(p.required_scanners_by_language ?? {}, null, 2),
  };
}

function PolicyEditor({
  policy,
  canEdit,
  pending,
  onSave,
}: {
  policy: Policy;
  canEdit: boolean;
  pending: boolean;
  onSave: (patch: Record<string, unknown>) => void;
}) {
  const [form, setForm] = useState<PolicyFormState>(() => formFromPolicy(policy));
  const [formError, setFormError] = useState<string | null>(null);

  function handleSubmit() {
    setFormError(null);
    let requiredScanners: unknown;
    let customRules: unknown;
    try {
      requiredScanners = JSON.parse(form.required_scanners_by_language);
      customRules = JSON.parse(form.custom_rules || "[]");
    } catch {
      setFormError("Required scanners and custom rules must be valid JSON.");
      return;
    }
    const overrides: Record<string, string> = {};
    for (const line of form.severity_overrides.split("\n")) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      const [key, value] = trimmed.split("=").map((part) => part.trim());
      if (!key || !value) {
        setFormError("Severity overrides must use rule_id=severity per line.");
        return;
      }
      overrides[key] = value;
    }
    onSave({
      ai_enabled: form.ai_enabled,
      max_inline_comments: form.max_inline_comments,
      retention_days: form.retention_days,
      human_confirmed_ai_blocks: form.human_confirmed_ai_blocks,
      blocking_severities: form.blocking_severities,
      blocking_rule_ids: form.blocking_rule_ids
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean),
      excluded_paths: form.excluded_paths
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean),
      severity_overrides: overrides,
      custom_rules: customRules,
      required_scanners_by_language: requiredScanners,
    });
  }

  return (
    <form
      className="space-y-5 p-5"
      onSubmit={(event) => {
        event.preventDefault();
        handleSubmit();
      }}
    >
      {formError ? <ErrorBanner title="Invalid policy form" error={formError} /> : null}
      <div className="grid gap-4 md:grid-cols-2">
        <Field
          label="Maximum inline comments per review"
          htmlFor="policy-max-inline"
          hint="Remaining findings appear in the summary."
        >
          <Input
            id="policy-max-inline"
            type="number"
            min={0}
            max={50}
            value={form.max_inline_comments}
            disabled={!canEdit}
            onChange={(event) => setForm({ ...form, max_inline_comments: Number(event.target.value) })}
          />
        </Field>
        <Field
          label="Retention (days)"
          htmlFor="policy-retention"
          hint="Used by the retention purge job for run artifacts and metadata."
        >
          <Input
            id="policy-retention"
            type="number"
            min={1}
            max={3650}
            value={form.retention_days}
            disabled={!canEdit}
            onChange={(event) => setForm({ ...form, retention_days: Number(event.target.value) })}
          />
        </Field>
      </div>
      <div className="flex flex-wrap gap-6">
        <Checkbox
          id="policy-ai-enabled"
          label="Enable optional AI review agents"
          checked={form.ai_enabled}
          disabled={!canEdit}
          onChange={(checked) => setForm({ ...form, ai_enabled: checked })}
        />
        <Checkbox
          id="policy-human-ai-blocks"
          label="Human-confirmed AI findings block the gate"
          checked={form.human_confirmed_ai_blocks}
          disabled={!canEdit}
          onChange={(checked) => setForm({ ...form, human_confirmed_ai_blocks: checked })}
        />
      </div>
      <fieldset>
        <legend className="text-sm font-medium text-slate-800">
          Blocking severities (deterministic findings)
        </legend>
        <div className="mt-2 flex flex-wrap gap-4">
          {SEVERITIES.map((severity) => (
            <Checkbox
              key={severity}
              id={`blocking-${severity}`}
              label={severity}
              checked={form.blocking_severities.includes(severity)}
              disabled={!canEdit}
              onChange={(checked) =>
                setForm({
                  ...form,
                  blocking_severities: checked
                    ? [...form.blocking_severities, severity]
                    : form.blocking_severities.filter((item) => item !== severity),
                })
              }
            />
          ))}
        </div>
      </fieldset>
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="Blocking rule IDs (one per line)" htmlFor="policy-blocking-rules">
          <Textarea
            id="policy-blocking-rules"
            rows={4}
            value={form.blocking_rule_ids}
            disabled={!canEdit}
            onChange={(event) => setForm({ ...form, blocking_rule_ids: event.target.value })}
          />
        </Field>
        <Field
          label="Excluded path patterns (one per line)"
          htmlFor="policy-exclusions"
          hint="Only owner-managed policy can exclude paths; repository-supplied config never disables required checks."
        >
          <Textarea
            id="policy-exclusions"
            rows={4}
            value={form.excluded_paths}
            disabled={!canEdit}
            onChange={(event) => setForm({ ...form, excluded_paths: event.target.value })}
          />
        </Field>
        <Field label="Severity overrides (rule_id=severity per line)" htmlFor="policy-overrides">
          <Textarea
            id="policy-overrides"
            rows={4}
            value={form.severity_overrides}
            disabled={!canEdit}
            onChange={(event) => setForm({ ...form, severity_overrides: event.target.value })}
          />
        </Field>
        <Field label="Required scanners by language (JSON)" htmlFor="policy-required-scanners">
          <Textarea
            id="policy-required-scanners"
            rows={4}
            value={form.required_scanners_by_language}
            disabled={!canEdit}
            onChange={(event) =>
              setForm({ ...form, required_scanners_by_language: event.target.value })
            }
          />
        </Field>
      </div>
      <Field
        label="Custom Semgrep rules (JSON array, restricted schema)"
        htmlFor="policy-custom-rules"
        hint="Owner-managed declarative rules only; executed by the same isolated scanner. Max 20 rules, validated by the API."
      >
        <Textarea
          id="policy-custom-rules"
          rows={6}
          value={form.custom_rules}
          disabled={!canEdit}
          onChange={(event) => setForm({ ...form, custom_rules: event.target.value })}
        />
      </Field>
      <Button type="submit" loading={pending} disabled={!canEdit}>
        <Save aria-hidden="true" className="size-4" />
        Save new policy revision
      </Button>
    </form>
  );
}

export default function SettingsPage() {
  const meQuery = useMe();
  const queryClient = useQueryClient();
  const [selectedRepoIdState, setSelectedRepoId] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [requestError, setRequestError] = useState<unknown>(null);

  const reposQuery = useQuery({
    queryKey: ["repositories"],
    queryFn: () => api.getRepositories({ limit: 100 }),
  });
  const analyticsQuery = useQuery({ queryKey: ["analytics"], queryFn: api.getAnalytics });
  const githubStatusQuery = useQuery({
    queryKey: ["github-status"],
    queryFn: api.getGitHubStatus,
    retry: false,
  });
  const repos = reposQuery.data?.items ?? [];
  const activeRepoId = selectedRepoIdState || repos[0]?.id || "";
  const selectedRepo = repos.find((repo) => repo.id === activeRepoId);

  const policyQuery = useQuery({
    queryKey: ["policy", activeRepoId],
    queryFn: () => api.getPolicy(activeRepoId),
    enabled: Boolean(activeRepoId),
  });

  const policyMutation = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.patchPolicy(activeRepoId, patch),
    onSuccess: (policy) => {
      queryClient.invalidateQueries({ queryKey: ["policy", activeRepoId] });
      queryClient.invalidateQueries({ queryKey: ["repositories"] });
      setMessage(
        `Policy revision ${policy.revision} saved and audited. Existing runs keep their immutable policy snapshot.`,
      );
      setRequestError(null);
    },
    onError: (err) => setRequestError(err),
  });

  const settingsMutation = useMutation({
    mutationFn: (patch: {
      enabled?: boolean;
      auto_review?: boolean;
      notify_on_complete?: boolean;
      publish_enabled?: boolean;
    }) => api.patchRepositorySettings(activeRepoId, patch),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["repositories"] });
      setMessage("Repository settings saved.");
      setRequestError(null);
    },
    onError: (err) => setRequestError(err),
  });

  if (reposQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-72" />
      </div>
    );
  }
  if (reposQuery.isError || !reposQuery.data) {
    return (
      <ErrorBanner
        title="Could not load settings"
        error={reposQuery.error}
        onRetry={() => reposQuery.refetch()}
      />
    );
  }
  const isOwner = Boolean(meQuery.data?.capabilities.can_manage_policy);
  const canManage = Boolean(meQuery.data?.capabilities.can_review);
  const llm = analyticsQuery.data?.llm_availability;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold text-slate-950">Settings</h1>
        <p className="mt-1 text-sm text-slate-600">
          Policy revisions, thresholds, model enablement, exclusions, retention and publishing preferences.
        </p>
      </div>
      {requestError ? <ErrorBanner error={requestError} onRetry={() => setRequestError(null)} /> : null}
      {message ? (
        <div role="status" className="rounded-md border border-emerald-300 bg-emerald-50 px-4 py-2 text-sm text-emerald-900">
          {message}
        </div>
      ) : null}

      <Card className="p-5">
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Repository" htmlFor="settings-repository">
            <Select
              id="settings-repository"
              value={activeRepoId}
              onChange={(event) => setSelectedRepoId(event.target.value)}
            >
              {repos.map((repo) => (
                <option key={repo.id} value={repo.id}>
                  {repo.slug}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Configured LLM provider (read-only)" htmlFor="llm-info">
            <Input
              id="llm-info"
              readOnly
              value={
                llm
                  ? `${llm.configured_provider} · ${llm.configured_model} · ${llm.status}`
                  : "Not loaded"
              }
            />
          </Field>
        </div>
        {selectedRepo ? (
          <div className="mt-4 flex flex-wrap gap-4 border-t border-slate-100 pt-4 text-sm">
            <Checkbox
              id="repo-enabled"
              label="Enabled for ingestion"
              checked={selectedRepo.enabled}
              disabled={!canManage || settingsMutation.isPending}
              onChange={(checked) => settingsMutation.mutate({ enabled: checked })}
            />
            <Checkbox
              id="repo-auto-review"
              label="Automatic review on PR events"
              checked={Boolean(selectedRepo.settings.auto_review)}
              disabled={!canManage || settingsMutation.isPending}
              onChange={(checked) => settingsMutation.mutate({ auto_review: checked })}
            />
            <Checkbox
              id="repo-notify"
              label="Completion notifications"
              checked={Boolean(selectedRepo.settings.notify_on_complete)}
              disabled={!canManage || settingsMutation.isPending}
              onChange={(checked) => settingsMutation.mutate({ notify_on_complete: checked })}
            />
            <Checkbox
              id="repo-publish"
              label="Publishing preference"
              checked={Boolean(selectedRepo.settings.publish_enabled)}
              disabled={!canManage || settingsMutation.isPending}
              onChange={(checked) => settingsMutation.mutate({ publish_enabled: checked })}
            />
          </div>
        ) : null}
      </Card>

      <Card>
        <CardHeader
          title="GitHub integration"
          description="Resolved mode, selected repository allowlist and installation diagnostics (no secrets)."
        />
        <div className="space-y-3 p-5 text-sm">
          {githubStatusQuery.isLoading ? <Skeleton className="h-20" /> : null}
          {githubStatusQuery.isError ? (
            <ErrorBanner error={githubStatusQuery.error} onRetry={() => githubStatusQuery.refetch()} />
          ) : null}
          {githubStatusQuery.data ? (
            <>
              <div className="flex flex-wrap gap-2">
                <span className="rounded border border-slate-300 bg-slate-100 px-2 py-0.5 font-mono text-xs">
                  {githubStatusQuery.data.mode}
                </span>
                <span className="text-slate-700">
                  {githubStatusQuery.data.read_only
                    ? "Read-only: no publication path"
                    : githubStatusQuery.data.publishing_enabled
                      ? "Publishing enabled"
                      : "GitHub disabled or local fixture mode"}
                </span>
              </div>
              <p className="text-slate-600">
                Allowlist:{" "}
                {githubStatusQuery.data.allowlist_configured
                  ? githubStatusQuery.data.allowed_repositories.join(", ")
                  : "not configured (all selected installation repositories)"}
              </p>
              <div className="text-slate-600">
                GitHub repositories in workspace: {githubStatusQuery.data.repository_count}
                {githubStatusQuery.data.installations.length > 0 ? (
                  <ul className="mt-2 list-disc space-y-1 pl-5">
                    {githubStatusQuery.data.installations.map((installation) => (
                      <li key={installation.github_installation_id}>
                        {installation.account_login || "installation"}{" "}
                        <span className="font-mono text-xs">#{installation.github_installation_id}</span> ·{" "}
                        {installation.state} · {installation.repository_count} repositor
                        {installation.repository_count === 1 ? "y" : "ies"}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <span> · no installations associated</span>
                )}
              </div>
            </>
          ) : null}
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Repository policy"
          description={
            policyQuery.data
              ? `Revision ${policyQuery.data.revision} · digest ${policyQuery.data.digest.slice(0, 16)}…`
              : "Immutable snapshot stored per review run."
          }
        />
        {!isOwner ? (
          <p className="border-b border-amber-200 bg-amber-50 px-5 py-2 text-sm text-amber-950">
            Policy changes require the owner role. You can inspect current values but cannot modify them.
          </p>
        ) : null}
        {policyQuery.isLoading ? (
          <div className="p-5">
            <Skeleton className="h-64" />
          </div>
        ) : policyQuery.isError ? (
          <div className="p-5">
            <ErrorBanner error={policyQuery.error} onRetry={() => policyQuery.refetch()} />
          </div>
        ) : policyQuery.data ? (
          <PolicyEditor
            key={`${activeRepoId}:${policyQuery.data.revision}:${policyQuery.data.digest}`}
            policy={policyQuery.data}
            canEdit={isOwner}
            pending={policyMutation.isPending}
            onSave={(patch) => policyMutation.mutate(patch)}
          />
        ) : null}
      </Card>
    </div>
  );
}
