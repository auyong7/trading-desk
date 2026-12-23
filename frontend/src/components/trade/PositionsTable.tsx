import { XCircle } from "lucide-react";
import { Position } from "../../api/types";
import { Empty, Pnl, Section, Spinner, fmt } from "../ui";
import { Glossy } from "../Glossy";
import { AsOfFooter } from "../../lib/asOf";
import { useT } from "../../i18n";

export default function PositionsTable({ positions, asOf, closeArmed, closeBusy, onClose }: {
  positions: Position[] | null; asOf: string | null;
  closeArmed: string | null; closeBusy: boolean; onClose: (symbol: string) => void;
}) {
  const dict = useT();
  const t = dict.tradePage;
  return (
    <Section title={t.openPositionsTitle}>
      {positions === null ? <Spinner /> :
        positions.length === 0 ? <Empty text={t.noOpenPositions} /> : (
        <div className="overflow-x-auto">
          <table className="ttable">
            <thead>
              <tr>
                <th>{t.colSymbol}</th><th className="num"><Glossy>{t.qtyLabel}</Glossy></th>
                <th className="num"><Glossy>{dict.portfolioPage.colAvgCost}</Glossy></th><th className="num"><Glossy>{t.colPrice}</Glossy></th>
                <th className="num"><Glossy>{dict.portfolioPage.colValue}</Glossy></th><th className="num"><Glossy>{dict.backtesterPage.colPnlDollar}</Glossy></th>
                <th className="num"><Glossy>{dict.backtesterPage.colPnlPct}</Glossy></th><th className="num"></th>
              </tr>
            </thead>
            <tbody>
              {positions.map((p) => (
                <tr key={p.symbol}>
                  <td>{p.symbol}</td>
                  <td className="num">{fmt(p.qty, 0)}</td>
                  <td className="num">{fmt(p.avg_entry_price)}</td>
                  <td className="num">{fmt(p.current_price)}</td>
                  <td className="num">{fmt(p.market_value)}</td>
                  <td className="num"><Pnl value={p.unrealized_pl} /></td>
                  <td className="num"><Pnl value={p.unrealized_plpc !== null ? p.unrealized_plpc * 100 : null} suffix="%" /></td>
                  <td className="text-right">
                    <button className="btn-danger !px-2"
                            disabled={closeBusy}
                            onClick={() => onClose(p.symbol)}
                            aria-label={closeArmed === p.symbol ? t.confirmLabel : t.closeAria(p.symbol)}>
                      <XCircle size={14} aria-hidden="true" />
                      {closeArmed === p.symbol ? t.confirmQuestion : t.closeLabel}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <AsOfFooter iso={asOf}
        title={dict.automationPage.liveBrokerQueryFooter} />
    </Section>
  );
}
