import { useEffect, useRef, useState } from "react";
import { LogOut } from "lucide-react";
import { useAuth } from "../stores/auth";
import { useT } from "../i18n";

/** Avatar button + dropdown (just Log out) — same open/close interaction
 * pattern as NotificationsBell (click-outside, Escape, fixed positioning so
 * it docks to the viewport's right edge regardless of where the avatar
 * itself sits in the header cluster). Settings lives in the left sidebar's
 * nav (see nav.ts), not here. */
export default function AccountMenu() {
  const { email, logout, profile } = useAuth();
  const t = useT();
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    const onClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  return (
    <div ref={wrapRef} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="true"
        aria-expanded={open}
        aria-label={t.accountMenu.openAria}
        className="focus-ring flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-transparent p-1 transition-colors hover:border-zinc-700"
      >
        <span className="flex h-full w-full items-center justify-center overflow-hidden rounded-full bg-emerald-500/20 text-[10px] font-semibold text-emerald-400">
          {profile?.avatar_url ? (
            <img src={profile.avatar_url} alt="" width={32} height={32} className="h-full w-full object-cover" />
          ) : (
            (email ?? "?").charAt(0).toUpperCase()
          )}
        </span>
      </button>

      {open && (
        <div className="fixed right-4 top-12 z-50 w-[5.7em] rounded border border-zinc-800 bg-zinc-950 p-1 shadow-lg">
          <button
            onClick={() => { setOpen(false); logout(); }}
            className="focus-ring flex w-full items-center justify-center gap-2 rounded-md bg-red-500/10 px-2 py-1.5 text-xs font-medium text-red-400 transition-colors hover:bg-red-500/20"
          >
            <LogOut size={14} aria-hidden="true" />
            {t.layout.logOut}
          </button>
        </div>
      )}
    </div>
  );
}
