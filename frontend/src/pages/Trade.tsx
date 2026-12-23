import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import BuyOrderForm from "../components/trade/BuyOrderForm";
import OrderQueues from "../components/trade/OrderQueues";
import PositionsTable from "../components/trade/PositionsTable";
import SellOrderForm from "../components/trade/SellOrderForm";
import ModuleGuide from "../components/ModuleGuide";
import { ErrorNote } from "../components/ui";
import { useBrokerState } from "../hooks/useBrokerState";
import { useConfirmedAction } from "../hooks/useConfirmedAction";
import { useQuotes } from "../hooks/useQuotes";
import { isValidTicker } from "../lib/ticker";
import { useT } from "../i18n";

export default function Trade() {
  const t = useT().tradePage;
  const [searchParams] = useSearchParams();
  const [symbol, setSymbol] = useState(() => searchParams.get("symbol")?.toUpperCase() ?? "");
  const [sellSymbol, setSellSymbol] = useState("");
  const {
    account, positions, positionsAsOf, brokerError, openOrders, openOrdersAsOf,
    refreshPositions, refreshOpenOrders,
  } = useBrokerState();
  const cancel = useConfirmedAction((id) => api.del(`/execution/orders/${id}`).then(refreshOpenOrders));
  const close = useConfirmedAction((sym) => api.del(`/execution/positions/${sym}`).then(refreshPositions));

  const quoteSymbol = isValidTicker(symbol.toUpperCase()) ? symbol.toUpperCase() : "";
  const sellQuoteSymbol = isValidTicker(sellSymbol.toUpperCase()) ? sellSymbol.toUpperCase() : "";
  const quoteSymbols = Array.from(new Set([quoteSymbol, sellQuoteSymbol].filter(Boolean)));
  const quotes = useQuotes(quoteSymbols);
  const quote = quoteSymbol ? quotes[quoteSymbol] : undefined;
  const sellQuote = sellQuoteSymbol ? quotes[sellQuoteSymbol] : undefined;

  const sellPosition = sellQuoteSymbol
    ? positions?.find((p) => p.symbol === sellQuoteSymbol)
    : undefined;

  const onSubmitted = () => {
    refreshPositions();
    refreshOpenOrders();
  };

  return (
    <div className="space-y-4">
      <BuyOrderForm symbol={symbol} setSymbol={setSymbol} quote={quote} quoteSymbol={quoteSymbol}
                    account={account} onSubmitted={onSubmitted} />
      <SellOrderForm sellSymbol={sellSymbol} setSellSymbol={setSellSymbol} sellQuote={sellQuote}
                     sellQuoteSymbol={sellQuoteSymbol} sellPosition={sellPosition} onSubmitted={onSubmitted} />

      {brokerError && <ErrorNote text={`${brokerError}${t.brokerErrorSuffix}`} />}
      {close.error && <ErrorNote text={close.error} />}
      {cancel.error && <ErrorNote text={cancel.error} />}

      <OrderQueues openOrders={openOrders} asOf={openOrdersAsOf} cancelArmed={cancel.armed}
                   cancelBusy={cancel.busy} onCancel={cancel.click} />

      <PositionsTable positions={positions} asOf={positionsAsOf} closeArmed={close.armed}
                      closeBusy={close.busy} onClose={close.click} />

      <ModuleGuide id="trade" />
    </div>
  );
}
