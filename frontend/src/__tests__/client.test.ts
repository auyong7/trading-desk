import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, loginRequest } from "../api/client";
import { useAuth } from "../stores/auth";

function mockFetch(status: number, body: unknown) {
  return vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    statusText: `HTTP ${status}`,
    json: async () => body,
  });
}

describe("api client", () => {
  beforeEach(() => {
    useAuth.setState({ token: "tok-123", email: "a@b.c" });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    useAuth.setState({ token: null, email: null });
  });

  it("sends the bearer token", async () => {
    const fetchMock = mockFetch(200, { ok: true });
    vi.stubGlobal("fetch", fetchMock);
    await api.get("/data/universe");
    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers.Authorization).toBe("Bearer tok-123");
  });

  it("logs out on 401 when the refresh attempt also fails", async () => {
    vi.stubGlobal("fetch", mockFetch(401, { detail: "expired" }));
    await expect(api.get("/data/universe")).rejects.toBeInstanceOf(ApiError);
    expect(useAuth.getState().token).toBeNull();
  });

  it("silently refreshes on 401 and retries once", async () => {
    useAuth.setState({ token: "expired", email: "a@b.c" });
    const responses = [
      { ok: false, status: 401, statusText: "HTTP 401", json: async () => ({ detail: "expired" }) },
      { ok: true, status: 200, statusText: "OK", json: async () => ({ access_token: "tok-new" }) },
      { ok: true, status: 200, statusText: "OK", json: async () => ({ ok: true }) },
    ];
    const fetchMock = vi.fn().mockImplementation(async () => responses.shift());
    vi.stubGlobal("fetch", fetchMock);

    const result = await api.get<{ ok: boolean }>("/data/universe");
    expect(result.ok).toBe(true);
    expect(fetchMock.mock.calls[1][0]).toBe("/auth/refresh");
    expect(useAuth.getState().token).toBe("tok-new");
    // retried request carries the renewed token
    expect(fetchMock.mock.calls[2][1].headers.Authorization).toBe("Bearer tok-new");
  });

  it("logs out when refresh also fails", async () => {
    useAuth.setState({ token: "expired", email: "a@b.c" });
    vi.stubGlobal("fetch", mockFetch(401, { detail: "expired" }));
    await expect(api.get("/data/universe")).rejects.toThrow();
    expect(useAuth.getState().token).toBeNull();
  });

  it("keeps the session on non-auth errors and surfaces detail", async () => {
    vi.stubGlobal("fetch", mockFetch(503, { detail: "AI layer disabled" }));
    try {
      await api.get("/ai/daily-brief");
      expect.unreachable();
    } catch (e) {
      expect(e).toBeInstanceOf(ApiError);
      expect((e as ApiError).status).toBe(503);
      expect((e as ApiError).detail).toBe("AI layer disabled");
    }
    expect(useAuth.getState().token).toBe("tok-123");
  });

  it("posts JSON bodies", async () => {
    const fetchMock = mockFetch(200, {});
    vi.stubGlobal("fetch", fetchMock);
    await api.post("/ai/trade-setup", { symbol: "NVDA" });
    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual({ symbol: "NVDA" });
  });
});

describe("loginRequest", () => {
  afterEach(() => vi.restoreAllMocks());

  it("uses OAuth2 form encoding and returns the token", async () => {
    const fetchMock = mockFetch(200, { access_token: "jwt-1", mfa_required: false });
    vi.stubGlobal("fetch", fetchMock);
    const tokens = await loginRequest("a@b.c", "pw");
    expect(tokens.access_token).toBe("jwt-1");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/auth/login");
    expect(init.credentials).toBe("same-origin");
    expect(init.headers["Content-Type"]).toBe("application/x-www-form-urlencoded");
    expect(String(init.body)).toContain("username=a%40b.c");
  });

  it("throws ApiError with backend detail on bad credentials", async () => {
    vi.stubGlobal("fetch", mockFetch(401, { detail: "Incorrect email or password" }));
    await expect(loginRequest("a@b.c", "bad")).rejects.toThrow("Incorrect email or password");
  });
});
