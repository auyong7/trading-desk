import { beforeEach, describe, expect, it, vi } from "vitest";
import { useAuth } from "../stores/auth";

vi.mock("../api/client", () => ({
  api: { get: vi.fn() },
}));

describe("useAuth.loadProfile", () => {
  beforeEach(() => {
    useAuth.setState({ token: "tok", email: "me@x.com", profile: null });
  });

  it("populates profile from GET /auth/me", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockResolvedValue({ id: 1, email: "me@x.com", avatar_url: null, is_admin: false });

    await useAuth.getState().loadProfile();

    expect(useAuth.getState().profile).toEqual({ id: 1, email: "me@x.com", avatar_url: null, is_admin: false });
  });

  it("leaves profile null if the request fails", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockRejectedValue(new Error("network"));

    await useAuth.getState().loadProfile();

    expect(useAuth.getState().profile).toBeNull();
  });

  it("clears profile on logout", () => {
    useAuth.setState({ profile: { id: 1, email: "me@x.com", avatar_url: null, is_admin: false } });
    useAuth.getState().logout();
    expect(useAuth.getState().profile).toBeNull();
  });
});

describe("useAuth storage", () => {
  const stored = () => localStorage.getItem("tp-auth") ?? "";

  it("never writes the access token to localStorage", () => {
    useAuth.getState().login("SECRET-TOKEN", "me@x.com");
    useAuth.getState().setTokens("SECRET-TOKEN-2");
    expect(stored()).toContain("me@x.com");
    expect(stored()).not.toContain("SECRET-TOKEN");
  });

  it("removes a token saved by an earlier version", async () => {
    useAuth.setState({ token: null });
    localStorage.setItem("tp-auth", JSON.stringify({
      state: { token: "OLD-TOKEN", email: "me@x.com", profile: null }, version: 0,
    }));
    await useAuth.persist.rehydrate();
    expect(useAuth.getState().token).toBeNull();
    expect(useAuth.getState().email).toBe("me@x.com");
    expect(stored()).not.toContain("OLD-TOKEN");
  });
});
