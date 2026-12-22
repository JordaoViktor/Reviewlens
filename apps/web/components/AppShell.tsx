"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  FlaskConical,
  FolderGit2,
  LayoutDashboard,
  LogOut,
  Siren,
  Settings,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { Button, Select, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useMe } from "@/lib/hooks";
import { cn } from "@/components/ui";

const navigation = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/repositories", label: "Repositories", icon: FolderGit2 },
  { href: "/incidents", label: "Incidents", icon: Siren },
  { href: "/evaluations", label: "Evaluations", icon: FlaskConical },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function AppShell({ children }: { children: ReactNode }) {
  const meQuery = useMe();
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const switchWorkspaceMutation = useMutation({
    mutationFn: (workspaceId: string) => api.switchWorkspace(workspaceId),
    onSuccess: (me) => {
      queryClient.setQueryData(["me"], me);
      queryClient.invalidateQueries();
    },
  });

  useEffect(() => {
    if (meQuery.isError) {
      const status = (meQuery.error as { status?: number } | null)?.status;
      if (status === 401 || status === 403 || status === 0) {
        router.replace("/login");
      }
    }
  }, [meQuery.isError, meQuery.error, router]);

  async function handleLogout() {
    try {
      await api.logout();
    } catch {
      // Session may already be invalid; still clear local state.
    }
    queryClient.clear();
    router.replace("/login");
  }

  if (meQuery.isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Spinner label="Loading workspace" />
      </div>
    );
  }
  if (meQuery.isError || !meQuery.data) {
    return (
      <div className="flex min-h-screen items-center justify-center p-6">
        <div className="max-w-md space-y-3 text-center">
          <p className="text-sm font-semibold text-slate-900">Session required</p>
          <p className="text-sm text-slate-600">
            Sign in to review authorized repositories. Redirecting to the login page.
          </p>
        </div>
      </div>
    );
  }
  const me = meQuery.data;

  function isActive(href: string): boolean {
    if (href === "/") return pathname === "/";
    return pathname === href || pathname.startsWith(`${href}/`);
  }

  return (
    <div className="min-h-screen bg-slate-50">
      {me.demo_mode ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-center gap-2 border-b border-amber-300 bg-amber-100 px-4 py-2 text-center text-sm font-medium text-amber-950"
        >
          <ShieldCheck aria-hidden="true" className="size-4" />
          <span>
            Demo mode: local synthetic fixtures only. No network requests to GitHub and publishing is
            disabled.
          </span>
        </div>
      ) : null}
      {!me.demo_mode && me.github_mode === "github_read_only" ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-center gap-2 border-b border-sky-300 bg-sky-100 px-4 py-2 text-center text-sm font-medium text-sky-950"
        >
          <ShieldCheck aria-hidden="true" className="size-4" />
          <span>
            GitHub read-only mode: pull requests are fetched with a read-only installation. Publishing is
            disabled.
          </span>
        </div>
      ) : null}
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <Link href="/" className="flex items-center gap-2 text-lg font-semibold text-slate-950">
              <span className="flex size-8 items-center justify-center rounded-lg bg-slate-900 text-sm font-bold text-white">
                RL
              </span>
              ReviewLens
            </Link>
          </div>
          <nav aria-label="Primary" className="order-3 flex w-full gap-1 overflow-x-auto sm:order-2 sm:w-auto">
            {navigation.map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={isActive(item.href) ? "page" : undefined}
                  className={cn(
                    "inline-flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium whitespace-nowrap",
                    isActive(item.href)
                      ? "bg-slate-900 text-white"
                      : "text-slate-700 hover:bg-slate-100",
                  )}
                >
                  <Icon aria-hidden="true" className="size-4" />
                  {item.label}
                </Link>
              );
            })}
          </nav>
          <div className="order-2 flex items-center gap-3 sm:order-3">
            {me.workspaces.length > 1 ? (
              <label className="flex items-center gap-1 text-xs text-slate-600">
                <span className="sr-only">Active workspace</span>
                <Select
                  aria-label="Active workspace"
                  value={me.active_workspace_id ?? ""}
                  disabled={switchWorkspaceMutation.isPending}
                  onChange={(event) => switchWorkspaceMutation.mutate(event.target.value)}
                  className="h-8 w-40 text-xs"
                >
                  {me.workspaces.map((workspace) => (
                    <option key={workspace.id} value={workspace.id}>
                      {workspace.name || workspace.slug || workspace.id.slice(0, 8)}
                    </option>
                  ))}
                </Select>
              </label>
            ) : null}
            <div className="hidden text-right text-xs text-slate-600 md:block">
              <p className="font-medium text-slate-900">{me.user.display_name}</p>
              <p>
                {me.user.email} · {me.workspaces[0]?.role ?? "viewer"}
              </p>
            </div>
            <Button variant="secondary" size="sm" onClick={handleLogout}>
              <LogOut aria-hidden="true" className="size-4" />
              Log out
            </Button>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">{children}</main>
    </div>
  );
}
