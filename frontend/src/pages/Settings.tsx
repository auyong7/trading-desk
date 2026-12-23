import { useEffect, useState } from "react";
import { api, errorText } from "../api/client";
import AiSettingsPanel from "../components/settings/AiSettingsPanel";
import AutoExecutePanel from "../components/settings/AutoExecutePanel";
import BrokerSettingsPanel from "../components/settings/BrokerSettingsPanel";
import ChangePasswordPanel from "../components/settings/ChangePasswordPanel";
import ProfilePanel from "../components/settings/ProfilePanel";
import ScheduledJobsPanel from "../components/settings/ScheduledJobsPanel";
import SessionsPanel from "../components/settings/SessionsPanel";
import TwoFactorPanel from "../components/settings/TwoFactorPanel";
import { SettingStatus } from "../components/settings/common";
import { useAuth } from "../stores/auth";
import { useT } from "../i18n";

export default function Settings() {
  const { profile } = useAuth();
  const t = useT();

  // Shared with all three admin panels below — a single GET /settings/system
  // fetch instead of three independent ones, so they always agree on the
  // current settings list.
  const [settings, setSettings] = useState<SettingStatus[] | null>(null);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const reloadSettings = async () => {
    try {
      setSettings(await api.get<SettingStatus[]>("/settings/system"));
    } catch (err) {
      setSettingsError(errorText(err));
    }
  };
  // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: fetches the shared settings list once admin status is known, which requires a state update once the request resolves
  useEffect(() => { if (profile?.is_admin) reloadSettings(); }, [profile?.is_admin]);

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="space-y-4 self-start">
          <ProfilePanel />
          <SessionsPanel />
        </div>

        <div className="space-y-4">
          <ChangePasswordPanel />
        </div>

        <div className="space-y-4">
          <TwoFactorPanel t={t} />
        </div>
      </div>
      {profile?.is_admin && (
        <>
          <hr className="border-zinc-800" />
          <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-2">
            <div className="space-y-4">
              <BrokerSettingsPanel t={t} settings={settings} settingsError={settingsError}
                                   reloadSettings={reloadSettings} />
              <AiSettingsPanel t={t} settings={settings} settingsError={settingsError}
                              reloadSettings={reloadSettings} />
            </div>
            <div className="space-y-4">
              <ScheduledJobsPanel t={t} settings={settings} reloadSettings={reloadSettings} />
              <AutoExecutePanel t={t} settings={settings} reloadSettings={reloadSettings} />
            </div>
          </div>
        </>
      )}
    </div>
  );
}

