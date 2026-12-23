import { create } from "zustand";
import { persist } from "zustand/middleware";

// client.ts imports useAuth too; the cycle is safe because neither module
// touches the other's exports at load time, only inside functions.
import { api } from "../api/client";

export interface UserProfile {
  id: number;
  email: string;
  avatar_url: string | null;
  is_admin: boolean;
  preferred_language?: "en" | "zh-TW";
}

interface AuthState {
  token: string | null;
  email: string | null;
  profile: UserProfile | null;
  login: (token: string, email: string) => void;
  setTokens: (token: string) => void;
  setProfile: (profile: UserProfile | null) => void;
  loadProfile: () => Promise<void>;
  logout: () => void;
}

// The refresh token lives only in an httpOnly, SameSite=Strict cookie set by
// the backend (compliance audit 2026-09-20 P4-2) — it's never readable from
// JS, so it never enters this store or localStorage. The access token is kept
// in memory only (external audit 2026-12-22 SE-4): after a page load,
// ProtectedRoute gets a new one with the cookie. A stored email means "was
// signed in here", so there is a session worth restoring.
export const useAuth = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      email: null,
      profile: null,
      login: (token, email) => set({ token, email }),
      setTokens: (token) => set({ token }),
      setProfile: (profile) => set({ profile }),
      loadProfile: async () => {
        try {
          const profile = await api.get<UserProfile>("/auth/me");
          set({ profile });
          const { useUi } = await import("./ui");
          useUi.getState().setLanguage(profile.preferred_language ?? "en");
        } catch {
          /* best-effort — an expired/invalid token is handled by ProtectedRoute */
        }
      },
      logout: () => {
        // fire-and-forget server-side revocation — the refresh cookie rides
        // along automatically on this same-origin request
        try {
          fetch("/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => undefined);
        } catch {
          /* non-browser env (tests) — revocation is best-effort */
        }
        set({ token: null, email: null, profile: null });
      },
    }),
    {
      name: "tp-auth",
      partialize: ({ email, profile }) => ({ email, profile }),
      version: 1,  // version 0 also stored the token
      migrate: (stored) => {
        const { email, profile } = stored as AuthState;
        return { email, profile };
      },
    },
  ),
);
