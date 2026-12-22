"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Badge, Button, Card, CardHeader, EmptyState, ErrorBanner, Skeleton } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate, formatDuration } from "@/lib/format";

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asArray(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value)
    ? value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    : [];
}

function metric(summary: unknown, key: string): string {
  const record = asRecord(summary);
  const value = record[key];
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : value.toFixed(4);
  }
  return "—";
}

function numberMetric(summary: unknown, key: string): number | null {
  const value = asRecord(summary)[key];
  return typeof value === "number" ? value : null;
}

function deltaText(current: number | null, previous: number | null): string {
  if (current === null || previous === null) return "—";
  const delta = current - previous;
  return `${delta >= 0 ? "+" : ""}${delta.toFixed(4)}`;
}

export default function EvaluationsPage() {
  const queryClient = useQueryClient();
  const [datasetVersion, setDatasetVersion] = useState<"v1" | "v2">("v2");
  const [promptVersion, setPromptVersion] = useState<"v1" | "v2">("v2");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [runMessage, setRunMessage] = useState<string | null>(null);

  const meQuery = useQuery({ queryKey: ["me"], queryFn: api.getMe, retry: false });
  const evaluationsQuery = useQuery({
    queryKey: ["evaluations"],
    queryFn: api.getEvaluations,
  });
  const detailQuery = useQuery({
    queryKey: ["evaluation", selectedId],
    queryFn: () => api.getEvaluation(selectedId as string),
    enabled: Boolean(selectedId),
  });
  const runMutation = useMutation({
    mutationFn: () =>
      api.runEvaluation({
        dataset_version: datasetVersion,
        prompt_version: promptVersion,
        provider: "fake",
      }),
    onSuccess: (result) => {
      setSelectedId(result.id);
      setRunMessage(
        `Completed synthetic evaluation ${result.dataset_version} with prompt v${
          String(asRecord(result.config.prompt).key ?? promptVersion)
        }. Report stored as ${result.id}.`,
      );
      queryClient.invalidateQueries({ queryKey: ["evaluations"] });
    },
  });

  if (evaluationsQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-64" />
      </div>
    );
  }
  if (evaluationsQuery.isError || !evaluationsQuery.data) {
    return (
      <ErrorBanner
        title="Could not load evaluations"
        error={evaluationsQuery.error}
        onRetry={() => evaluationsQuery.refetch()}
      />
    );
  }
  const evaluations = evaluationsQuery.data.items;
  const canRun = Boolean(meQuery.data?.capabilities.can_manage_policy);
  const detail = detailQuery.data;
  const detailMetrics = asRecord(detail?.metrics ?? {});
  const detailStatic = asRecord(detailMetrics.static_only);
  const detailAi = asRecord(detailMetrics.static_plus_ai);
  const detailCases = asArray((Object.keys(detailAi).length > 0 && !detailAi.skipped ? detailAi : detailStatic).cases);

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold text-slate-950">Evaluations</h1>
        <p className="mt-1 text-sm text-slate-600">
          Synthetic benchmark results are clearly separated from production review data. Dataset,
          prompt, graph, model and rule provenance are recorded per run; AI suggestions remain
          advisory and never replace human triage.
        </p>
      </div>

      {canRun ? (
        <Card>
          <CardHeader
            title="Run synthetic evaluation"
            description="Runs locally with the deterministic fake provider (no paid model calls). Use the CLI with --provider ollama for optional local-model comparisons."
          />
          <div className="flex flex-wrap items-end gap-3 p-5">
            <label className="text-xs font-medium text-slate-700">
              Dataset
              <select
                className="mt-1 block rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm"
                value={datasetVersion}
                onChange={(event) => setDatasetVersion(event.target.value as "v1" | "v2")}
              >
                <option value="v2">v2 (Go, pt-BR, traps)</option>
                <option value="v1">v1 (baseline)</option>
              </select>
            </label>
            <label className="text-xs font-medium text-slate-700">
              Prompt bundle
              <select
                className="mt-1 block rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm"
                value={promptVersion}
                onChange={(event) => setPromptVersion(event.target.value as "v1" | "v2")}
              >
                <option value="v2">v2 hardened</option>
                <option value="v1">v1 legacy</option>
              </select>
            </label>
            <Button onClick={() => runMutation.mutate()} loading={runMutation.isPending}>
              Run evaluation
            </Button>
            {runMessage ? <p className="text-xs text-emerald-800">{runMessage}</p> : null}
          </div>
          {runMutation.isError ? (
            <div className="px-5 pb-4">
              <ErrorBanner title="Evaluation failed" error={runMutation.error} />
            </div>
          ) : null}
        </Card>
      ) : null}

      {evaluations.length === 0 ? (
        <Card>
          <EmptyState
            title="No evaluation runs yet"
            description="Run `make eval-fake` (or the owner form above) to evaluate the deterministic fake provider and populate this view with measured precision/recall, evidence validity, latency, tokens and coverage."
          />
        </Card>
      ) : (
        evaluations.map((evaluation, index) => {
          const staticMetrics = asRecord(evaluation.metrics.static_only);
          const aiMetrics = asRecord(evaluation.metrics.static_plus_ai);
          const config = asRecord(evaluation.config);
          const prompt = asRecord(config.prompt);
          const comparison = asRecord(config.comparison);
          const limitations = Array.isArray(config.limitations)
            ? (config.limitations as unknown[]).map(String)
            : [];
          const invariants = asRecord(evaluation.metrics.invariants);
          const staticSummary = asRecord(staticMetrics.summary);
          const aiSummary = asRecord(aiMetrics.summary);
          const aiLatency = asRecord(aiMetrics.ai_latency_ms);
          const failureModes = asRecord(
            Object.keys(aiMetrics).length > 0 && !aiMetrics.skipped
              ? aiMetrics.failure_modes
              : staticMetrics.failure_modes,
          );
          const perSplit = asRecord(aiMetrics.per_split ?? staticMetrics.per_split);
          const perLocale = asRecord(aiMetrics.per_locale ?? staticMetrics.per_locale);
          const previous = evaluations
            .slice(index + 1)
            .find((other) => other.dataset_version === evaluation.dataset_version);
          const previousSummary = previous
            ? asRecord(
                asRecord(previous.metrics.static_plus_ai).summary ??
                  asRecord(previous.metrics.static_only).summary,
              )
            : {};
          const currentSummary =
            Object.keys(aiSummary).length > 0 ? aiSummary : staticSummary;
          return (
            <Card key={evaluation.id}>
              <CardHeader
                title={`Dataset ${evaluation.dataset_version} · ${evaluation.model_provider} (${evaluation.model_name})`}
                description={`Fixture set digest ${evaluation.fixture_set_digest.slice(0, 16)}… · prompt ${String(
                  prompt.key ?? "unknown",
                )} (${String(prompt.version ?? "unknown")}, hash ${String(prompt.hash ?? "").slice(0, 12)}…) · graph ${String(
                  config.graph_version ?? "—",
                )} · generated ${formatDate(evaluation.created_at)}`}
                actions={
                  <>
                    <Badge tone="bg-violet-100 text-violet-900 border-violet-300">Synthetic evaluation</Badge>
                    <Badge>{evaluation.status}</Badge>
                    <Button
                      variant="secondary"
                      onClick={() => setSelectedId(selectedId === evaluation.id ? null : evaluation.id)}
                    >
                      {selectedId === evaluation.id ? "Hide cases" : "Inspect cases"}
                    </Button>
                  </>
                }
              />
              <div className="space-y-4 p-5">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                      <tr>
                        <th className="py-2 pr-4 font-medium">Configuration</th>
                        <th className="py-2 pr-4 font-medium">TP</th>
                        <th className="py-2 pr-4 font-medium">FP</th>
                        <th className="py-2 pr-4 font-medium">FN</th>
                        <th className="py-2 pr-4 font-medium">Precision</th>
                        <th className="py-2 pr-4 font-medium">Recall</th>
                        <th className="py-2 pr-4 font-medium">F1</th>
                        <th className="py-2 font-medium">Valid evidence</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      <tr>
                        <td className="py-2 pr-4 font-medium">Static only</td>
                        <td className="py-2 pr-4">{metric(staticMetrics, "tp")}</td>
                        <td className="py-2 pr-4">{metric(staticMetrics, "fp")}</td>
                        <td className="py-2 pr-4">{metric(staticMetrics, "fn")}</td>
                        <td className="py-2 pr-4">{metric(staticMetrics, "precision")}</td>
                        <td className="py-2 pr-4">{metric(staticMetrics, "recall")}</td>
                        <td className="py-2 pr-4">{metric(staticMetrics, "f1")}</td>
                        <td className="py-2">{metric(staticMetrics, "valid_evidence_rate")}</td>
                      </tr>
                      {aiMetrics && Object.keys(aiMetrics).length > 0 ? (
                        <tr>
                          <td className="py-2 pr-4 font-medium">Static + {evaluation.model_provider}</td>
                          <td className="py-2 pr-4">{metric(aiMetrics, "tp")}</td>
                          <td className="py-2 pr-4">{metric(aiMetrics, "fp")}</td>
                          <td className="py-2 pr-4">{metric(aiMetrics, "fn")}</td>
                          <td className="py-2 pr-4">{metric(aiMetrics, "precision")}</td>
                          <td className="py-2 pr-4">{metric(aiMetrics, "recall")}</td>
                          <td className="py-2 pr-4">{metric(aiMetrics, "f1")}</td>
                          <td className="py-2">{metric(aiMetrics, "valid_evidence_rate")}</td>
                        </tr>
                      ) : null}
                    </tbody>
                  </table>
                </div>

                <div className="grid gap-3 text-xs text-slate-600 sm:grid-cols-4">
                  <div>
                    <p className="font-medium text-slate-800">Quality & safety</p>
                    <p>Anchor rate: {metric(aiMetrics, "correct_anchor_rate")}</p>
                    <p>Schema failures: {metric(aiMetrics, "schema_failures")}</p>
                    <p>LLM timeouts: {metric(aiMetrics, "llm_timeout_events")}</p>
                    <p>Validation errors: {metric(aiMetrics, "validation_errors")}</p>
                  </div>
                  <div>
                    <p className="font-medium text-slate-800">Cost & usage</p>
                    <p>Input tokens est.: {metric(aiMetrics, "input_token_estimate")}</p>
                    <p>Output tokens est.: {metric(aiMetrics, "output_token_estimate")}</p>
                    <p>Estimated cost: ${metric(aiMetrics, "estimated_cost_usd")}</p>
                    <p>AI p50/p95: {formatDuration(Number(aiLatency.p50 ?? 0))} / {formatDuration(Number(aiLatency.p95 ?? 0))}</p>
                  </div>
                  <div>
                    <p className="font-medium text-slate-800">Failure modes</p>
                    {Object.keys(failureModes).length > 0 ? (
                      Object.entries(failureModes).map(([key, value]) => (
                        <p key={key}>
                          {key}: {String(value)}
                        </p>
                      ))
                    ) : (
                      <p>None recorded.</p>
                    )}
                  </div>
                  <div>
                    <p className="font-medium text-slate-800">Comparison vs previous</p>
                    {previous ? (
                      <>
                        <p>
                          {previous.dataset_version} / {previous.model_provider} / prompt{" "}
                          {String(asRecord(previous.config.prompt).key ?? "?")}
                        </p>
                        <p>F1 delta: {deltaText(numberMetric(currentSummary, "f1"), numberMetric(previousSummary, "f1"))}</p>
                        <p>
                          Recall delta:{" "}
                          {deltaText(numberMetric(currentSummary, "recall"), numberMetric(previousSummary, "recall"))}
                        </p>
                        <p>
                          Precision delta:{" "}
                          {deltaText(
                            numberMetric(currentSummary, "precision"),
                            numberMetric(previousSummary, "precision"),
                          )}
                        </p>
                      </>
                    ) : (
                      <p>No prior run for this dataset version.</p>
                    )}
                    {Object.keys(comparison).length > 0 ? (
                      <p>Static→AI F1 delta: {metric(comparison, "f1_delta")}</p>
                    ) : null}
                  </div>
                </div>

                <div className="grid gap-3 text-xs text-slate-600 sm:grid-cols-2">
                  <div>
                    <p className="font-medium text-slate-800">Per split</p>
                    {Object.entries(perSplit).map(([key, value]) => (
                      <p key={key}>
                        {key}: F1 {metric(asRecord(value), "f1")} (TP {metric(asRecord(value), "tp")}, FP{" "}
                        {metric(asRecord(value), "fp")}, FN {metric(asRecord(value), "fn")})
                      </p>
                    ))}
                  </div>
                  <div>
                    <p className="font-medium text-slate-800">Per locale</p>
                    {Object.entries(perLocale).map(([key, value]) => (
                      <p key={key}>
                        {key}: F1 {metric(asRecord(value), "f1")} (TP {metric(asRecord(value), "tp")}, FP{" "}
                        {metric(asRecord(value), "fp")}, FN {metric(asRecord(value), "fn")})
                      </p>
                    ))}
                  </div>
                </div>

                {invariants.failures && Array.isArray(invariants.failures) && invariants.failures.length > 0 ? (
                  <p className="text-xs text-red-800">Invariant failures: {invariants.failures.join(", ")}</p>
                ) : null}

                {limitations.length > 0 ? (
                  <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                    <p className="mb-1 font-medium text-slate-800">Dataset limitations</p>
                    <ul className="list-disc space-y-1 pl-5">
                      {limitations.map((limitation) => (
                        <li key={limitation}>{limitation}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}

                {selectedId === evaluation.id ? (
                  <div className="rounded-md border border-slate-200 p-3">
                    <p className="mb-2 text-sm font-medium text-slate-800">Case outputs</p>
                    {detailQuery.isLoading ? <Skeleton className="h-32" /> : null}
                    {detailQuery.isError ? (
                      <ErrorBanner
                        title="Could not load case outputs"
                        error={detailQuery.error}
                        onRetry={() => detailQuery.refetch()}
                      />
                    ) : null}
                    {detail && detailCases.length > 0 ? (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-slate-200 text-slate-500">
                            <tr>
                              <th className="py-2 pr-3 font-medium">Case</th>
                              <th className="py-2 pr-3 font-medium">Split</th>
                              <th className="py-2 pr-3 font-medium">Locale</th>
                              <th className="py-2 pr-3 font-medium">Lang</th>
                              <th className="py-2 pr-3 font-medium">TP/FP/FN</th>
                              <th className="py-2 pr-3 font-medium">AI status</th>
                              <th className="py-2 pr-3 font-medium">Latency</th>
                              <th className="py-2 pr-3 font-medium">Findings</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {detailCases.map((item) => {
                              const agents = asRecord(item.ai_agents);
                              const failedAgents = Object.entries(agents)
                                .filter(([, data]) => ["failed", "timeout"].includes(String(asRecord(data).status)))
                                .map(([name]) => name);
                              return (
                                <tr key={String(item.id)}>
                                  <td className="py-1.5 pr-3 font-mono">{String(item.id)}</td>
                                  <td className="py-1.5 pr-3">{String(item.split ?? "—")}</td>
                                  <td className="py-1.5 pr-3">{String(item.locale ?? "en")}</td>
                                  <td className="py-1.5 pr-3">{String(item.language ?? "—")}</td>
                                  <td className="py-1.5 pr-3">
                                    {String(item.tp ?? 0)}/{String(item.fp ?? 0)}/{String(item.fn ?? 0)}
                                  </td>
                                  <td className="py-1.5 pr-3">
                                    {String(item.ai_status ?? "—")}
                                    {failedAgents.length > 0 ? ` (${failedAgents.join(", ")})` : ""}
                                  </td>
                                  <td className="py-1.5 pr-3">{formatDuration(Number(item.latency_ms ?? 0))}</td>
                                  <td className="py-1.5 pr-3">{asArray(item.findings).length}</td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </Card>
          );
        })
      )}
    </div>
  );
}
