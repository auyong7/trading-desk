import { create } from "zustand";
import { persist } from "zustand/middleware";

export type Theme = "dark" | "light";
export type Language = "en" | "zh-TW";

interface UiState {
  theme: Theme;
  language: Language;
  sidebarCollapsed: boolean;
  alertsSeenAt: string | null;
  toggleTheme: () => void;
  toggleLanguage: () => void;
  setLanguage: (language: Language) => void;
  toggleSidebar: () => void;
  markAlertsSeen: () => void;
}

/** Dark is the default (no class); `light` on <html> flips the palette (index.css). */
export function applyTheme(theme: Theme) {
  document.documentElement.classList.toggle("light", theme === "light");
}

const PAGE_TITLES: Record<Language, string> = { en: "Trading Desk", "zh-TW": "美股操盤台" };

/** Mirrors the language onto <html lang> and the page title — index.html's
 * static <title> can't be per-locale since one SPA build serves both. */
export function applyLanguage(language: Language) {
  document.documentElement.lang = language === "zh-TW" ? "zh-Hant-TW" : "en";
  document.title = PAGE_TITLES[language];
}

export const useUi = create<UiState>()(
  persist(
    (set) => ({
      theme: "dark",
      language: "en",
      sidebarCollapsed: false,
      alertsSeenAt: null,
      toggleTheme: () =>
        set((s) => {
          const theme: Theme = s.theme === "dark" ? "light" : "dark";
          applyTheme(theme);
          return { theme };
        }),
      toggleLanguage: () =>
        set((s) => {
          const language: Language = s.language === "en" ? "zh-TW" : "en";
          applyLanguage(language);
          return { language };
        }),
      setLanguage: (language) => set(() => {
        applyLanguage(language);
        return { language };
      }),
      toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
      markAlertsSeen: () => set({ alertsSeenAt: new Date().toISOString() }),
    }),
    { name: "tp-ui" },
  ),
);
