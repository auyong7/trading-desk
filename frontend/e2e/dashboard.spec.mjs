/**
 * Playwright smoke for the dashboard against the LIVE stack
 * (vite dev server on :5173 proxying to FastAPI on :8000 with TimescaleDB/Redis up).
 *
 * Run (from frontend/): node e2e/dashboard.spec.mjs
 * Requires a registered user (E2E_EMAIL / E2E_PASSWORD, defaults below).
 */
import { chromium } from "playwright";

const BASE = process.env.E2E_BASE ?? "http://localhost:5173";
const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;
if (!EMAIL || !PASSWORD) {
  console.error("Set E2E_EMAIL and E2E_PASSWORD to a registered user (no defaults — "
    + "hardcoded credentials must never end up on a real deployment).");
  process.exit(2);
}

const results = [];
function check(name, ok, extra = "") {
  results.push([name, ok]);
  console.log(`${ok ? "✓" : "✗"} ${name}${extra ? ` — ${extra}` : ""}`);
  if (!ok) process.exitCode = 1;
}

// Use the environment's pre-installed Chromium instead of downloading one.
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH ?? "/opt/pw-browsers/chromium",
});
const page = await browser.newPage();
page.setDefaultTimeout(20_000);

try {
  // ── auth: unauthenticated hit redirects to login ──────────────────────────
  await page.goto(BASE + "/scanner");
  await page.waitForURL("**/login");
  check("unauthenticated route redirects to /login", page.url().includes("/login"));

  await page.fill("#email", EMAIL);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL((url) => !url.pathname.includes("login"));
  check("login lands on a protected page", true);

  // ── i18n: the persisted switch changes real rendered UI and switches back ─
  await page.goto(BASE + "/glossary");
  await page.getByRole("button", { name: "Switch language" }).click();
  await page.waitForSelector("text=詞彙表");
  check("Traditional Chinese UI renders after language toggle", true);
  await page.getByRole("button", { name: "切換語言" }).click();
  await page.waitForSelector("text=Glossary");
  check("language toggle returns to English", true);

  // ── overview renders live index data ──────────────────────────────────────
  await page.goto(BASE + "/");
  await page.waitForSelector("text=S&P 500 (SPY)");
  const spyCard = await page.locator("div.card", { hasText: "S&P 500" }).first().innerText();
  check("overview shows SPY with a price", /\d/.test(spyCard), spyCard.split("\n")[1]);

  // ── scanner runs a real screener query ────────────────────────────────────
  await page.goto(BASE + "/scanner");
  await page.waitForSelector("text=Filter builder");
  await page.click("text=Neutral / Wait");
  await page.waitForSelector("text=Results");
  check("scanner renders results section with regime",
        await page.locator("div.card-title", { hasText: /regime/i }).count() > 0);

  // ── backtester: full run through the UI against the real API ─────────────
  await page.goto(BASE + "/backtester");
  await page.waitForSelector("select");
  await page.selectOption("select", "rsi_extremes");
  await page.fill('input[type="date"] >> nth=0', "2025-07-01");
  await page.fill('input[type="date"] >> nth=1', "2026-07-08");
  await page.click("text=Run backtest");
  await page.waitForSelector("text=Approval checklist", { timeout: 60_000 });
  const trades = await page.locator("div.card-title", { hasText: /^Trades/ }).innerText();
  check("backtester ran a live backtest through the UI", true, trades);
  check("equity curve rendered",
        await page.locator("div.card-title", { hasText: "Equity curve" }).count() === 1);

  // ── automation: circuit breaker status + halt/resume round-trip ──────────
  await page.goto(BASE + "/automation");
  await page.waitForSelector("text=Automation active");
  await page.click("text=Pause all automation");
  await page.waitForSelector("text=AUTOMATION HALTED");
  check("manual halt trips the breaker banner", true);
  await page.click("text=Resume automation");
  await page.waitForSelector("text=Automation active");
  check("resume clears the breaker", true);

  // ── watchlist: local store + live table ───────────────────────────────────
  await page.goto(BASE + "/watchlist");
  await page.fill('input[placeholder="Add symbol…"]', "QQQ");
  await page.press('input[placeholder="Add symbol…"]', "Enter");
  await page.waitForSelector("td >> text=QQQ");
  check("watchlist add symbol renders row", true);

  // ── AI page degrades cleanly without an API key ───────────────────────────
  await page.goto(BASE + "/");
  await page.waitForSelector("text=AI daily brief");
  const aiState = await page.locator("div.card", { hasText: "AI daily brief" }).innerText();
  check("AI brief card degrades cleanly (503 note or content)",
        /disabled|ANTHROPIC|Loading|##|regime/i.test(aiState));

  // ── phase 7: risk widget + stress tools degrade cleanly ──────────────────
  await page.goto(BASE + "/");
  await page.waitForSelector("text=Portfolio risk — live monitor");
  check("risk widget renders on overview", true);
  await page.goto(BASE + "/portfolio");
  await page.waitForSelector("text=Stress tests");
  await page.click("text=COVID crash");
  await page.waitForSelector("text=/broker is not configured|Portfolio impact/i");
  check("stress test responds through the UI (result or clean broker note)", true);
  await page.waitForSelector("text=Performance vs SPY");
  check("performance-vs-SPY section renders", true);

  // ── phase 8: journal renders closed trades + analytics off /analytics ────
  await page.goto(BASE + "/journal");
  await page.waitForSelector("text=Closed trades");
  check("journal renders the closed-trades module", true);
  const winRateCard = await page.locator("div.card", { hasText: "Win rate" }).first().innerText();
  check("journal stat cards show data or em-dash", /%|—/.test(winRateCard),
        winRateCard.split("\n")[1]);
  await page.waitForSelector("text=P&L by dimension");
  check("P&L-by-dimension section renders", true);
  await page.waitForSelector("text=Edge report");
  await page.waitForSelector("text=Wash sales");
  check("edge report + wash-sale sections render", true);
  await page.waitForSelector("text=Weekly AI digest");
  check("weekly digest card renders", true);
  await page.goto(BASE + "/portfolio");
  await page.waitForSelector("text=Holdings");
  check("portfolio renders with broker-unconfigured note",
        (await page.locator("text=Alpaca").count()) > 0);
} catch (err) {
  check(`E2E aborted: ${err.message.split("\n")[0]}`, false);
  await page.screenshot({ path: "e2e/failure.png" }).catch(() => undefined);
} finally {
  await browser.close();
}

const passed = results.filter(([, ok]) => ok).length;
console.log(`\n${passed}/${results.length} checks passed`);
