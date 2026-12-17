"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownUp, Play } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { GateBadge, ReviewStatusBadge } from "@/components/Badges";
import { Button, Card, EmptyState, ErrorBanner, Select, Skeleton } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDate, shortSha } from "@/lib/format";

export default function PullRequestsPage() {
  const params = useParams<{ id: string }>();
  const repositoryId = params.id;
  const router = useRouter();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [stateFilter, setStateFilter] = useState("open");
  const [sort, setSort] = useState("updated_at");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [error, setError] = useState<unknown>(null);

  const prsQuery = useQuery({
    queryKey: ["pull-requests", repositoryId, page, stateFilter, sort, order],
    queryFn: () =>
      api.getRepositoryPullRequests(repositoryId, {
        page,
        limit: 10,
        state: stateFilter,
        sort,
        order,
      }),
    enabled: Boolean(repositoryId),
  });

  const reviewMutation = useMutation({
    mutationFn: (pullRequestId: string) => api.requestReview(pullRequestId, false),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ["pull-requests", repositoryId] });
      router.push(`/reviews/${result.review_run_id}`);
    },
    onError: (err) => setError(err),
  });

  function toggleSort(column: string) {
    if (sort === column) {
      setOrder(order === "asc" ? "desc" : "asc");
    } else {
      setSort(column);
      setOrder(column === "number" ? "asc" : "desc");
    }
    setPage(1);
  }

  if (prsQuery.isLoading) {
    return (
      <div className="space-y-3">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-72" />
      </div>
    );
  }
  if (prsQuery.isError || !prsQuery.data) {
    return (
      <ErrorBanner
        title="Could not load pull requests"
        error={prsQuery.error}
        onRetry={() => prsQuery.refetch()}
      />
    );
  }
  const data = prsQuery.data;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <Link href="/repositories" className="text-sm text-slate-600 underline-offset-2 hover:underline">
            ← Repositories
          </Link>
          <h1 className="mt-1 text-2xl font-semibold text-slate-950">Pull requests</h1>
          <p className="mt-1 text-sm text-slate-600">
            {data.total} pull request(s). Sorting and filters are applied server-side within this workspace.
          </p>
        </div>
        <div className="flex items-center gap-2 text-sm">
          <label htmlFor="pr-state" className="font-medium text-slate-700">
            State
          </label>
          <Select
            id="pr-state"
            value={stateFilter}
            onChange={(event) => {
              setStateFilter(event.target.value);
              setPage(1);
            }}
            className="w-32"
          >
            <option value="open">Open</option>
            <option value="closed">Closed</option>
            <option value="all">All</option>
          </Select>
        </div>
      </div>
      {error ? <ErrorBanner error={error} onRetry={() => setError(null)} /> : null}
      <Card>
        {data.items.length === 0 ? (
          <EmptyState
            title="No pull requests"
            description="Synchronize this repository or import a local fixture diff to create a pull request."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-4 py-2 font-medium">
                    <button
                      type="button"
                      onClick={() => toggleSort("number")}
                      className="inline-flex items-center gap-1 hover:text-slate-900"
                    >
                      PR <ArrowDownUp aria-hidden="true" className="size-3" />
                    </button>
                  </th>
                  <th className="px-4 py-2 font-medium">Title / branch</th>
                  <th className="px-4 py-2 font-medium">Author</th>
                  <th className="px-4 py-2 font-medium">Head SHA</th>
                  <th className="px-4 py-2 font-medium">Review</th>
                  <th className="px-4 py-2 font-medium">Gate</th>
                  <th className="px-4 py-2 font-medium">Findings</th>
                  <th className="px-4 py-2 font-medium">
                    <button
                      type="button"
                      onClick={() => toggleSort("updated_at")}
                      className="inline-flex items-center gap-1 hover:text-slate-900"
                    >
                      Updated <ArrowDownUp aria-hidden="true" className="size-3" />
                    </button>
                  </th>
                  <th className="px-4 py-2 font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((pr) => (
                  <tr key={pr.id} className="align-top hover:bg-slate-50">
                    <td className="px-4 py-3 font-mono text-xs">#{pr.number}</td>
                    <td className="px-4 py-3">
                      <p className="font-medium text-slate-900">{pr.title}</p>
                      <p className="text-xs text-slate-500">
                        {pr.branch || "—"} · {pr.state}
                        {pr.is_draft ? " · draft" : ""}
                      </p>
                    </td>
                    <td className="px-4 py-3 text-slate-700">{pr.author || "—"}</td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-600">{shortSha(pr.head_sha)}</td>
                    <td className="px-4 py-3">
                      {pr.latest_review_status ? (
                        <div className="space-y-1">
                          <ReviewStatusBadge status={pr.latest_review_status} />
                          {pr.latest_review_id ? (
                            <div>
                              <Link
                                href={`/reviews/${pr.latest_review_id}`}
                                className="text-xs text-slate-700 underline underline-offset-2"
                              >
                                Open review
                              </Link>
                            </div>
                          ) : null}
                        </div>
                      ) : (
                        <span className="text-xs text-slate-500">Not reviewed</span>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      {pr.latest_gate_state ? <GateBadge state={pr.latest_gate_state} /> : "—"}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-700">
                      {Object.entries(pr.finding_counts).length > 0
                        ? Object.entries(pr.finding_counts)
                            .map(([severity, count]) => `${severity}: ${count}`)
                            .join(", ")
                        : "—"}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-600">{formatDate(pr.updated_at)}</td>
                    <td className="px-4 py-3">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => reviewMutation.mutate(pr.id)}
                        loading={reviewMutation.isPending && reviewMutation.variables === pr.id}
                        disabled={pr.state !== "open"}
                      >
                        <Play aria-hidden="true" className="size-3.5" />
                        Request review
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="flex items-center justify-between border-t border-slate-200 px-4 py-3 text-sm text-slate-600">
          <span>
            Page {data.page} · {data.total} total
          </span>
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </Button>
            <Button variant="secondary" size="sm" disabled={!data.has_next} onClick={() => setPage(page + 1)}>
              Next
            </Button>
          </div>
        </div>
      </Card>
    </div>
  );
}
