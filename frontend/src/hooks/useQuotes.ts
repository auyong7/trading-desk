import { useEffect, useRef, useSyncExternalStore } from "react";
import { useAuth } from "../stores/auth";

export interface Quote {
  bid: number | null;
  ask: number | null;
  bid_size?: number | null;
  ask_size?: number | null;
  timestamp?: string | null;
}

/**
 * Live quotes over the backend's /ws/quotes socket.
 * Subscribes to the given symbols; the server pushes {quotes: {SYM: {...}}}
 * every second. Reconnects with exponential backoff (cap 30s).
 */
export function useQuotes(symbols: string[]): Record<string, Quote> {
  // Quote updates are high-frequency, and several WS messages can land
  // between two renders. Merge into a ref in the WS handler (cheap) and
  // only materialize a fresh object — the one shallow clone React needs to
  // see a change — lazily in getSnapshot, so a burst of messages pays for
  // one clone instead of one per message. useSyncExternalStore (not a
  // ref read in render, which React disallows) is what makes reading a
  // ref-backed value during render safe under concurrent rendering.
  const dataRef = useRef<Record<string, Quote>>({});
  const versionRef = useRef(0);
  const snapshotRef = useRef<{ version: number; value: Record<string, Quote> }>({
    version: -1,
    value: {},
  });
  const listenersRef = useRef(new Set<() => void>());
  const key = symbols.slice().sort().join(",");
  const delayRef = useRef(1000);

  const subscribe = (onStoreChange: () => void) => {
    listenersRef.current.add(onStoreChange);
    return () => listenersRef.current.delete(onStoreChange);
  };

  const getSnapshot = () => {
    if (snapshotRef.current.version !== versionRef.current) {
      snapshotRef.current = { version: versionRef.current, value: { ...dataRef.current } };
    }
    return snapshotRef.current.value;
  };

  useEffect(() => {
    if (!key) return;
    let ws: WebSocket | null = null;
    let closed = false;
    let timer: ReturnType<typeof setTimeout>;

    const connect = () => {
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const token = useAuth.getState().token ?? "";
      ws = new WebSocket(`${proto}://${window.location.host}/ws/quotes`, [token]);
      ws.onopen = () => {
        delayRef.current = 1000;
        ws?.send(JSON.stringify({ subscribe: key.split(",") }));
      };
      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.quotes) {
            Object.assign(dataRef.current, data.quotes);
            versionRef.current += 1;
            listenersRef.current.forEach((listener) => listener());
          }
        } catch {
          /* ignore malformed frames */
        }
      };
      ws.onclose = () => {
        if (closed) return;
        timer = setTimeout(connect, delayRef.current);
        delayRef.current = Math.min(delayRef.current * 2, 30_000);
      };
    };
    connect();

    return () => {
      closed = true;
      clearTimeout(timer);
      ws?.close();
    };
  }, [key]);

  return useSyncExternalStore(subscribe, getSnapshot);
}
