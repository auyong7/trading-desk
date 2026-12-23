import { useState } from "react";
import { GLOSSARY, GlossaryEntry, glossaryDef, glossaryTerm, slugify } from "../content/glossary";
import { Empty, Section } from "../components/ui";
import { useT, Language } from "../i18n";
import { useUi } from "../stores/ui";

function firstLetter(term: string): string {
  const c = term.trim()[0]?.toUpperCase() ?? "#";
  return /[A-Z]/.test(c) ? c : "#";
}

function displayTerm(e: GlossaryEntry, language: Language): string {
  if (language !== "zh-TW") return e.term;
  if (!e.termZh || e.termZh === e.term) return e.term;
  const primary = e.term.split(" (")[0].trim().toLowerCase();
  let gloss: string;
  // Some zh entries already embed the English term/acronym as their own
  // prefix (e.g. "Alpha（超額報酬）", for a term with no natural Chinese
  // label) — pull out just the Chinese remainder rather than repeating the
  // English term twice.
  const leadingLatin = e.termZh.match(/^([A-Za-z0-9&/.-]+(?:\s[A-Za-z0-9&/.-]+)*)\s*[（(]([^（）()]*)[）)]\s*$/);
  if (leadingLatin && leadingLatin[1].trim().toLowerCase() === primary) {
    gloss = leadingLatin[2].trim();
  } else {
    // Others repeat the English term/acronym in their own trailing "（…）"
    // (e.g. "賣價（Ask）") — redundant once the English term is already
    // shown as the prefix here, so drop just that trailing parenthetical.
    gloss = e.termZh.replace(/[（(]([^（）()]*)[）)]\s*$/, (full, inner: string) => {
      const innerLower = inner.trim().toLowerCase();
      return innerLower === e.term.toLowerCase() || innerLower === primary ? "" : full;
    }).trim();
  }
  // 「」 (not （）) for the outer English/Chinese pairing, so it reads
  // distinctly from any （）already inside the English term itself (e.g.
  // "Avg Cost (Average Cost)") or inside the Chinese gloss.
  return `${e.term}「${gloss}」`;
}

export default function Glossary() {
  const t = useT();
  const language = useUi((s) => s.language);
  const [filter, setFilter] = useState("");
  const q = filter.trim().toLowerCase();
  const entries = GLOSSARY.filter(
    (e) =>
      !e.hidden &&
      (!q ||
        e.term.toLowerCase().includes(q) ||
        e.def.toLowerCase().includes(q) ||
        glossaryTerm(e, language).toLowerCase().includes(q) ||
        glossaryDef(e, language).toLowerCase().includes(q)),
  );

  const sorted = [...entries].sort((a, b) =>
    new Intl.Collator(language === "zh-TW" ? "zh-TW" : "en", { sensitivity: "base" })
      .compare(glossaryTerm(a, language), glossaryTerm(b, language)));
  const groups = new Map<string, typeof entries>();
  for (const e of sorted) {
    // Chinese has no useful A–Z index. Its locale collation already gives a
    // natural reading order, so render one continuous section in zh-TW.
    const letter = language === "zh-TW" ? "詞彙" : firstLetter(e.term);
    groups.set(letter, [...(groups.get(letter) ?? []), e]);
  }
  const letters = [...groups.keys()];

  return (
    <div className="space-y-4">
      <Section
        title={t.glossaryPage.title(entries.length)}
        right={
          <input
            className="input w-56"
            placeholder={t.glossaryPage.filterPlaceholder}
            aria-label={t.glossaryPage.filterAria}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        }
      >
        {entries.length === 0 ? (
          <Empty text={t.glossaryPage.noMatch(filter)} />
        ) : (
          <>
            {language !== "zh-TW" && <div className="mb-4 flex flex-wrap gap-1">
              {letters.map((l) => (
                <a key={l} href={`#glossary-${l}`}
                   className="flex h-6 w-6 items-center justify-center rounded text-[11px]
                              font-semibold text-zinc-400 hover:bg-zinc-800 hover:text-emerald-400">
                  {l}
                </a>
              ))}
            </div>}
            <div className="space-y-6">
              {letters.map((l) => (
                <div key={l} id={`glossary-${l}`} className="scroll-mt-4">
                  <div className="mb-2 border-b border-zinc-800 pb-1 text-sm font-bold text-zinc-100">
                    {l}
                  </div>
                  <dl className="grid grid-cols-1 gap-x-8 gap-y-3 md:grid-cols-2">
                    {groups.get(l)!.map((e) => (
                      <div key={e.term} id={slugify(e.term)} className="scroll-mt-4">
                        <dt className="text-sm font-semibold text-emerald-400">{displayTerm(e, language)}</dt>
                        <dd className="text-xs leading-relaxed text-zinc-400">{glossaryDef(e, language)}</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              ))}
            </div>
          </>
        )}
        <p className="mt-4 text-[11px] text-zinc-600">{t.glossaryPage.footerNote}</p>
      </Section>
    </div>
  );
}
