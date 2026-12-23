export interface SettingStatus {
  key: string;
  configured: boolean;
  has_db_row: boolean;
  value: string | null;
  masked_value: string | null;
  updated_at: string | null;
  updated_by: string | null;
}

export interface AutoExecuteStatus {
  enabled: boolean;
  paper_mode: boolean;
  ai_configured: boolean;
}

/** Shared feedback shape for every busy/success/error section on this page
 * (avatar, change-password, sessions, per-row system settings) — previously
 * each section had its own ad-hoc combination of boolean/string state. */
export type Feedback = { status: "idle" | "success" | "error"; message?: string };
export const IDLE_FEEDBACK: Feedback = { status: "idle" };

// The stored value for ALPACA_PAPER can be "1"/"true"/"yes"/"on" (anything
// get_effective_bool treats as true) — normalize to the option value
// ("true"/"false") so the matching button highlights regardless of which
// spelling is in the DB.
export const currentSelectValue = (key: string, value: string | null): string => {
  if (key === "AI_PROVIDER") {
    return value?.trim().toLowerCase() === "openai" ? "openai" : "anthropic";
  }
  if (key === "ALPACA_PAPER") {
    return value && ["1", "true", "yes", "on"].includes(value.trim().toLowerCase()) ? "true" : "false";
  }
  return value ?? "";
};
