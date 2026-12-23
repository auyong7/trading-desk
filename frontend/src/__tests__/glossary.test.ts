import { describe, expect, it } from "vitest";
import { glossaryDef, glossaryTerm, slugify, type GlossaryEntry } from "../content/glossary";

describe("glossaryTerm / glossaryDef", () => {
  const translated: GlossaryEntry = {
    term: "Stop Loss",
    def: "An order that exits a position once it falls below a set price.",
    termZh: "停損",
    defZh: "當價格跌破設定價位時，自動出場的委託單。",
  };
  const untranslated: GlossaryEntry = {
    term: "Alpha",
    def: "Return in excess of a benchmark.",
  };

  it("returns the Chinese term/def when present and lang is zh-TW", () => {
    expect(glossaryTerm(translated, "zh-TW")).toBe("停損");
    expect(glossaryDef(translated, "zh-TW")).toBe("當價格跌破設定價位時，自動出場的委託單。");
  });

  it("falls back to English when no Chinese translation exists yet, even in zh-TW mode", () => {
    expect(glossaryTerm(untranslated, "zh-TW")).toBe("Alpha");
    expect(glossaryDef(untranslated, "zh-TW")).toBe("Return in excess of a benchmark.");
  });

  it("always returns English when lang is en, regardless of Chinese fields", () => {
    expect(glossaryTerm(translated, "en")).toBe("Stop Loss");
    expect(glossaryDef(translated, "en")).toBe(
      "An order that exits a position once it falls below a set price.",
    );
  });
});

describe("slugify", () => {
  it("stays keyed off the English term regardless of language", () => {
    expect(slugify("Stop Loss")).toBe("stop-loss");
  });
});
