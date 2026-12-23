import { XCircle } from "lucide-react";
import { OrderRow } from "../../api/types";
import { Empty, Section, Spinner, fmt, humanize } from "../ui";
import { Glossy } from "../Glossy";
import { AsOfFooter, formatMarketDateTime } from "../../lib/asOf";
import { useT, Dict } from "../../i18n";

/** Pending buy or sell orders — shared table for both queues below. */
function OrderQueueTable({ orders, cancelArmed, cancelBusy, onCancel, t, dict }: {
  orders: OrderRow[]; cancelArmed: string | null; cancelBusy: boolean;
  onCancel: (id: string) => void; t: Dict["tradePage"]; dict: Dict;
}) {
  if (orders.length === 0) return <Empty text={t.noPendingOrders} />;
  return (
    <div className="overflow-x-auto">
      <table className="ttable">
        <thead>
          <tr>
            <th>{t.colSymbol}</th><th className="num"><Glossy>{t.qtyLabel}</Glossy></th><th>{t.colType}</th>
            <th className="num">{t.colPrice}</th>
            <th className="num">{dict.automationPage.statusCol}</th><th>{t.colSubmittedEt}</th><th className="num"></th>
          </tr>
        </thead>
        <tbody>
          {orders.map((o) => (
            <tr key={o.broker_order_id}>
              <td>{o.symbol}</td>
              <td className="num">{fmt(o.qty, 0)}</td>
              <td>{t.orderTypeLabels[o.order_type] ?? humanize(o.order_type)}</td>
              <td className="num">{fmt(o.limit_price ?? o.stop_loss_price ?? o.take_profit_price)}</td>
              <td className="text-right">{t.orderStatusLabels[o.status] ?? humanize(o.status)}</td>
              <td>{formatMarketDateTime(o.submitted_at)}</td>
              <td className="text-right">
                <button className="btn-danger !px-2"
                        disabled={cancelBusy}
                        onClick={() => onCancel(o.broker_order_id)}
                        aria-label={cancelArmed === o.broker_order_id
                          ? t.confirmLabel : t.cancelAria(o.symbol)}>
                  <XCircle size={14} aria-hidden="true" />
                  {cancelArmed === o.broker_order_id ? t.confirmQuestion : t.cancelLabel}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function OrderQueues({ openOrders, asOf, cancelArmed, cancelBusy, onCancel }: {
  openOrders: OrderRow[] | null; asOf: string | null;
  cancelArmed: string | null; cancelBusy: boolean; onCancel: (id: string) => void;
}) {
  const dict = useT();
  const t = dict.tradePage;
  const buyQueue = openOrders?.filter((o) => o.side === "buy") ?? [];
  const sellQueue = openOrders?.filter((o) => o.side === "sell") ?? [];

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <Section title={t.buyQueueTitle}>
        {openOrders === null ? <Spinner /> : (
          <OrderQueueTable orders={buyQueue} cancelArmed={cancelArmed}
                          cancelBusy={cancelBusy} onCancel={onCancel} t={t} dict={dict} />
        )}
        <AsOfFooter iso={asOf}
          title={dict.automationPage.liveBrokerQueryFooter} />
      </Section>
      <Section title={t.sellQueueTitle}>
        {openOrders === null ? <Spinner /> : (
          <OrderQueueTable orders={sellQueue} cancelArmed={cancelArmed}
                          cancelBusy={cancelBusy} onCancel={onCancel} t={t} dict={dict} />
        )}
        <AsOfFooter iso={asOf}
          title={dict.automationPage.liveBrokerQueryFooter} />
      </Section>
    </div>
  );
}
