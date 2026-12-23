import { act, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ProtectedRoute from "../components/ProtectedRoute";
import Login from "../pages/Login";
import { useAuth } from "../stores/auth";

function open(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="*" element={<ProtectedRoute><div>dashboard</div></ProtectedRoute>} />
      </Routes>
    </MemoryRouter>,
  );
}

const reply = (status: number, body: unknown = {}) => ({
  ok: status < 300, status, statusText: `HTTP ${status}`, json: async () => body,
});

/** Answers /auth/refresh with each status in turn, everything else with 200. */
function server(...refreshStatuses: number[]) {
  const fetchMock = vi.fn(async (url: string) =>
    url === "/auth/refresh" ? reply(refreshStatuses.shift() ?? 401, { access_token: "tok-new" }) : reply(200));
  vi.stubGlobal("fetch", fetchMock);
  return () => fetchMock.mock.calls.filter(([url]) => url === "/auth/refresh").length;
}

describe("page load without a token in memory", () => {
  beforeEach(() => useAuth.setState({ token: null, email: "me@x.com", profile: null }));
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    useAuth.setState({ token: null, email: null, profile: null });
  });

  it.each(["/", "/login"])("restores the session from the refresh cookie at %s", async (path) => {
    const refreshes = server(200);
    open(path);
    expect(screen.queryByText("dashboard")).toBeNull();
    expect(await screen.findByText("dashboard")).toBeInTheDocument();
    expect(useAuth.getState().token).toBe("tok-new");
    expect(refreshes()).toBe(1);
  });

  it("shows the login form when the session has ended", async () => {
    server(401);
    open("/");
    expect(await screen.findByLabelText(/password/i)).toBeInTheDocument();
    expect(useAuth.getState().email).toBeNull();
  });

  it("keeps trying while the server restarts instead of signing out", async () => {
    vi.useFakeTimers();
    const refreshes = server(502, 200);
    open("/");
    await act(() => vi.advanceTimersByTimeAsync(100));
    expect(screen.queryByLabelText(/password/i)).toBeNull();
    expect(useAuth.getState().email).toBe("me@x.com");
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(screen.getByText("dashboard")).toBeInTheDocument();
    expect(refreshes()).toBe(2);
  });

  it("goes straight to login for a visitor who never signed in", async () => {
    useAuth.setState({ email: null });
    const refreshes = server(200);
    open("/");
    expect(await screen.findByLabelText(/password/i)).toBeInTheDocument();
    expect(refreshes()).toBe(0);
  });

  it("takes turns with other tabs, which share the one-use refresh cookie", async () => {
    const request = vi.fn((_name: string, run: () => Promise<unknown>) => run());
    vi.stubGlobal("navigator", { ...navigator, locks: { request } });
    server(200);
    open("/");
    await screen.findByText("dashboard");
    expect(request).toHaveBeenCalledTimes(1);
  });
});
