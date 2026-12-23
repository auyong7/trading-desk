import {
  Activity, ArrowUpDown, BookOpen, Bot, FlaskConical, LayoutDashboard, ListChecks, LucideIcon,
  MessageSquare, NotebookPen, PieChart, ScanSearch, Settings, Sparkles, Wand2,
} from "lucide-react";
import { en } from "./i18n/en";

type NavKey = Exclude<keyof typeof en.nav, "groups">;
type NavGroupKey = keyof typeof en.nav.groups;

export interface NavItem {
  path: string;
  nameKey: NavKey;
  icon: LucideIcon;
  end?: boolean;
}

export interface NavGroup {
  labelKey: NavGroupKey | null;
  items: NavItem[];
}

/**
 * Single source of truth for sidebar navigation. Route elements stay explicit
 * in App.tsx; /stocks/:symbol is intentionally absent (reached via search/links).
 * Labels are translation keys (see i18n/en.ts, i18n/zh-TW.ts), resolved via
 * useT() at render time in Layout.tsx.
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    labelKey: null,
    items: [
      { path: "/", nameKey: "overview", icon: LayoutDashboard, end: true },
      { path: "/easy", nameKey: "easyMode", icon: Sparkles },
    ],
  },
  {
    labelKey: "market",
    items: [
      { path: "/watchlist", nameKey: "watchlist", icon: ListChecks },
      { path: "/scanner", nameKey: "scanner", icon: ScanSearch },
    ],
  },
  {
    labelKey: "trading",
    items: [
      { path: "/trade", nameKey: "trade", icon: ArrowUpDown },
      { path: "/portfolio", nameKey: "portfolio", icon: PieChart },
      { path: "/automation", nameKey: "automation", icon: Bot },
      { path: "/noob-mode", nameKey: "noobMode", icon: Wand2 },
      { path: "/journal", nameKey: "journal", icon: NotebookPen },
    ],
  },
  {
    labelKey: "research",
    items: [
      { path: "/backtester", nameKey: "backtester", icon: FlaskConical },
      { path: "/chat", nameKey: "aiChat", icon: MessageSquare },
    ],
  },
  {
    labelKey: "help",
    items: [
      { path: "/glossary", nameKey: "glossary", icon: BookOpen },
      { path: "/settings", nameKey: "settings", icon: Settings },
      { path: "/system-status", nameKey: "systemStatus", icon: Activity },
    ],
  },
];
