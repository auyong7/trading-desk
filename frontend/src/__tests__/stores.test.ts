import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAuth } from "../stores/auth";
import { useUi } from "../stores/ui";
import { useWatchlists } from "../stores/watchlist";

function mockFetch(status: number, body: unknown) {
  return vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    statusText: `HTTP ${status}`,
    json: async () => body,
  });
}

describe("auth store", () => {
  beforeEach(() => useAuth.setState({ token: null, email: null }));

  it("stores and clears credentials", () => {
    useAuth.getState().login("tok", "me@x.com");
    expect(useAuth.getState().token).toBe("tok");
    expect(useAuth.getState().email).toBe("me@x.com");
    useAuth.getState().logout();
    expect(useAuth.getState().token).toBeNull();
    expect(useAuth.getState().email).toBeNull();
  });
});

describe("watchlist store", () => {
  beforeEach(() =>
    useWatchlists.setState({ lists: { Default: ["SPY"] }, active: "Default" }));

  it("adds symbols uppercase and deduplicated", () => {
    const s = useWatchlists.getState();
    s.addSymbol("aapl");
    s.addSymbol("AAPL");
    expect(useWatchlists.getState().lists.Default).toEqual(["SPY", "AAPL"]);
  });

  it("removes symbols", () => {
    useWatchlists.getState().removeSymbol("SPY");
    expect(useWatchlists.getState().lists.Default).toEqual([]);
  });

  it("creates, activates, and deletes lists — never deleting the last one", () => {
    const s = useWatchlists.getState();
    s.createList("Tech");
    expect(useWatchlists.getState().active).toBe("Tech");
    useWatchlists.getState().addSymbol("NVDA");
    expect(useWatchlists.getState().lists.Tech).toEqual(["NVDA"]);
    useWatchlists.getState().deleteList("Tech");
    expect(useWatchlists.getState().active).toBe("Default");
    useWatchlists.getState().deleteList("Default"); // last list — refused
    expect(Object.keys(useWatchlists.getState().lists)).toEqual(["Default"]);
  });

  it("ignores duplicate or empty list names", () => {
    const s = useWatchlists.getState();
    s.createList("  ");
    s.createList("Default");
    expect(Object.keys(useWatchlists.getState().lists)).toEqual(["Default"]);
  });

  it("reorders symbols in the active list and syncs to the backend", () => {
    useWatchlists.setState({ lists: { Default: ["SPY", "AAPL", "NVDA"] }, active: "Default" });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200, statusText: "OK",
      json: async () => ({ name: "Default", symbols: ["NVDA", "SPY", "AAPL"] }),
    });
    vi.stubGlobal("fetch", fetchMock);

    useWatchlists.getState().reorderSymbols(["NVDA", "SPY", "AAPL"]);

    expect(useWatchlists.getState().lists.Default).toEqual(["NVDA", "SPY", "AAPL"]);
    expect(fetchMock).toHaveBeenCalledWith(
      "/data/watchlists/Default/symbols/reorder",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({ symbols: ["NVDA", "SPY", "AAPL"] }),
      }),
    );
    vi.restoreAllMocks();
  });
});

describe("watchlist store — server load", () => {
  beforeEach(() => useWatchlists.setState({ lists: {}, active: "", loaded: false }));
  afterEach(() => vi.restoreAllMocks());

  it("hydrates lists and active from the backend", async () => {
    vi.stubGlobal("fetch", mockFetch(200, { lists: { Default: ["SPY"], Tech: ["NVDA"] } }));
    await useWatchlists.getState().load();
    expect(useWatchlists.getState().lists).toEqual({ Default: ["SPY"], Tech: ["NVDA"] });
    expect(useWatchlists.getState().active).toBe("Default");
    expect(useWatchlists.getState().loaded).toBe(true);
  });

  it("only fetches the list once (a second load() is a no-op)", async () => {
    const fetchMock = mockFetch(200, { lists: { Default: [] } });
    vi.stubGlobal("fetch", fetchMock);
    await useWatchlists.getState().load();
    await useWatchlists.getState().load();
    const listCalls = fetchMock.mock.calls.filter(([url]) => url === "/data/watchlists");
    expect(listCalls).toHaveLength(1);
  });

  it("leaves state as-is (not stuck loading forever) when the fetch fails", async () => {
    vi.stubGlobal("fetch", mockFetch(500, { detail: "boom" }));
    await useWatchlists.getState().load();
    expect(useWatchlists.getState().lists).toEqual({});
    expect(useWatchlists.getState().loaded).toBe(false);
  });
});

