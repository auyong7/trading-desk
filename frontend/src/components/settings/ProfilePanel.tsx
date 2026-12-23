import { useRef, useState } from "react";
import { Section, ErrorNote } from "../ui";
import { api, errorText, uploadAvatar } from "../../api/client";
import { useAuth } from "../../stores/auth";
import { useT } from "../../i18n";
import { Feedback, IDLE_FEEDBACK } from "./common";

export default function ProfilePanel() {
  const { email, profile } = useAuth();
  const t = useT();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [avatarBusy, setAvatarBusy] = useState(false);
  const [avatarFeedback, setAvatarFeedback] = useState<Feedback>(IDLE_FEEDBACK);

  const onAvatarChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setAvatarFeedback(IDLE_FEEDBACK);
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
      setAvatarFeedback({ status: "error", message: t.settingsPage.avatar.invalidType });
      return;
    }
    if (file.size > 2 * 1024 * 1024) {
      setAvatarFeedback({ status: "error", message: t.settingsPage.avatar.tooLarge });
      return;
    }
    setAvatarBusy(true);
    try {
      await uploadAvatar(file);
      await useAuth.getState().loadProfile();
      setAvatarFeedback({ status: "success", message: t.settingsPage.avatar.uploadSuccess });
    } catch (err) {
      setAvatarFeedback({ status: "error", message: errorText(err) });
    } finally {
      setAvatarBusy(false);
    }
  };

  const onRemoveAvatar = async () => {
    setAvatarFeedback(IDLE_FEEDBACK);
    setAvatarBusy(true);
    try {
      await api.del("/auth/avatar");
      await useAuth.getState().loadProfile();
      setAvatarFeedback({ status: "success", message: t.settingsPage.avatar.removeSuccess });
    } catch (err) {
      setAvatarFeedback({ status: "error", message: errorText(err) });
    } finally {
      setAvatarBusy(false);
    }
  };

  return (
  <Section title={t.settingsPage.title}>
    <dl className="mb-3 flex items-center gap-3">
      <dt className="w-16 shrink-0 text-[11px] font-semibold tracking-wide text-zinc-500">{t.settingsPage.accountLabel}</dt>
      <dd className="text-sm text-emerald-400">{email}</dd>
    </dl>
    <p className="mb-2 text-[11px] font-semibold tracking-wide text-zinc-500">
      {t.settingsPage.avatar.title}
    </p>
    <div className="flex items-start gap-3">
      <div className="flex w-16 shrink-0 items-center justify-center">
        <div className="flex h-12 w-12 items-center justify-center overflow-hidden rounded-full bg-emerald-500/20 text-sm font-semibold text-emerald-400">
          {profile?.avatar_url ? (
            <img src={profile.avatar_url} alt="" className="h-full w-full object-cover" />
          ) : (
            (email ?? "?").charAt(0).toUpperCase()
          )}
        </div>
      </div>
      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        className="hidden"
        onChange={onAvatarChange}
      />
      <div className="flex flex-col gap-2">
        <button type="button" disabled={avatarBusy} onClick={() => fileInputRef.current?.click()} className="btn">
          {avatarBusy ? t.settingsPage.avatar.uploading : t.settingsPage.avatar.uploadButton}
        </button>
        {profile?.avatar_url && (
          <button type="button" disabled={avatarBusy} onClick={onRemoveAvatar} className="btn-danger">
            {t.settingsPage.avatar.removeButton}
          </button>
        )}
      </div>
    </div>
    {avatarFeedback.status === "error" && <ErrorNote text={avatarFeedback.message ?? ""} className="mt-2" />}
    {avatarFeedback.status === "success" && (
      <div role="status" className="mt-2 text-xs text-emerald-400">{avatarFeedback.message}</div>
    )}
  </Section>
  );
}
