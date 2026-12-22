"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Badge, Button, Card, CardHeader, EmptyState, ErrorBanner, Skeleton } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/format";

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

export default function IncidentsPage() {
  const queryClient = useQueryClient();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const incidentsQuery = useQuery({ queryKey: ["incidents"], queryFn: api.getIncidents });
  const detailQuery = useQuery({
    queryKey: ["incident", selectedId],
    queryFn: () => api.getIncident(selectedId as string),
    enabled: Boolean(selectedId),
  });
  const analyzeMutation = useMutation({
    mutationFn: (incidentId: string) => api.analyzeIncident(incidentId),
    onSuccess: (result) => {
      setSelectedId(result.id);
      setMessage(
        `Analysis stored: telemetry ${result.telemetry_status}, AI ${result.ai_status}, hypotheses ${result.hypotheses.length}.`,
      );
      queryClient.invalidateQueries({ queryKey: ["incidents"] });
      queryClient.invalidateQueries({ queryKey: ["incident", result.id] });
    },
  });
  const decisionMutation = useMutation({
    mutationFn: ({
      incidentId,
      hypothesisId,
      decision,
    }: {
      incidentId: string;
      hypothesisId: string;
      decision: "approve" | "dismiss";
    }) =>
      api.decideHypothesis(incidentId, hypothesisId, {
        decision,
        reason: decision === "dismiss" ? "Dismissed by operator after evidence review." : "Operator approved for incident review.",
      }),
    onSuccess: (result) => {
      setMessage(`Operator decision recorded. Approval state: ${result.approval_state}. No remediation executed.`);
      queryClient.invalidateQueries({ queryKey: ["incident", result.id] });
      queryClient.invalidateQueries({ queryKey: ["incidents"] });
    },
  });

  if (incidentsQuery.isLoading) {
    return <Skeleton className="h-64" />;
  }
  if (incidentsQuery.isError || !incidentsQuery.data) {
    return (
      <ErrorBanner
        title="Could not load incidents"
        error={incidentsQuery.error}
        onRetry={() => incidentsQuery.refetch()}
      />
    );
  }
  const incidents = incidentsQuery.data.items;
  const detail = detailQuery.data;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold text-slate-950">Incidents</h1>
        <p className="mt-1 text-sm text-slate-600">
          Local AIOps triage from Alertmanager alerts and bounded read-only telemetry. AI hypotheses are
          advisory; anomalies are not incidents and no remediation is executed automatically.
        </p>
      </div>
      {message ? (
        <div role="status" className="rounded-md border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-900">
          {message}
        </div>
      ) : null}

      {incidents.length === 0 ? (
        <Card>
          <EmptyState
            title="No incidents ingested"
            description="POST Alertmanager webhook payloads to /webhooks/alertmanager. Use the local Alertmanager service or replay payloads in tests."
          />
        </Card>
      ) : (
        incidents.map((incident) => (
          <Card key={incident.id}>
            <CardHeader
              title={`${incident.title}`}
              description={`${incident.service} · ${incident.alert_count} alert(s) · first seen ${formatDate(incident.first_seen_at)} · last seen ${formatDate(incident.last_seen_at)}`}
              actions={
                <>
                  <Badge>{incident.severity}</Badge>
                  <Badge>{incident.status}</Badge>
                  <Button
                    variant="secondary"
                    onClick={() => setSelectedId(selectedId === incident.id ? null : incident.id)}
                  >
                    {selectedId === incident.id ? "Hide" : "Open"}
                  </Button>
                  <Button
                    onClick={() => analyzeMutation.mutate(incident.id)}
                    loading={analyzeMutation.isPending}
                  >
                    Analyze
                  </Button>
                </>
              }
            />
            {selectedId === incident.id ? (
              <div className="space-y-4 p-5">
                <ErrorBanner error={analyzeMutation.error} />
                {detailQuery.isLoading ? <Skeleton className="h-40" /> : null}
                {detailQuery.isError ? (
                  <ErrorBanner error={detailQuery.error} onRetry={() => detailQuery.refetch()} />
                ) : null}
                {detail ? (
                  <>
                    <div className="flex flex-wrap gap-2 text-xs">
                      <Badge>approval: {detail.approval_state}</Badge>
                      <Badge>ai: {detail.ai_status}</Badge>
                      <Badge>telemetry: {detail.telemetry_status}</Badge>
                      <Badge>auto-remediation: {String(detail.auto_remediation)}</Badge>
                    </div>
                    <div>
                      <h3 className="text-sm font-semibold text-slate-900">Alerts</h3>
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-slate-200 text-slate-500">
                            <tr>
                              <th className="py-2 pr-3">Alert</th>
                              <th className="py-2 pr-3">Status</th>
                              <th className="py-2 pr-3">Severity</th>
                              <th className="py-2 pr-3">Starts</th>
                              <th className="py-2 pr-3">Ends</th>
                              <th className="py-2 pr-3">Conflicts</th>
                              <th className="py-2 pr-3">Annotations</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {detail.alerts.map((alert) => (
                              <tr key={String(alert.id)}>
                                <td className="py-2 pr-3 font-mono">{String(alert.alertname)}</td>
                                <td className="py-2 pr-3">{String(alert.status)}</td>
                                <td className="py-2 pr-3">{String(alert.severity)}</td>
                                <td className="py-2 pr-3">{formatDate(String(alert.starts_at))}</td>
                                <td className="py-2 pr-3">{alert.ends_at ? formatDate(String(alert.ends_at)) : "—"}</td>
                                <td className="py-2 pr-3">{String(alert.conflict_count)}</td>
                                <td className="py-2 pr-3">{JSON.stringify(alert.annotations)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                    <div>
                      <h3 className="text-sm font-semibold text-slate-900">Evidence (bounded read-only)</h3>
                      <div className="space-y-2">
                        {detail.evidence.length === 0 ? (
                          <p className="text-xs text-slate-600">No analysis evidence collected yet.</p>
                        ) : (
                          detail.evidence.map((item) => (
                            <div key={String(item.evidence_id)} className="rounded border border-slate-200 p-2 text-xs">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="font-mono">{String(item.evidence_id)}</span>
                                <Badge>{String(item.kind)}</Badge>
                                <Badge>{String(item.status)}</Badge>
                                <span className="text-slate-500">{String(item.source)}</span>
                              </div>
                              <p className="mt-1 text-slate-600">
                                Window {String(item.window_start)} → {String(item.window_end)}
                                {item.missing_reason ? ` · missing: ${String(item.missing_reason)}` : ""}
                              </p>
                              <pre className="mt-1 max-h-32 overflow-auto rounded bg-slate-50 p-2 text-[10px]">
                                {JSON.stringify(item.payload, null, 2)}
                              </pre>
                            </div>
                          ))
                        )}
                      </div>
                    </div>
                    <div>
                      <h3 className="text-sm font-semibold text-slate-900">Evidence-linked hypotheses</h3>
                      {detail.hypotheses.length === 0 ? (
                        <p className="text-xs text-slate-600">
                          No validated hypothesis. See limitations and telemetry availability.
                        </p>
                      ) : (
                        <div className="space-y-2">
                          {detail.hypotheses.map((hypothesis) => (
                            <div key={String(hypothesis.id)} className="rounded border border-slate-200 p-3 text-xs">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <p className="text-sm font-semibold text-slate-900">{String(hypothesis.title)}</p>
                                <div className="flex flex-wrap items-center gap-2">
                                  <Badge>{String(hypothesis.category)}</Badge>
                                  <Badge>risk: {String(hypothesis.risk_level ?? "unknown")}</Badge>
                                  <Badge>{String(hypothesis.confidence)}</Badge>
                                  <Badge>{String(hypothesis.status)}</Badge>
                                </div>
                              </div>
                              <p className="mt-1 text-slate-700">{String(hypothesis.summary)}</p>
                              <p className="mt-1 text-slate-500">
                                generator {String(hypothesis.generator)} · evidence{" "}
                                {asArray(hypothesis.evidence_ids).length
                                  ? (hypothesis.evidence_ids as unknown[]).map(String).join(", ")
                                  : "—"}{" "}
                                · model {String(hypothesis.model || "—")}
                              </p>
                              {hypothesis.change_suggestion_markdown ? (
                                <div className="mt-2 rounded border border-sky-200 bg-sky-50 p-2">
                                  <p className="text-xs font-semibold text-sky-950">
                                    Low-risk change proposal (Markdown, not applied)
                                  </p>
                                  <p className="mt-1 text-xs text-sky-900">
                                    Suggestion status: {String(hypothesis.suggestion_status)} · approval of the
                                    hypothesis does not apply this change.
                                  </p>
                                  <div className="mt-2 flex flex-wrap gap-2">
                                    <a
                                      className="inline-flex rounded border border-sky-300 bg-white px-2 py-1 text-xs font-medium text-sky-900 hover:bg-sky-100"
                                      href={`/api/v1/aiops/incidents/${detail.id}/hypotheses/${String(hypothesis.id)}/suggestion.md`}
                                      download
                                    >
                                      Download .md
                                    </a>
                                  </div>
                                  <details className="mt-2">
                                    <summary className="cursor-pointer text-xs text-sky-900">Preview proposal</summary>
                                    <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10px] text-slate-700">
                                      {String(hypothesis.change_suggestion_markdown)}
                                    </pre>
                                  </details>
                                </div>
                              ) : (
                                <p className="mt-1 text-slate-500">No low-risk markdown change suggestion.</p>
                              )}
                              {hypothesis.status === "proposed" ? (
                                <div className="mt-2 flex gap-2">
                                  <Button
                                    size="sm"
                                    onClick={() =>
                                      decisionMutation.mutate({
                                        incidentId: detail.id,
                                        hypothesisId: String(hypothesis.id),
                                        decision: "approve",
                                      })
                                    }
                                    loading={decisionMutation.isPending}
                                  >
                                    Approve
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={() =>
                                      decisionMutation.mutate({
                                        incidentId: detail.id,
                                        hypothesisId: String(hypothesis.id),
                                        decision: "dismiss",
                                      })
                                    }
                                    loading={decisionMutation.isPending}
                                  >
                                    Dismiss
                                  </Button>
                                </div>
                              ) : (
                                <p className="mt-1 text-slate-500">
                                  Decision: {String(hypothesis.status)} · {String(hypothesis.decision_reason || "")}
                                </p>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                    {detail.limitations.length > 0 ? (
                      <div className="rounded border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                        <p className="font-semibold">Limitations</p>
                        <ul className="list-disc pl-5">
                          {detail.limitations.map((item) => (
                            <li key={item}>{item}</li>
                          ))}
                        </ul>
                      </div>
                    ) : null}
                    {Object.keys(asRecord(detail.analysis_meta)).length > 0 ? (
                      <p className="text-xs text-slate-500">
                        Last analysis: {String(asRecord(detail.analysis_meta).last_analyzed_at ?? "—")} ·
                        rejected {String(asRecord(detail.analysis_meta).rejected_count ?? 0)} ·
                        validation errors{" "}
                        {JSON.stringify(asRecord(detail.analysis_meta).validation_errors ?? [])}
                      </p>
                    ) : null}
                  </>
                ) : null}
              </div>
            ) : null}
          </Card>
        ))
      )}
    </div>
  );
}
