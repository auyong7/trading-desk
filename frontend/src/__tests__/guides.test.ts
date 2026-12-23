import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { pickGuide, useGuide } from "../content/guides";
import { useUi } from "../stores/ui";

describe("pickGuide", () => {
  const en = { overview: { title: "Overview", body: "en-body" }, trade: { title: "Trade", body: "en-body" } };
  const zh = { overview: { title: "總覽", body: "zh-body" } };

  it("returns the Chinese entry when translated and lang is zh-TW", () => {
    expect(pickGuide("overview", "zh-TW", en, zh)).toEqual({ title: "總覽", body: "zh-body" });
  });

  it("falls back to the whole English entry when untranslated, even in zh-TW mode", () => {
    expect(pickGuide("trade", "zh-TW", en, zh)).toEqual({ title: "Trade", body: "en-body" });
  });

  it("always returns English when lang is en", () => {
    expect(pickGuide("overview", "en", en, zh)).toEqual({ title: "Overview", body: "en-body" });
  });
});

describe("useGuide", () => {
  beforeEach(() => useUi.setState({ language: "en" }));

  it("returns the Chinese overview guide once the language store switches", () => {
    useUi.getState().toggleLanguage();
    const { result } = renderHook(() => useGuide("overview"));
    expect(result.current.title).toBe("總覽");
  });
});
