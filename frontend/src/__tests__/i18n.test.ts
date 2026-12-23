import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { deepMerge } from "../i18n/merge";
import { useT } from "../i18n";
import { useUi } from "../stores/ui";

describe("deepMerge", () => {
  const base = {
    nav: { overview: "Overview", watchlist: "Watchlist" },
    layout: { logOut: "Log out" },
  };

  it("uses the override value where one is supplied", () => {
    const merged = deepMerge(base, { nav: { overview: "總覽" } });
    expect(merged.nav.overview).toBe("總覽");
  });

  it("falls back to the base value for keys the override omits, at any nesting level", () => {
    const merged = deepMerge(base, { nav: { overview: "總覽" } });
    expect(merged.nav.watchlist).toBe("Watchlist");
    expect(merged.layout.logOut).toBe("Log out");
  });

  it("returns the base object untouched when there is no override", () => {
    const merged = deepMerge(base, undefined);
    expect(merged).toEqual(base);
  });
});

describe("useT", () => {
  beforeEach(() => useUi.setState({ language: "en" }));

  it("returns English strings by default", () => {
    const { result } = renderHook(() => useT());
    expect(result.current.nav.overview).toBe("Overview");
  });

  it("returns Traditional Chinese strings once the language store switches", () => {
    useUi.getState().toggleLanguage();
    const { result } = renderHook(() => useT());
    expect(result.current.nav.overview).toBe("總覽");
  });

  it("still resolves interpolated (function-valued) entries after switching", () => {
    useUi.getState().toggleLanguage();
    const { result } = renderHook(() => useT());
    expect(result.current.layout.symbolNotFound("ZZZZ")).toBe("找不到「ZZZZ」。");
  });
});
