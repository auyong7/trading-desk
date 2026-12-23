import { useState } from "react";
import { errorText } from "../api/client";

/** Two-step destructive action: the first click arms an id (auto-disarms after 4s), the
 *  second click on the same id runs it. Tracks busy/error for the run. */
export function useConfirmedAction(run: (id: string) => Promise<void>) {
  const [armed, setArmed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const execute = async (id: string) => {
    setArmed(null);
    setBusy(true);
    setError(null);
    try {
      await run(id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const click = (id: string) => {
    if (armed === id) {
      execute(id);
    } else {
      setArmed(id);
      setTimeout(() => setArmed((cur) => (cur === id ? null : cur)), 4000);
    }
  };

  return { armed, busy, error, click };
}
