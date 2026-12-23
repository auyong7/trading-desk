import { useEffect, useRef, useState } from "react";
import { Activity, MonitorX } from "lucide-react";
import { api } from "../api/client";
import { MARKET_TZ } from "../lib/asOf";
import { useT } from "../i18n";
import { useUi } from "../stores/ui";

interface MarketClockResponse {
  is_open: boolean; next_open: string; next_close: string; source: string;
}

// Month/day/year deliberately stay in the en-US style used site-wide (full
// Intl locale-aware date formatting is a separate, larger effort — see the
// i18n follow-up list) — only the weekday name switches with the language,
// per explicit request, since "Fri" read oddly next to Chinese UI text.
const dateFormatter = new Intl.DateTimeFormat("en-US", {
  timeZone: MARKET_TZ, month: "short", day: "numeric", year: "numeric",
});
const weekdayFormatterEn = new Intl.DateTimeFormat("en-US", { timeZone: MARKET_TZ, weekday: "long" });
const weekdayFormatterZh = new Intl.DateTimeFormat("zh-TW", { timeZone: MARKET_TZ, weekday: "long" });
const timeFormatter = new Intl.DateTimeFormat("en-US", {
  timeZone: MARKET_TZ, hour: "numeric", minute: "2-digit", second: "2-digit", hour12: true,
});

function formatCountdown(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (days > 0) return `${days}d ${hours}h ${minutes}m`;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`;
}

/** Live US market date/time plus a countdown to the next open/close
 * (§ sidebar) — every timestamp on the site reads in Eastern time
 * regardless of viewer location, so this anchors that for anyone glancing
 * at the sidebar. */
export default function MarketClock({ collapsed }: { collapsed?: boolean }) {
  const t = useT().marketClock;
  const language = useUi((s) => s.language);
  const [now, setNow] = useState(() => new Date());
  const [clock, setClock] = useState<MarketClockResponse | null>(null);
  const refetchedAtBoundary = useRef(false);

  const loadClock = () => {
    api.get<MarketClockResponse>("/execution/clock").then(setClock).catch(() => undefined);
  };

  useEffect(() => {
    loadClock();
    const id = setInterval(loadClock, 60_000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  // Snap to the fresh state right at the open/close boundary instead of
  // waiting up to 60s for the next poll.
  useEffect(() => {
    if (!clock) return;
    const target = new Date(clock.is_open ? clock.next_close : clock.next_open);
    if (now >= target && !refetchedAtBoundary.current) {
      refetchedAtBoundary.current = true;
      loadClock();
    } else if (now < target) {
      refetchedAtBoundary.current = false;
    }
  }, [now, clock]);

  return (
    <div className={`border-t border-emerald-600/40 bg-emerald-500/20 px-2 py-2 text-center text-[11px] ${collapsed ? "md:hidden" : ""}`}
         title={t.title}>
      <div className="text-zinc-100">
        {(language === "zh-TW" ? weekdayFormatterZh : weekdayFormatterEn).format(now)}, {dateFormatter.format(now)}
      </div>
      <div>
        <span className="tabular-nums text-zinc-100">{timeFormatter.format(now)}</span>{" "}
        <span className="text-emerald-400">ET</span>
      </div>
      {clock && (
        clock.is_open ? (
          <div className="mt-0.5 flex items-center justify-center gap-1 text-emerald-400">
            <span className="flex animate-pulse items-center gap-1 text-green-400">
              <Activity className="h-3 w-3" /> {t.closesIn}
            </span>{" "}
            <span className="tabular-nums text-zinc-100">
              {formatCountdown(new Date(clock.next_close).getTime() - now.getTime())}
            </span>
          </div>
        ) : (
          <div className="mt-0.5 flex items-center justify-center gap-1 text-zinc-400">
            <span className="flex animate-pulse items-center gap-1 text-red-400">
              <MonitorX className="h-3 w-3" /> {t.opensIn}
            </span>{" "}
            <span className="tabular-nums text-zinc-100">
              {formatCountdown(new Date(clock.next_open).getTime() - now.getTime())}
            </span>
          </div>
        )
      )}
    </div>
  );
}
