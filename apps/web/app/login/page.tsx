"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Button, Card, ErrorBanner, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";
import { useMe } from "@/lib/hooks";
import type { Me } from "@/lib/schemas";

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const router = useRouter();
  const queryClient = useQueryClient();
  const meQuery = useMe();

  useEffect(() => {
    if (meQuery.data) router.replace("/");
  }, [meQuery.data, router]);

  const loginMutation = useMutation({
    mutationFn: () => api.login(email, password),
    onSuccess: (data: Me) => {
      queryClient.setQueryData(["me"], data);
      router.replace("/");
    },
  });

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 p-4">
      <div className="w-full max-w-md space-y-4">
        <div className="text-center">
          <div className="mx-auto mb-3 flex size-12 items-center justify-center rounded-xl bg-slate-900 text-base font-bold text-white">
            RL
          </div>
          <h1 className="text-2xl font-semibold text-slate-950">Sign in to ReviewLens</h1>
          <p className="mt-1 text-sm text-slate-600">
            Local-first, evidence-grounded code review.
          </p>
        </div>
        <Card className="p-6">
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              loginMutation.mutate();
            }}
          >
            {loginMutation.isError ? <ErrorBanner title="Sign in failed" error={loginMutation.error} /> : null}
            <Field label="Email" htmlFor="email">
              <Input
                id="email"
                name="email"
                type="email"
                autoComplete="username"
                required
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="demo@reviewlens.local"
              />
            </Field>
            <Field label="Password" htmlFor="password">
              <Input
                id="password"
                name="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </Field>
            <Button type="submit" className="w-full" loading={loginMutation.isPending}>
              Sign in
            </Button>
          </form>
          <p className="mt-4 flex items-start gap-2 rounded-md border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
            <ShieldCheck aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span>
              Local demo deployments generate credentials with <code>make seed</code> and write them
              to the gitignored <code>demo-credentials.txt</code>. No production default password is
              built into the application.
            </span>
          </p>
        </Card>
      </div>
    </main>
  );
}
