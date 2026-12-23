import { FormEvent, useState } from "react";
import { Loader2, TrendingDown } from "lucide-react";
import { api, errorText } from "../../api/client";
import { Position } from "../../api/types";
import { Quote } from "../../hooks/useQuotes";
import { isValidTicker } from "../../lib/ticker";
import { ErrorNote, Section, fmt, humanize } from "../ui";
import { Glossy } from "../Glossy";
import { useT } from "../../i18n";
import { SubmitResult } from "./types";

export default function SellOrderForm({ sellSymbol, setSellSymbol, sellQuote, sellQuoteSymbol, sellPosition, onSubmitted }: {
  sellSymbol: string; setSellSymbol: (s: string) => void;
  sellQuote: Quote | undefined; sellQuoteSymbol: string;
  sellPosition: Position | undefined; onSubmitted: () => void;
}) {
  const dict = useT();
  const t = dict.tradePage;
  const [sellOrderType, setSellOrderType] = useState<"market" | "limit">("market");
  const [sellLimitPrice, setSellLimitPrice] = useState("");
  const [sellQty, setSellQty] = useState("");
  const [sellSubmitting, setSellSubmitting] = useState(false);
  const [sellResult, setSellResult] = useState<SubmitResult | null>(null);
  const [sellError, setSellError] = useState<string | null>(null);

  const changeSymbol = (next: string) => {
    if (next.trim().toUpperCase() !== sellSymbol.trim().toUpperCase()) {
      setSellLimitPrice("");
      setSellQty("");
    }
    setSellSymbol(next);
  };

  const submitSell = async (e: FormEvent) => {
    e.preventDefault();
    setSellError(null);
    setSellResult(null);

    const sym = sellSymbol.trim().toUpperCase();
    if (!isValidTicker(sym)) { setSellError(t.validTickerError); return; }
    const q = parseInt(sellQty, 10);
    if (!(q > 0)) { setSellError(t.validQtyError); return; }
    const held = sellPosition?.qty ?? 0;
    if (q > held) {
      setSellError(held <= 0
        ? t.noSharesOwned(sym)
        : t.onlyHoldShares(held, sym));
      return;
    }

    const body: Record<string, unknown> = { symbol: sym, qty: q, order_type: sellOrderType };
    if (sellOrderType === "limit") {
      const lp = parseFloat(sellLimitPrice);
      if (!(lp > 0)) { setSellError(t.validLimitPriceError); return; }
      body.limit_price = lp;
    }

    setSellSubmitting(true);
    try {
      const r = await api.post<SubmitResult>("/execution/orders/sell", body);
      setSellResult(r);
      onSubmitted();
    } catch (err) {
      setSellError(errorText(err));
    } finally {
      setSellSubmitting(false);
    }
  };

  return (
    <Section title={t.sellTitle}>
      <form onSubmit={submitSell} className="flex flex-wrap items-start gap-3">
        <div>
          <label className="label" htmlFor="trade-sell-symbol">{t.symbolLabel}</label>
          <input id="trade-sell-symbol" className="input w-24" value={sellSymbol}
                 onChange={(e) => changeSymbol(e.target.value)} />
          {sellQuote && (sellQuote.bid !== null || sellQuote.ask !== null) && (
            <div className="mt-1 text-[11px] text-zinc-500">
              <Glossy>{dict.stockDetailPage.bidWord}</Glossy> {fmt(sellQuote.bid)} / <Glossy>{dict.stockDetailPage.askWord}</Glossy> {fmt(sellQuote.ask)}
              {sellQuote.bid !== null && sellOrderType === "limit" && (
                <button type="button" className="ml-1 text-emerald-400 hover:underline"
                        onClick={() => setSellLimitPrice(String(sellQuote.bid))}>
                  {t.useBid}
                </button>
              )}
            </div>
          )}
        </div>
        <div>
          <label className="label" htmlFor="trade-sell-order-type">{t.orderTypeLabel}</label>
          <select id="trade-sell-order-type" className="input" value={sellOrderType}
                  onChange={(e) => setSellOrderType(e.target.value as "market" | "limit")}>
            <option value="market">{t.marketLabel}</option>
            <option value="limit">{t.limitLabel}</option>
          </select>
        </div>
        {sellOrderType === "limit" && (
          <div>
            <label className="label" htmlFor="trade-sell-limit-price">{t.limitPriceLabel}</label>
            <input id="trade-sell-limit-price" className="input w-24" type="number" step="0.01"
                   value={sellLimitPrice} onChange={(e) => setSellLimitPrice(e.target.value)} />
            {sellQuote?.bid != null && (
              <div className="mt-1 text-[11px] text-zinc-500">{t.currentLabel(fmt(sellQuote.bid))}</div>
            )}
          </div>
        )}
        {sellOrderType === "market" && sellQuote?.bid != null && (
          <div>
            <label className="label" htmlFor="trade-sell-price">{t.sellPriceLabel}</label>
            <input id="trade-sell-price" className="input w-24" readOnly
                   value={fmt(sellQuote.bid)} />
          </div>
        )}
        <div>
          <label className="label" htmlFor="trade-sell-qty"><Glossy>{t.qtyLabel}</Glossy></label>
          <input id="trade-sell-qty" aria-label={t.qtyLabel} className="input w-20" type="number" step="1"
                 value={sellQty} onChange={(e) => setSellQty(e.target.value)} />
          {sellPosition ? (
            <div className="mt-1 text-[11px] text-zinc-500">
              {t.positionLabel(fmt(sellPosition.qty, 0))}{" "}
              <button type="button" className="text-emerald-400 hover:underline"
                      onClick={() => setSellQty(String(sellPosition.qty ?? ""))}>
                {t.sellAll}
              </button>
            </div>
          ) : sellQuoteSymbol && (
            <div className="mt-1 text-[11px] text-zinc-500">{t.noPositionNote}</div>
          )}
        </div>
        <div>
          <span className="label invisible" aria-hidden="true">{t.submitSr}</span>
          <button className="btn-danger" type="submit" disabled={sellSubmitting}>
            {sellSubmitting
              ? <Loader2 size={14} aria-hidden="true" className="animate-spin" />
              : <TrendingDown size={14} aria-hidden="true" />}
            {sellSubmitting ? t.submitting : t.placeSellOrder}
          </button>
        </div>
      </form>

      {sellError && <ErrorNote text={sellError} />}
      {sellResult?.status === "submitted" && sellResult.order && (
        <div className="mt-2 rounded border border-emerald-900 bg-emerald-950/40 p-2 text-xs text-emerald-300">
          {t.orderSubmittedPrefix} {sellResult.order.symbol} × {sellResult.order.qty} —{" "}
          {t.orderStatusLabels[sellResult.order.status] ?? humanize(sellResult.order.status)} {t.orderIdSuffix(sellResult.order.broker_order_id)}
        </div>
      )}
    </Section>
  );
}
