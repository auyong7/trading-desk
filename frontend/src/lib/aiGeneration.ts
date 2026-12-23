/** Keep whichever stored AI result is newer. Page-load reads and Generate
 * clicks can resolve out of order; a late, older read must not replace a
 * result generated meanwhile. */
export function newerAi<T extends { generated_at?: string }>(prev: T | null, next: T): T {
  if (!prev?.generated_at) return next;
  if (!next.generated_at) return prev;
  return Date.parse(next.generated_at) >= Date.parse(prev.generated_at) ? next : prev;
}
