import { api } from "../api/client";

/** US equity ticker shape: 1-10 chars, starts with a letter, allows share-class dots/dashes (e.g. BRK.B). */
const TICKER_PATTERN = /^[A-Z][A-Z.-]{0,9}$/;

export function isValidTicker(symbol: string): boolean {
  return TICKER_PATTERN.test(symbol);
}

/** Confirms a symbol is a real tradeable ticker, not just a valid-looking
 * shape (e.g. "ZZZ" matches the format but isn't a tradeable ticker).
 * Backed by the nightly-synced universe table — instant, no live Polygon
 * call — so it doesn't wait on OHLCV/meta backfill the way checking for
 * price history directly used to. */
export async function symbolExists(symbol: string): Promise<boolean> {
  try {
    const r = await api.get<{ symbol: string; exists: boolean }>(
      `/data/symbol-exists/${encodeURIComponent(symbol)}`);
    return r.exists;
  } catch {
    return false;
  }
}
