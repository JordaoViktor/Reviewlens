"use client";

import { useQuery } from "@tanstack/react-query";

import { Badge, Card, CardHeader, EmptyState, ErrorBanner, Skeleton } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/format";

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function metric(summary: unknown, key: string): string {
  const record = asRecord(summary);
  const value = record[key];
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : value.toFixed(4);
  }
  return "—";
}

export default function EvaluationsPage() {
  const evaluationsQuery = useQuery({
    queryKey: ["evaluations"],
    queryFn: api.getEvaluations,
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

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold text-slate-950">Evaluations</h1>
        <p className="mt-1 text-sm text-slate-600">
          Synthetic benchmark results are clearly separated from production review data. Dataset
          versions, model and rule versions are recorded per run.
        </p>
      </div>
      {evaluations.length === 0 ? (
        <Card>
          <EmptyState
            title="No evaluation runs yet"
            description="Run `make eval-fake` to evaluate the deterministic fake provider and populate this view with measured precision/recall, false positives, latency and coverage."
          />
        </Card>
      ) : (
        evaluations.map((evaluation) => {
          const staticMetrics = asRecord(evaluation.metrics.static_only);
          const aiMetrics = asRecord(evaluation.metrics.static_plus_ai);
          const config = asRecord(evaluation.config);
          const comparison = asRecord(config.comparison);
          const limitations = Array.isArray(config.limitations)
            ? (config.limitations as unknown[]).map(String)
            : [];
          const invariants = asRecord(evaluation.metrics.invariants);
          return (
            <Card key={evaluation.id}>
              <CardHeader
                title={`Dataset ${evaluation.dataset_version} · ${evaluation.model_provider} (${evaluation.model_name})`}
                description={`Fixture set digest ${evaluation.fixture_set_digest.slice(0, 16)}… · generated ${formatDate(evaluation.created_at)}`}
                actions={
                  <>
                    <Badge tone="bg-violet-100 text-violet-900 border-violet-300">Synthetic evaluation</Badge>
                    <Badge>{evaluation.status}</Badge>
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
                          <td className="py-2 pr-4 font-medium">
                            Static + {evaluation.model_provider}
                          </td>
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
                <div className="grid gap-3 text-xs text-slate-600 sm:grid-cols-3">
                  <div>
                    <p className="font-medium text-slate-800">Static coverage</p>
                    <p>Anchor rate: {metric(staticMetrics, "correct_anchor_rate")}</p>
                    <p>Duplicate rate: {metric(staticMetrics, "duplicate_rate")}</p>
                    <p>Secret leaks: {metric(staticMetrics, "secret_leaks")}</p>
                  </div>
                  <div>
                    <p className="font-medium text-slate-800">AI comparison</p>
                    {Object.keys(comparison).length > 0 ? (
                      <>
                        <p>Precision delta: {metric(comparison, "precision_delta")}</p>
                        <p>Recall delta: {metric(comparison, "recall_delta")}</p>
                        <p>F1 delta: {metric(comparison, "f1_delta")}</p>
                      </>
                    ) : (
                      <p>Optional AI comparison was skipped for this run.</p>
                    )}
                  </div>
                  <div>
                    <p className="font-medium text-slate-800">Invariants</p>
                    <p>Passed: {String(invariants.passed ?? "—")}</p>
                    <p>Provider detail: {String(config.health_detail ?? "—")}</p>
                  </div>
                </div>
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
              </div>
            </Card>
          );
        })
      )}
    </div>
  );
}
