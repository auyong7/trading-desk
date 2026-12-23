import { useState } from "react";
import { api, errorText } from "../../api/client";
import { useT } from "../../i18n";
import { Feedback, IDLE_FEEDBACK } from "./common";

/** Save/clear/draft/reveal state for one panel's generic key rows — shared
 * by BrokerSettingsPanel and AiSettingsPanel so the row-editing logic isn't
 * duplicated between them. */
export function useSettingRowActions(t: ReturnType<typeof useT>, reloadSettings: () => Promise<void>) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [rowFeedback, setRowFeedback] = useState<Record<string, Feedback>>({});
  const [revealKeys, setRevealKeys] = useState<Record<string, boolean>>({});

  const save = async (key: string, valueOverride?: string) => {
    const value = valueOverride ?? drafts[key];
    if (!value) return;
    setBusyKey(key);
    setRowFeedback((f) => ({ ...f, [key]: IDLE_FEEDBACK }));
    try {
      await api.put(`/settings/system/${key}`, { value });
      setDrafts((d) => ({ ...d, [key]: "" }));
      await reloadSettings();
      setRowFeedback((f) => ({ ...f, [key]: { status: "success", message: t.settingsPage.systemSettings.saved } }));
    } catch (err) {
      setRowFeedback((f) => ({ ...f, [key]: { status: "error", message: errorText(err) } }));
    } finally {
      setBusyKey(null);
    }
  };

  const clear = async (key: string) => {
    setBusyKey(key);
    setRowFeedback((f) => ({ ...f, [key]: IDLE_FEEDBACK }));
    try {
      await api.del(`/settings/system/${key}`);
      await reloadSettings();
      setRowFeedback((f) => ({ ...f, [key]: { status: "success", message: t.settingsPage.systemSettings.cleared } }));
    } catch (err) {
      setRowFeedback((f) => ({ ...f, [key]: { status: "error", message: errorText(err) } }));
    } finally {
      setBusyKey(null);
    }
  };

  return { drafts, setDrafts, busyKey, rowFeedback, revealKeys, setRevealKeys, save, clear };
}
