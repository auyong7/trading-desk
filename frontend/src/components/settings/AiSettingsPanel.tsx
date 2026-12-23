import { Section, ErrorNote } from "../ui";
import { useT } from "../../i18n";
import { SettingStatus, IDLE_FEEDBACK } from "./common";
import { SettingRow } from "./SettingRow";
import { useSettingRowActions } from "./useSettingRowActions";

// Display order of the AI Settings card (independent of the backend's key order).
const AI_GENERIC_KEYS = ["AI_RATE_LIMIT_PER_MINUTE", "AI_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AI_MODEL"];

// Models offered in the AI_MODEL dropdown per provider, cheapest first. `cost`
// is a relative 1-4 tier shown as $ signs; `tier` is a translated tag. Reset
// saves the provider's `default` model — not simply the first entry. Saving
// still makes a live 1-token call to the provider (see _validate_ai_model), so
// a retired id is rejected clearly.
type AiModel = { value: string; cost: 1 | 2 | 3 | 4; tier?: "cheapest" | "normal" | "best" | "superb" };
const AI_MODELS: Record<"anthropic" | "openai", { default: string; models: AiModel[] }> = {
  anthropic: {
    default: "claude-sonnet-5",
    models: [
      { value: "claude-haiku-4-5-20251001", cost: 1, tier: "cheapest" },
      { value: "claude-sonnet-5", cost: 2, tier: "normal" },
      { value: "claude-opus-5-5", cost: 3 },
      { value: "claude-fable-5-1", cost: 4 },
    ],
  },
  openai: {
    default: "gpt-5.6-terra",
    models: [
      { value: "gpt-5-2025-08-07", cost: 1, tier: "cheapest" },
      { value: "gpt-5.6-terra", cost: 2, tier: "normal" },
      { value: "gpt-5.6-sol", cost: 3, tier: "best" },
      { value: "gpt-6-astra", cost: 4, tier: "superb" },
    ],
  },
};
const modelLabel = (t: ReturnType<typeof useT>, m: AiModel) =>
  [m.value, m.tier && t.settingsPage.systemSettings.modelTier[m.tier], "$".repeat(m.cost)].filter(Boolean).join(" · ");

/** AI Settings: provider, API keys, model + rate limit generic rows —
 * ScheduledJobsPanel (below) is the separate card for the jobs that consume
 * them, and AutoExecutePanel is its own section for placing trades. */
export default function AiSettingsPanel({ t, settings, settingsError, reloadSettings }: {
  t: ReturnType<typeof useT>;
  settings: SettingStatus[] | null;
  settingsError: string | null;
  reloadSettings: () => Promise<void>;
}) {
  const { drafts, setDrafts, busyKey, rowFeedback, revealKeys, setRevealKeys, save, clear } =
    useSettingRowActions(t, reloadSettings);

  // Key/model rows follow the *saved* provider, not the unsaved radio pick:
  // the backend validates AI_MODEL against the saved provider, so switching
  // requires saving the provider first.
  const activeProvider = (settings?.find((s) => s.key === "AI_PROVIDER")?.value ?? "anthropic")
    .trim().toLowerCase() === "openai" ? "openai" : "anthropic";
  // Mirrors ai.base.effective_model(): no saved model, or one left over from the
  // other provider (Anthropic ids start with "claude"), means the provider's
  // default is what's actually used.
  const storedModel = (settings?.find((s) => s.key === "AI_MODEL")?.value ?? "").trim();
  const storedBelongs = storedModel !== "" && storedModel.toLowerCase().startsWith("claude") === (activeProvider === "anthropic");
  const currentModel = storedBelongs ? storedModel : AI_MODELS[activeProvider].default;
  const modelOptions = AI_MODELS[activeProvider].models.map((m) => ({ value: m.value, label: modelLabel(t, m) }));
  // A saved same-provider model that isn't in the list (e.g. typed before the
  // dropdown existed) is still what's in use — keep it selectable.
  if (!modelOptions.some((o) => o.value === currentModel)) modelOptions.push({ value: currentModel, label: currentModel });
  const inactiveKey = activeProvider === "openai" ? "ANTHROPIC_API_KEY" : "OPENAI_API_KEY";

  return (
    <Section title={t.settingsPage.aiSettings.title} className="!h-auto">
      <p className="mb-2 text-[11px] text-zinc-500">{t.settingsPage.aiSettings.hint}</p>
      {settingsError && <ErrorNote text={settingsError} />}
      {AI_GENERIC_KEYS.map((key) => settings?.find((s) => s.key === key)).flatMap((s) => (s ? [s] : [])).map((s) => (
        <SettingRow key={s.key} t={t} s={s} drafts={drafts} setDrafts={setDrafts} busyKey={busyKey}
                    revealKeys={revealKeys} setRevealKeys={setRevealKeys}
                    feedback={rowFeedback[s.key] ?? IDLE_FEEDBACK} save={save} clear={clear}
                    disabled={s.key === inactiveKey}
                    dropdownOptions={s.key === "AI_MODEL" ? modelOptions : undefined}
                    dropdownCurrent={s.key === "AI_MODEL" ? currentModel : undefined}
                    defaultValue={s.key === "AI_MODEL" ? AI_MODELS[activeProvider].default : undefined} />
      ))}
    </Section>
  );
}
