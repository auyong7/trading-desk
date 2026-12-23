import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { pollWhileBackfilling } from "../lib/backfill";

describe("pollWhileBackfilling", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("calls fetchOnce immediately and stops if it's already settled", async () => {
    const fetchOnce = vi.fn().mockResolvedValue(false);
    pollWhileBackfilling(fetchOnce);

    await vi.advanceTimersByTimeAsync(0);
    expect(fetchOnce).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchOnce).toHaveBeenCalledTimes(1); // no further polling scheduled
  });

  it("re-polls on a fixed interval while fetchOnce reports still-waiting", async () => {
    const fetchOnce = vi.fn()
      .mockResolvedValueOnce(true)
      .mockResolvedValueOnce(true)
      .mockResolvedValueOnce(false);
    pollWhileBackfilling(fetchOnce);

    await vi.advanceTimersByTimeAsync(0);
    expect(fetchOnce).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchOnce).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchOnce).toHaveBeenCalledTimes(3);

    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchOnce).toHaveBeenCalledTimes(3); // settled — no more calls
  });

  it("gives up after the max attempt budget and calls onGiveUp exactly once", async () => {
    const fetchOnce = vi.fn().mockResolvedValue(true); // never settles
    const onGiveUp = vi.fn();
    pollWhileBackfilling(fetchOnce, onGiveUp);

    const MAX_POLL_ATTEMPTS = 40;
    for (let i = 0; i < MAX_POLL_ATTEMPTS; i++) {
      await vi.advanceTimersByTimeAsync(3000);
    }

    expect(fetchOnce).toHaveBeenCalledTimes(MAX_POLL_ATTEMPTS);
    expect(onGiveUp).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchOnce).toHaveBeenCalledTimes(MAX_POLL_ATTEMPTS); // no runaway polling past the budget
    expect(onGiveUp).toHaveBeenCalledTimes(1);
  });

  it("the returned cancel function stops all further polling", async () => {
    const fetchOnce = vi.fn().mockResolvedValue(true);
    const stop = pollWhileBackfilling(fetchOnce);

    await vi.advanceTimersByTimeAsync(0);
    expect(fetchOnce).toHaveBeenCalledTimes(1);

    stop();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchOnce).toHaveBeenCalledTimes(1);
  });

  it("passes an AbortSignal to fetchOnce and aborts it on cleanup", async () => {
    let seenSignal: AbortSignal | undefined;
    const fetchOnce = vi.fn((signal: AbortSignal) => {
      seenSignal = signal;
      return Promise.resolve(true);
    });
    const stop = pollWhileBackfilling(fetchOnce);

    await vi.advanceTimersByTimeAsync(0);
    expect(seenSignal?.aborted).toBe(false);

    stop();
    expect(seenSignal?.aborted).toBe(true);
  });
});
