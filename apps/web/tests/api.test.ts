import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError } from "@/lib/api";
import { MeSchema } from "@/lib/schemas";

const mePayload = {
  user: { id: "u1", email: "demo@reviewlens.local", display_name: "Demo" },
  active_workspace_id: "w1",
  workspaces: [{ id: "w1", name: "Demo", slug: "demo", role: "owner" }],
  csrf_token: "csrf-token",
  demo_mode: true,
  capabilities: {
    can_review: true,
    can_publish: true,
    can_manage_policy: true,
    read_only_token: false,
  },
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    document.cookie = "rl_csrf=; Max-Age=0; path=/";
  });

  it("logs in without CSRF and validates response schema", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(mePayload));
    vi.stubGlobal("fetch", fetchMock);
    const me = await api.login("demo@reviewlens.local", "password");
    expect(me.demo_mode).toBe(true);
    const call = fetchMock.mock.calls[0];
    expect(call[0]).toBe("/api/v1/auth/login");
    const init = call[1] as RequestInit;
    expect(init.credentials).toBe("include");
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBeUndefined();
    expect(() => MeSchema.parse({ ...mePayload, demo_mode: "yes" })).toThrow();
  });

  it("adds CSRF header from cookie on mutations", async () => {
    document.cookie = "rl_csrf=csrf%20token; path=/";
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ finding_id: "f1", status: "dismissed", run_gate_state: "pass", run_gate_reason: "ok" }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const result = await api.decideFinding("f1", "dismiss", "reason");
    expect(result.status).toBe("dismissed");
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("csrf token");
  });

  it("parses structured API errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(
          {
            error: {
              code: "preview_invalid_or_expired",
              message: "Preview token is invalid or expired.",
              request_id: "req-1",
              details: {},
            },
          },
          400,
        ),
      ),
    );
    await expect(api.publishReview("r1", "token")).rejects.toMatchObject({
      name: "ApiError",
      status: 400,
      code: "preview_invalid_or_expired",
      requestId: "req-1",
    });
  });

  it("retries once after refresh when session auth is stale", async () => {
    document.cookie = "rl_csrf=csrf; path=/";
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ error: { code: "unauthorized", message: "expired" } }, 401))
      .mockResolvedValueOnce(jsonResponse({ ...mePayload, csrf_token: "new" }))
      .mockResolvedValueOnce(jsonResponse(mePayload));
    vi.stubGlobal("fetch", fetchMock);
    const me = await api.getMe();
    expect(me.user.email).toBe("demo@reviewlens.local");
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/auth/refresh");
  });

  it("maps network failures to ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed")));
    await expect(api.getMe()).rejects.toBeInstanceOf(ApiError);
  });
});
