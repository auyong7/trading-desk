import { FormEvent, useEffect, useRef, useState } from "react";
import { Loader2, ShoppingCart } from "lucide-react";
import { api, ApiError, errorText } from "../../api/client";
import { Account } from "../../api/types";
import { Quote } from "../../hooks/useQuotes";
import { isValidTicker } from "../../lib/ticker";
import { ErrorNote, Section, fmt, humanize } from "../ui";
import { Glossy } from "../Glossy";
import { useT } from "../../i18n";
import { SubmitResult } from "./types";

interface RiskCheck { name: string; passed: boolean }

// Mirror backend/execution/executor.py's DEFAULT_STOP_PCT/DEFAULT_TARGET_PCT/
// RISK_PER_TRADE_PCT and sizing.py's fixed_fractional() max_position_pct default,
// so the Trade page's auto-filled suggestions match what the server would do anyway.
const DEFAULT_STOP_PCT = 0.07;
const DEFAULT_TARGET_PCT = 0.2;
const RISK_PER_TRADE_PCT = 0.02;
const MAX_POSITION_PCT = 0.1;

export default function BuyOrderForm({ symbol, setSymbol, quote, quoteSymbol, account, onSubmitted }: {
  symbol: string; setSymbol: (s: string) => void;
  quote: Quote | undefined; quoteSymbol: string;
  account: Account | null; onSubmitted: () => void;
}) {
  const dict = useT();
  const t = dict.tradePage;
  const [orderType, setOrderType] = useState<"market" | "limit">("market");
  const [entryPrice, setEntryPrice] = useState("");
  const [limitPrice, setLimitPrice] = useState("");
  const [qty, setQty] = useState("");
  const [stopLoss, setStopLoss] = useState("");
  const [takeProfit, setTakeProfit] = useState("");
  const [strategy, setStrategy] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<SubmitResult | null>(null);
  const [rejected, setRejected] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const qtyNum = parseFloat(qty);
  const priceForTotal = parseFloat(orderType === "limit" ? limitPrice : entryPrice);
  const totalValue = qtyNum > 0 && priceForTotal > 0 ? qtyNum * priceForTotal : null;

  // Auto-fill entry/stop-loss/take-profit/qty once per symbol, without clobbering
  // fields the user has already edited. Qty needs account equity, which loads
  // separately and possibly later, so it gets its own guard/ref and re-runs once
  // equity arrives even if the price fields were already filled.
  const priceAutoFillRef = useRef<string | null>(null);
  const qtyAutoFillRef = useRef<string | null>(null);
  useEffect(() => {
    if (!quoteSymbol || quote?.ask == null) return;
    const ask = quote.ask;
    const stopFromPct = ask * (1 - DEFAULT_STOP_PCT);

    if (priceAutoFillRef.current !== quoteSymbol) {
      priceAutoFillRef.current = quoteSymbol;
      setEntryPrice((prev) => prev || String(ask));
      setStopLoss((prev) => prev || stopFromPct.toFixed(2));
      setTakeProfit((prev) => prev || (ask * (1 + DEFAULT_TARGET_PCT)).toFixed(2));
    }

    if (qtyAutoFillRef.current !== quoteSymbol && account?.equity) {
      qtyAutoFillRef.current = quoteSymbol;
      const effectiveEntry = parseFloat(entryPrice) || ask;
      const effectiveStop = parseFloat(stopLoss) || stopFromPct;
      const stopDistance = Math.abs(effectiveEntry - effectiveStop);
      if (stopDistance > 0) {
        const dollarRisk = account.equity * RISK_PER_TRADE_PCT;
        const shares = Math.floor(dollarRisk / stopDistance);
        const maxShares = Math.floor((account.equity * MAX_POSITION_PCT) / effectiveEntry);
        const sized = Math.max(Math.min(shares, maxShares), 0);
        // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: ref-gated one-time auto-fill of the qty field once account equity arrives for this symbol (see comment above)
        if (sized > 0) setQty((prev) => prev || String(sized));
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional: entryPrice/stopLoss are read only to size the one-time auto-fill above (see comment above); re-running this effect as the user edits them would fight the ref guards and re-trigger auto-fill
  }, [quoteSymbol, quote?.ask, account?.equity]);

  // Prices and size belong to one symbol: carried over, they would attach the
  // old stock's stop and quantity to the new one. The auto-fill then runs again.
  const changeSymbol = (next: string) => {
    if (next.trim().toUpperCase() !== symbol.trim().toUpperCase()) {
      for (const clear of [setEntryPrice, setLimitPrice, setQty, setStopLoss, setTakeProfit]) clear("");
      priceAutoFillRef.current = null;
      qtyAutoFillRef.current = null;
    }
    setSymbol(next);
  };

  const submitBuy = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setRejected(null);
    setResult(null);

    const sym = symbol.trim().toUpperCase();
    if (!isValidTicker(sym)) { setError(t.validTickerError); return; }
    const price = parseFloat(entryPrice);
    if (!(price > 0)) { setError(t.validEntryPriceError); return; }
    const qtyValue = parseInt(qty, 10);
    if (!(qtyValue > 0)) { setError(t.validQtyError); return; }

    const body: Record<string, unknown> = { symbol: sym, entry_price: price, order_type: orderType, qty: qtyValue };
    if (orderType === "limit") {
      const lp = parseFloat(limitPrice);
      if (!(lp > 0)) { setError(t.validLimitPriceError); return; }
      body.limit_price = lp;
    }
    if (stopLoss) body.stop_loss = parseFloat(stopLoss);
    if (takeProfit) body.take_profit = parseFloat(takeProfit);
    if (strategy.trim()) body.strategy = strategy.trim();

    setSubmitting(true);
    try {
      const r = await api.post<SubmitResult>("/execution/orders", body);
      setResult(r);
      onSubmitted();
    } catch (err) {
      if (err instanceof ApiError && err.status === 422 && err.detail &&
          typeof err.detail === "object" && "risk" in err.detail) {
        const { risk, reason } = err.detail as { risk?: { checks?: RiskCheck[] }; reason?: string };
        if (reason) { setError(reason); return; }
        const failed = (risk?.checks ?? []).filter((c) => !c.passed).map((c) => c.name);
        setRejected(failed.length ? failed : ["risk gate"]);
      } else {
        setError(errorText(err));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const notChecked = (result?.risk?.checks ?? []).filter((c) => c.checked === false).map((c) => c.name);

  return (
    <Section title={t.buyTitle}>
      <form onSubmit={submitBuy} className="flex flex-wrap items-start gap-3">
        <div>
          <label className="label" htmlFor="trade-symbol">{t.symbolLabel}</label>
          <input id="trade-symbol" className="input w-24" value={symbol}
                 onChange={(e) => changeSymbol(e.target.value)} />
          {quote && (quote.bid !== null || quote.ask !== null) && (
            <div className="mt-1 text-[11px] text-zinc-500">
              <Glossy>{dict.stockDetailPage.bidWord}</Glossy> {fmt(quote.bid)} / <Glossy>{dict.stockDetailPage.askWord}</Glossy> {fmt(quote.ask)}
              {quote.ask !== null && (
                <button type="button" className="ml-1 text-emerald-400 hover:underline"
                        onClick={() => setEntryPrice(String(quote.ask))}>
                  {t.useAsk}
                </button>
              )}
            </div>
          )}
        </div>
        <div>
          <label className="label" htmlFor="trade-order-type">{t.orderTypeLabel}</label>
          <select id="trade-order-type" className="input" value={orderType}
                  onChange={(e) => {
                    const val = e.target.value as "market" | "limit";
                    setOrderType(val);
                    if (val === "limit") setLimitPrice((prev) => prev || entryPrice);
                  }}>
            <option value="market">{t.marketLabel}</option>
            <option value="limit">{t.limitLabel}</option>
          </select>
        </div>
        <div>
          <label className="label" htmlFor="trade-entry-price">{t.entryPriceLabel}</label>
          <input id="trade-entry-price" className="input w-24" type="number" step="0.01"
                 value={entryPrice} onChange={(e) => setEntryPrice(e.target.value)} />
        </div>
        {orderType === "limit" && (
          <div>
            <label className="label" htmlFor="trade-limit-price">{t.limitPriceLabel}</label>
            <input id="trade-limit-price" className="input w-24" type="number" step="0.01"
                   value={limitPrice} onChange={(e) => setLimitPrice(e.target.value)} />
            {quote?.ask != null && (
              <div className="mt-1 text-[11px] text-zinc-500">{t.currentLabel(fmt(quote.ask))}</div>
            )}
          </div>
        )}
        <div>
          <label className="label" htmlFor="trade-stop-loss"><Glossy>{t.stopLossLabel}</Glossy></label>
          <input id="trade-stop-loss" className="input w-24" type="number" step="0.01"
                 value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="trade-take-profit"><Glossy>{t.takeProfitLabel}</Glossy></label>
          <input id="trade-take-profit" className="input w-24" type="number" step="0.01"
                 value={takeProfit} onChange={(e) => setTakeProfit(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="trade-qty"><Glossy>{t.qtyLabel}</Glossy></label>
          <input id="trade-qty" aria-label={t.qtyLabel} className="input w-20" type="number" step="1"
                 value={qty} onChange={(e) => setQty(e.target.value)} />
          {totalValue !== null && (
            <div className="mt-1 text-[11px] text-zinc-500">{t.totalLabel(fmt(totalValue))}</div>
          )}
        </div>
        <div>
          <label className="label" htmlFor="trade-strategy">{t.remarksLabel}</label>
          <input id="trade-strategy" className="input w-28" value={strategy}
                 onChange={(e) => setStrategy(e.target.value)} />
        </div>
        <div>
          <span className="label invisible" aria-hidden="true">{t.submitSr}</span>
          <button className="btn-primary" type="submit" disabled={submitting}>
            {submitting
              ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
              : <ShoppingCart size={14} aria-hidden="true" />}
            {submitting ? t.submitting : t.placeBuyOrder}
          </button>
        </div>
      </form>

      {error && <ErrorNote text={error} />}
      {rejected && (
        <ErrorNote text={t.orderRejectedPrefix(rejected.join(", "))} />
      )}
      {result?.status === "submitted" && result.order && (
        <div className="mt-2 rounded border border-emerald-900 bg-emerald-950/40 p-2 text-xs text-emerald-300">
          {t.orderSubmittedPrefix} {result.order.symbol} × {result.order.qty} —{" "}
          {t.orderStatusLabels[result.order.status] ?? humanize(result.order.status)} {t.orderIdSuffix(result.order.broker_order_id)}
          {notChecked.length > 0 && (
            <div className="text-amber-300">{t.notCheckedNote(notChecked.map(humanize).join(", "))}</div>
          )}
        </div>
      )}
    </Section>
  );
}
