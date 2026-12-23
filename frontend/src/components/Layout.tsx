import { FormEvent, useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { ArrowUp, ChevronsLeft, ChevronsRight, Moon, Sun, X } from "lucide-react";
import { NAV_GROUPS } from "../nav";
import { isValidTicker, symbolExists } from "../lib/ticker";
import { useUi } from "../stores/ui";
import { useT } from "../i18n";
import NotificationsBell from "./NotificationsBell";
import AccountMenu from "./AccountMenu";
import MarketClock from "./MarketClock";
import { api } from "../api/client";

export default function Layout() {
  const { theme, toggleTheme, language, toggleLanguage, sidebarCollapsed, toggleSidebar } = useUi();
  const t = useT();
  const navigate = useNavigate();
  const location = useLocation();
  const pageItem = NAV_GROUPS.flatMap((g) => g.items).find(
    (i) => (i.end ? location.pathname === i.path : location.pathname.startsWith(i.path)),
  );
  const pageTitle = pageItem ? t.nav[pageItem.nameKey] : `${t.layout.brandPrefix}${t.layout.brandSuffix}`;
  const searchRef = useRef<HTMLInputElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const [query, setQuery] = useState("");
  const [searchChecking, setSearchChecking] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [showBackToTop, setShowBackToTop] = useState(false);
  const changeLanguage = () => {
    toggleLanguage();
    const language = useUi.getState().language;
    void api.put("/auth/preferences/language", { language }).catch(() => {
      // Local persistence still preserves the selected language offline; the
      // next successful toggle retries the server-side preference.
    });
  };

  // <main> (not window) is the actual scroll container — everything else in
  // the layout is a fixed-height flex shell around it — so the "back to
  // top" button watches its scroll position, not window.scrollY.
  useEffect(() => {
    const el = mainRef.current;
    if (!el) return;
    const onScroll = () => setShowBackToTop(el.scrollTop > 400);
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, []);

  // '/' focuses the symbol search (power-user shortcut); Escape closes the drawer
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (e.key === "/" && !["INPUT", "TEXTAREA"].includes(target.tagName)) {
        e.preventDefault();
        searchRef.current?.focus();
      }
      if (e.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // close the mobile drawer and reset the symbol search on navigation
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: resets nav-local UI state whenever the route changes, not derived from props/state so it can't be computed during render
    setMobileOpen(false);
    setSearchError(null);
    setQuery("");
  }, [location.pathname]);

  const goToSymbol = async (e: FormEvent) => {
    e.preventDefault();
    const sym = query.trim().toUpperCase();
    setSearchError(null);
    if (!sym) return;
    if (!isValidTicker(sym)) {
      setSearchError(t.layout.invalidTicker(query));
      return;
    }
    setSearchChecking(true);
    const found = await symbolExists(sym);
    setSearchChecking(false);
    if (!found) {
      setSearchError(t.layout.symbolNotFound(sym));
      return;
    }
    navigate(`/stocks/${sym}`);
    setQuery("");
    searchRef.current?.blur();
  };

  return (
    <div className="flex h-screen">
      <a href="#main"
         className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-emerald-700 focus:px-3 focus:py-1.5 focus:text-xs focus:text-white">
        {t.layout.skipToContent}
      </a>

      {mobileOpen && (
        <button aria-label={t.layout.closeNavMenu}
                className="fixed inset-0 z-30 bg-black/50 md:hidden"
                onClick={() => setMobileOpen(false)} />
      )}

      {!mobileOpen && (
        <button
          onClick={() => setMobileOpen(true)}
          aria-label={t.layout.openNavMenu}
          title={t.layout.openNavMenu}
          className="focus-ring fixed left-[-0.2rem] top-[52px] z-50 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full border border-emerald-600 bg-emerald-700 text-white shadow-sm transition-colors hover:bg-emerald-600 md:hidden"
        >
          <ChevronsRight size={12} aria-hidden="true" />
        </button>
      )}

      <aside
        id="sidebar"
        aria-label={t.layout.mainNavigationAria}
        className={`fixed inset-y-0 left-0 z-40 flex w-44 shrink-0 flex-col border-r border-zinc-800 bg-gradient-to-b from-zinc-950 to-zinc-900/70 motion-safe:transition-[transform,width] motion-safe:duration-200 md:static md:translate-x-0 ${
          mobileOpen ? "translate-x-0" : "-translate-x-full"
        } ${sidebarCollapsed ? "md:w-14" : "md:w-44"}`}
      >
        <div className="flex items-center gap-1.5 border-b border-zinc-800 px-3 py-4 text-sm font-bold tracking-tight text-emerald-500">
          <div data-testid="brand" className="flex items-center gap-1.5 overflow-hidden">
            <img src="/logo.svg" alt="" width={20} height={20} data-testid="brand-icon" className="h-5 w-5 shrink-0" />
            <span className={`truncate ${sidebarCollapsed ? "md:hidden" : ""}`}>
              {t.layout.brandPrefix}
              <span className="text-zinc-400">{t.layout.brandSuffix}</span>
            </span>
          </div>
        </div>
        <button
          data-testid="sidebar-toggle"
          onClick={() => (mobileOpen ? setMobileOpen(false) : toggleSidebar())}
          aria-expanded={mobileOpen ? true : !sidebarCollapsed}
          aria-controls="sidebar"
          aria-label={mobileOpen ? t.layout.closeNavMenu : sidebarCollapsed ? t.layout.expandSidebar : t.layout.collapseSidebar}
          title={mobileOpen ? t.layout.closeNavMenu : sidebarCollapsed ? t.layout.expandSidebar : t.layout.collapseSidebar}
          className={`focus-ring absolute -right-3 top-[52px] z-10 h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full border border-emerald-600 bg-emerald-700 text-white shadow-sm transition-colors hover:bg-emerald-600 ${
            mobileOpen ? "flex" : "hidden md:flex"
          }`}
        >
          {mobileOpen
            ? <X size={12} aria-hidden="true" />
            : sidebarCollapsed
              ? <ChevronsRight size={12} aria-hidden="true" />
              : <ChevronsLeft size={12} aria-hidden="true" />}
        </button>
        <nav className={`flex-1 overflow-y-auto px-2 py-3 ${sidebarCollapsed ? "space-y-0.5" : "space-y-3"}`}>
          {NAV_GROUPS.map((group, groupIndex) => (
            <div key={group.labelKey ?? `root-${groupIndex}`}>
              {group.labelKey && (
                <div className={`truncate px-2 pb-1 text-[9px] font-semibold uppercase tracking-widest text-zinc-600 ${
                  sidebarCollapsed ? "md:hidden" : ""
                }`}>
                  {t.nav.groups[group.labelKey]}
                </div>
              )}
              <div className="space-y-0.5">
                {group.items.map(({ path, nameKey, icon: Icon, end }) => (
                  <NavLink
                    key={path}
                    to={path}
                    end={end}
                    title={t.nav[nameKey]}
                    className={({ isActive }) =>
                      `focus-ring flex items-center gap-2 rounded-md border-l-2 px-2 py-2 text-xs transition-all ${
                        isActive
                          ? "border-emerald-500 bg-emerald-500/10 font-medium text-emerald-400 shadow-sm"
                          : "border-transparent text-zinc-400 hover:border-zinc-700 hover:bg-zinc-800/40 hover:text-zinc-200"
                      }`
                    }
                  >
                    <Icon size={14} aria-hidden="true" className="shrink-0" />
                    <span className={sidebarCollapsed ? "md:hidden" : ""}>{t.nav[nameKey]}</span>
                  </NavLink>
                ))}
              </div>
            </div>
          ))}
        </nav>
        <MarketClock collapsed={sidebarCollapsed} />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-zinc-800 px-4 py-2">
          <img src="/logo.svg" alt="" width={24} height={24} data-testid="mobile-brand-icon" className="h-6 w-6 shrink-0 md:hidden" />
          <div className="relative min-w-[6rem] flex-1 sm:flex-none">
            <form onSubmit={goToSymbol}>
              <input
                ref={searchRef}
                value={query}
                onChange={(e) => { setQuery(e.target.value); setSearchError(null); }}
                onBlur={() => {
                  // disabling the input while a check is in flight forces a
                  // native blur — don't wipe the query out from under it
                  if (searchChecking) return;
                  setSearchError(null);
                  setQuery("");
                }}
                placeholder={searchChecking ? t.layout.symbolSearchChecking : t.layout.symbolSearchPlaceholder}
                aria-label={t.layout.goToSymbolAria}
                disabled={searchChecking}
                aria-describedby={searchError ? "search-error" : undefined}
                aria-invalid={searchError ? true : undefined}
                className="input w-full min-w-0 sm:w-32 md:w-44"
              />
            </form>
            {searchError && (
              <div id="search-error" role="alert" className="absolute left-full top-1/2 z-20 ml-2 -translate-y-1/2 whitespace-nowrap rounded border border-red-900/60 bg-red-950/90 px-2 py-1 text-[11px] text-red-300">
                {searchError}
              </div>
            )}
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-0.5 md:gap-3">
            <div className="hidden text-[10px] uppercase tracking-widest text-zinc-600 xl:block">
              <span className="text-bull">{t.layout.legendGreen}</span> = {t.layout.legendBullish} ·{" "}
              <span className="text-bear">{t.layout.legendRed}</span> = {t.layout.legendBearish} ·{" "}
              <span className="text-caution">{t.layout.legendYellow}</span> = {t.layout.legendCaution}
            </div>
            <NotificationsBell />
            <button
              onClick={changeLanguage}
              aria-label={t.layout.switchLanguageAria}
              title={t.layout.switchLanguageAria}
              className="focus-ring flex h-8 w-8 items-center justify-center rounded border border-transparent text-center text-sm font-normal text-zinc-400 transition-colors hover:border-zinc-700 hover:bg-zinc-800/40 hover:text-zinc-200"
            >
              {language === "en" ? "中" : "EN"}
            </button>
            <button
              onClick={toggleTheme}
              aria-label={theme === "dark" ? t.layout.switchToLightTheme : t.layout.switchToDarkTheme}
              title={theme === "dark" ? t.layout.switchToLightTheme : t.layout.switchToDarkTheme}
              className="focus-ring flex h-8 w-8 items-center justify-center rounded border border-transparent text-zinc-400 transition-colors hover:border-zinc-700 hover:bg-zinc-800/40 hover:text-zinc-200"
            >
              {theme === "dark"
                ? <Sun size={15} aria-hidden="true" />
                : <Moon size={15} aria-hidden="true" />}
            </button>
            <AccountMenu />
          </div>
        </header>
        <main id="main" ref={mainRef} className="min-h-0 flex-1 overflow-y-auto p-4">
          <h1 className="sr-only">{pageTitle}</h1>
          <Outlet />
        </main>
        {showBackToTop && (
          <button
            type="button"
            onClick={() => mainRef.current?.scrollTo({ top: 0, behavior: "smooth" })}
            aria-label={t.layout.backToTop}
            title={t.layout.backToTop}
            className="focus-ring fixed bottom-4 right-4 z-40 flex h-8 w-8 items-center justify-center rounded-full border border-emerald-600 bg-emerald-700 text-white shadow-lg transition-colors hover:bg-emerald-600"
          >
            <ArrowUp size={14} aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  );
}
