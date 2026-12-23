import { Section, ErrorNote } from "../ui";
import { useT } from "../../i18n";
import { SettingStatus, IDLE_FEEDBACK, currentSelectValue } from "./common";
import { SettingRow } from "./SettingRow";
import GoLiveForm from "./GoLiveForm";
import { useSettingRowActions } from "./useSettingRowActions";

const BROKER_KEYS = ["ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPACA_PAPER"];

export default function BrokerSettingsPanel({ t, settings, settingsError, reloadSettings }: {
  t: ReturnType<typeof useT>;
  settings: SettingStatus[] | null;
  settingsError: string | null;
  reloadSettings: () => Promise<void>;
}) {
  const { drafts, setDrafts, busyKey, rowFeedback, revealKeys, setRevealKeys, save, clear } =
    useSettingRowActions(t, reloadSettings);

  const mode = settings?.find((s) => s.key === "ALPACA_PAPER");
  const goingLive = mode !== undefined && drafts.ALPACA_PAPER === "false"
    && currentSelectValue("ALPACA_PAPER", mode.value) === "true";

  return (
    <Section title={t.settingsPage.brokerSettings.title} className="!h-auto">
      <p className="mb-2 text-[11px] text-zinc-500">{t.settingsPage.brokerSettings.hint}</p>
      {settingsError && <ErrorNote text={settingsError} />}
      {(settings ?? []).filter((s) => BROKER_KEYS.includes(s.key)).map((s) => (
        <SettingRow key={s.key} t={t} s={s} drafts={drafts} setDrafts={setDrafts} busyKey={busyKey}
                    revealKeys={revealKeys} setRevealKeys={setRevealKeys}
                    feedback={rowFeedback[s.key] ?? IDLE_FEEDBACK} save={save} clear={clear}
                    saveDisabled={goingLive && s.key === "ALPACA_PAPER"} />
      ))}
      {goingLive && (
        <GoLiveForm t={t} onDone={async () => {
          setDrafts((d) => ({ ...d, ALPACA_PAPER: "" }));
          await reloadSettings();
        }} />
      )}
    </Section>
  );
}
