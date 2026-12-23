import { Dispatch, SetStateAction } from "react";
import { ErrorNote } from "../ui";
import { useT } from "../../i18n";
import { SettingStatus, Feedback, currentSelectValue } from "./common";

// These two safety-relevant settings reset to an explicit safe value (not
// just "delete the row" — AI_RATE_LIMIT_PER_MINUTE's env fallback is 20, not
// the 5 users expect from "reset"), so Reset here always saves this value
// rather than clearing the DB row.
const RESET_DEFAULTS: Record<string, string> = {
  AI_RATE_LIMIT_PER_MINUTE: "5",
  ALPACA_PAPER: "true",
  AI_PROVIDER: "anthropic",
};

/** One editable row for a generic key/value system setting — used by both
 * BrokerSettingsPanel (Alpaca) and AiSettingsPanel (Anthropic/rate limit). */
export function SettingRow({ t, s, drafts, setDrafts, busyKey, revealKeys, setRevealKeys, feedback, save, clear, disabled, dropdownOptions, dropdownCurrent, defaultValue, saveDisabled }: {
  t: ReturnType<typeof useT>;
  s: SettingStatus;
  drafts: Record<string, string>;
  setDrafts: Dispatch<SetStateAction<Record<string, string>>>;
  busyKey: string | null;
  revealKeys: Record<string, boolean>;
  setRevealKeys: Dispatch<SetStateAction<Record<string, boolean>>>;
  feedback: Feedback;
  save: (key: string, valueOverride?: string) => void;
  clear: (key: string) => void;
  /** Greys out the whole row (e.g. the API key of the inactive AI provider). */
  disabled?: boolean;
  /** Renders a <select> of these models instead of a text input (AI_MODEL);
   * Reset saves `defaultValue`. */
  dropdownOptions?: { value: string; label: string }[];
  /** The model currently in effect, shown selected until the admin picks another. */
  dropdownCurrent?: string;
  defaultValue?: string;
  /** Blocks Save only (switching to live goes through GoLiveForm). */
  saveDisabled?: boolean;
}) {
  // A secret key's API response always has value=null (the plaintext never
  // leaves the backend) — that's a more reliable signal than a hardcoded key
  // list that would drift from the backend's _SECRET_KEYS.
  const isSecret = s.value === null;
  // Fixed choices for keys where free text invites human error (typo'd rate
  // limit, or an ALPACA_PAPER "0"/"1"/"true" mismatch that fails open to
  // live trading) — a dropdown of valid values replaces the text input.
  const selectOptions: { value: string; label: string }[] | undefined =
    s.key === "AI_RATE_LIMIT_PER_MINUTE"
      ? ["5", "10", "20", "30"].map((v) => ({ value: v, label: v }))
      : s.key === "ALPACA_PAPER"
        ? [
            { value: "true", label: t.settingsPage.systemSettings.alpacaPaperOption },
            { value: "false", label: t.settingsPage.systemSettings.alpacaLiveOption },
          ]
        : s.key === "AI_PROVIDER"
          ? [
              { value: "anthropic", label: t.settingsPage.systemSettings.aiProviderAnthropicOption },
              { value: "openai", label: t.settingsPage.systemSettings.aiProviderOpenAiOption },
            ]
          : undefined;

  return (
    <div className={`border-b border-zinc-800 py-2 last:border-0 ${disabled ? "opacity-50" : ""}`}>
      {dropdownOptions ? (
        <div className="flex flex-wrap items-center gap-3 pb-2 pt-2">
          <div className="text-xs text-zinc-400 sm:w-56 sm:shrink-0">{s.key}</div>
          <select
            aria-label={s.key}
            className="input min-w-0 flex-1"
            disabled={disabled}
            value={drafts[s.key] || dropdownCurrent || ""}
            onChange={(e) => setDrafts((d) => ({ ...d, [s.key]: e.target.value }))}
          >
            <option value="" disabled>{t.settingsPage.systemSettings.selectModelPlaceholder}</option>
            {dropdownOptions.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
          </select>
          <div className="ml-auto flex shrink-0 gap-2">
            <button type="button" className="btn" disabled={disabled || busyKey === s.key || !drafts[s.key]}
                    onClick={() => save(s.key)}>
              {t.settingsPage.systemSettings.save}
            </button>
            <button type="button" className="btn-danger" disabled={disabled || busyKey === s.key}
                    onClick={() => save(s.key, defaultValue)}>
              {t.settingsPage.systemSettings.reset}
            </button>
          </div>
        </div>
      ) : selectOptions ? (
        <div className="flex flex-wrap items-center gap-3 pb-2 pt-2">
          <div className="text-xs text-zinc-400 sm:w-56 sm:shrink-0">{s.key}</div>
          <div role="radiogroup" aria-label={s.key} className="flex flex-wrap gap-2">
            {selectOptions.map((opt) => {
              const selected = (drafts[s.key] || currentSelectValue(s.key, s.value)) === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  onClick={() => setDrafts((d) => ({ ...d, [s.key]: opt.value }))}
                  className={`inline-flex items-center gap-2 whitespace-nowrap rounded border px-3 py-1.5 text-xs outline-none transition-colors focus-visible:ring-2 focus-visible:ring-emerald-500/60 ${
                    selected
                      ? "border-emerald-500 bg-emerald-500/10 font-medium text-emerald-400"
                      : "border-zinc-700 text-zinc-400 hover:border-zinc-500 hover:text-zinc-200"
                  }`}
                >
                  {/* Radio dot — a filled ring marks the selected option so it
                      doesn't read as just another button. */}
                  <span aria-hidden="true" className={`flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-full border-2 ${
                    selected ? "border-emerald-500" : "border-zinc-600"
                  }`}>
                    {selected && <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />}
                  </span>
                  {opt.label}
                </button>
              );
            })}
          </div>
          <div className="ml-auto flex shrink-0 gap-2">
            <button type="button" className="btn" disabled={saveDisabled || busyKey === s.key || !drafts[s.key]}
                    onClick={() => save(s.key)}>
              {t.settingsPage.systemSettings.save}
            </button>
            <button type="button" className="btn-danger" disabled={busyKey === s.key}
                    onClick={() => save(s.key, RESET_DEFAULTS[s.key])}>
              {t.settingsPage.systemSettings.reset}
            </button>
          </div>
        </div>
      ) : (
      <>
      <div className="grid grid-cols-1 items-baseline gap-x-2 gap-y-0.5 sm:grid-cols-[14rem_1fr]">
        <div className="pt-2 text-xs text-zinc-400">{s.key}</div>
        <div className="break-all text-[11px] text-emerald-400">
          {isSecret ? (s.masked_value ?? t.settingsPage.systemSettings.unset)
                    : (s.value ?? t.settingsPage.systemSettings.unset)}
        </div>
      </div>
      <div className="mt-2 grid grid-cols-[1fr_auto] items-center gap-2 pb-2">
        <div className="relative min-w-0">
          <input
            type={isSecret && !revealKeys[s.key] ? "password" : "text"}
            aria-label={s.key}
            disabled={disabled}
            className="input w-full"
            placeholder={t.settingsPage.systemSettings.newValuePlaceholder}
            value={drafts[s.key] ?? ""}
            onChange={(e) => setDrafts((d) => ({ ...d, [s.key]: e.target.value }))}
          />
          {isSecret && (
            <button type="button" disabled={disabled}
                    className="absolute inset-y-0 right-2 text-[11px] text-zinc-500 hover:text-zinc-300"
                    onClick={() => setRevealKeys((r) => ({ ...r, [s.key]: !r[s.key] }))}>
              {revealKeys[s.key] ? t.settingsPage.systemSettings.hideValue : t.settingsPage.systemSettings.showValue}
            </button>
          )}
        </div>
        <div className="flex shrink-0 gap-2">
          <button type="button" className="btn" disabled={disabled || busyKey === s.key || !drafts[s.key]}
                  onClick={() => save(s.key)}>
            {t.settingsPage.systemSettings.save}
          </button>
          <button type="button" className="btn-danger" disabled={disabled || busyKey === s.key || !s.has_db_row}
                  onClick={() => clear(s.key)}>
            {t.settingsPage.systemSettings.reset}
          </button>
        </div>
      </div>
      </>
      )}
      {feedback.status === "error" && <ErrorNote text={feedback.message ?? ""} />}
      {feedback.status === "success" && (
        <div role="status" className="text-[11px] text-emerald-400">{feedback.message}</div>
      )}
    </div>
  );
}
