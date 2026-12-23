import { useCallback, useEffect, useState } from "react";
import { api, ApiError, errorText } from "../api/client";
import { Account, OrderRow, Position } from "../api/types";

/** Account, open positions and open orders for the Trade page, with refreshers. */
export function useBrokerState() {
  const [account, setAccount] = useState<Account | null>(null);
  const [positions, setPositions] = useState<Position[] | null>(null);
  const [positionsAsOf, setPositionsAsOf] = useState<string | null>(null);
  const [brokerError, setBrokerError] = useState<string | null>(null);
  const [openOrders, setOpenOrders] = useState<OrderRow[] | null>(null);
  const [openOrdersAsOf, setOpenOrdersAsOf] = useState<string | null>(null);

  const refreshAccount = useCallback(() => {
    api.get<Account>("/execution/account").then(setAccount).catch(() => setAccount(null));
  }, []);
  useEffect(refreshAccount, [refreshAccount]);

  const refreshPositions = useCallback(() => {
    api.get<{ positions: Position[] }>("/execution/positions")
      .then((r) => { setPositions(r.positions); setPositionsAsOf(new Date().toISOString()); })
      .catch((e) => {
        setPositions([]);
        if (e instanceof ApiError && e.status === 503) setBrokerError(errorText(e));
      });
  }, []);
  useEffect(refreshPositions, [refreshPositions]);

  const refreshOpenOrders = useCallback(() => {
    api.get<{ orders: OrderRow[] }>("/execution/orders?open=true")
      .then((r) => { setOpenOrders(r.orders); setOpenOrdersAsOf(new Date().toISOString()); })
      .catch(() => setOpenOrders([]));
  }, []);
  useEffect(refreshOpenOrders, [refreshOpenOrders]);

  // Order status is synced server-side a few seconds after submit, i.e. after
  // the post-submit refetch — keep polling while orders are still working.
  const hasOpenOrders = (openOrders?.length ?? 0) > 0;
  useEffect(() => {
    if (!hasOpenOrders) return;
    const id = setInterval(() => { refreshOpenOrders(); refreshPositions(); }, 5000);
    return () => clearInterval(id);
  }, [hasOpenOrders, refreshOpenOrders, refreshPositions]);

  return {
    account, positions, positionsAsOf, brokerError, openOrders, openOrdersAsOf,
    refreshPositions, refreshOpenOrders,
  };
}