describe("watchlist store — legacy localStorage migration", () => {
  beforeEach(() => {
    useWatchlists.setState({ lists: {}, active: "", loaded: false });
    localStorage.clear();
  });
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("pushes leftover lists/symbols from a pre-backend browser to the server", async () => {
    localStorage.setItem("tp-watchlists", JSON.stringify({
      state: { lists: { Default: ["SPY", "AAPL"], Tech: ["NVDA", "AMD"] }, active: "Tech" },
    }));
    const fetchMock = mockFetch(200, { lists: { Default: ["SPY", "AAPL"] } });
    vi.stubGlobal("fetch", fetchMock);

    await useWatchlists.getState().load();

    expect(useWatchlists.getState().lists).toEqual({
      Default: ["SPY", "AAPL"], Tech: ["NVDA", "AMD"],
    });
    // migrated the net-new list and both of its symbols to the backend
    const posted = fetchMock.mock.calls.filter(
      ([url, init]) => String(url).startsWith("/data/watchlists") && init?.method === "POST");
    expect(posted.some(([url, init]) =>
      url === "/data/watchlists" && JSON.parse(init.body).name === "Tech")).toBe(true);
    expect(posted.some(([url, init]) =>
      url === "/data/watchlists/Tech/symbols" && JSON.parse(init.body).symbol === "NVDA")).toBe(true);
    // one-shot — the legacy key is gone so a later load() can't re-migrate it
    expect(localStorage.getItem("tp-watchlists")).toBeNull();
  });

  it("does not migrate (and still clears the key) when legacy data is just the seeded default", async () => {
    localStorage.setItem("tp-watchlists", JSON.stringify({
      state: { lists: { Default: ["SPY", "AAPL"] }, active: "Default" },
    }));
    vi.stubGlobal("fetch", mockFetch(200, { lists: { Default: ["SPY", "AAPL"] } }));

    await useWatchlists.getState().load();

    expect(useWatchlists.getState().lists).toEqual({ Default: ["SPY", "AAPL"] });
    expect(localStorage.getItem("tp-watchlists")).toBeNull();
  });

  it("is a no-op when there's no legacy key at all", async () => {
    vi.stubGlobal("fetch", mockFetch(200, { lists: { Default: ["SPY"] } }));
    await useWatchlists.getState().load();
    expect(useWatchlists.getState().lists).toEqual({ Default: ["SPY"] });
  });
});

describe("ui store", () => {
  beforeEach(() =>
    useUi.setState({ theme: "dark", language: "en", sidebarCollapsed: false, alertsSeenAt: null }));

  it("toggles the theme and mirrors it onto <html>", () => {
    useUi.getState().toggleTheme();
    expect(useUi.getState().theme).toBe("light");
    expect(document.documentElement.classList.contains("light")).toBe(true);
    useUi.getState().toggleTheme();
    expect(useUi.getState().theme).toBe("dark");
    expect(document.documentElement.classList.contains("light")).toBe(false);
  });

  it("toggles the language and mirrors it onto <html lang> and the page title", () => {
    useUi.getState().toggleLanguage();
    expect(useUi.getState().language).toBe("zh-TW");
    expect(document.documentElement.lang).toBe("zh-Hant-TW");
    expect(document.title).toBe("美股操盤台");
    useUi.getState().toggleLanguage();
    expect(useUi.getState().language).toBe("en");
    expect(document.documentElement.lang).toBe("en");
    expect(document.title).toBe("Trading Desk");
  });

  it("toggles sidebar collapse", () => {
    useUi.getState().toggleSidebar();
    expect(useUi.getState().sidebarCollapsed).toBe(true);
    useUi.getState().toggleSidebar();
    expect(useUi.getState().sidebarCollapsed).toBe(false);
  });

  it("records when alerts were last seen", () => {
    expect(useUi.getState().alertsSeenAt).toBeNull();
    useUi.getState().markAlertsSeen();
    const seen = useUi.getState().alertsSeenAt;
    expect(seen).not.toBeNull();
    expect(new Date(seen!).getTime()).not.toBeNaN();
  });
});
