import { FormEvent, useEffect, useState } from "react";
import { api, errorText } from "../../api/client";
import { ErrorNote } from "../ui";
import { useT } from "../../i18n";

interface GoLiveReadiness {
  ready: boolean;
  checks: { check: string; passed: boolean; detail: string }[];
}

const EMPTY = { api_key: "", secret_key: "", code: "", reason: "" };

/** Shown when the admin picks "Live": the server's readiness checks, and the
 * live keys, authenticator code and reason it needs to make the switch. */
export default function GoLiveForm({ t, onDone }: {
  t: ReturnType<typeof useT>;
  onDone: () => Promise<void>;
}) {
  const s = t.settingsPage.goLive;
  const [readiness, setReadiness] = useState<GoLiveReadiness | null>(null);
  const [values, setValues] = useState(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.get<GoLiveReadiness>("/settings/system/go-live").then(setReadiness, (err) => setError(errorText(err)));
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post("/settings/system/go-live", values);
      await onDone();
    } catch (err) {
      setError(errorText(err));
      setValues((v) => ({ ...v, code: "" })); // each code works once
    } finally {
      setBusy(false);
    }
  };

  const fields = [
    { name: "api_key", label: s.apiKeyLabel, type: "password" },
    { name: "secret_key", label: s.secretKeyLabel, type: "password" },
    { name: "code", label: s.codeLabel, type: "text" },
    { name: "reason", label: s.reasonLabel, type: "text" },
  ] as const;

  return (
    <form onSubmit={submit} className="space-y-3 py-3">
      <p className="text-[11px] text-zinc-500">{s.hint}</p>
      {readiness && (
        <ul className="space-y-1 text-xs">
          {readiness.checks.map((c) => (
            <li key={c.check} className={c.passed ? "text-emerald-400" : "text-red-400"}>
              {c.passed ? "✓" : "✗"} {c.check}: {c.detail}
            </li>
          ))}
        </ul>
      )}
      {fields.map((f) => (
        <div key={f.name}>
          <label className="label normal-case !text-xs" htmlFor={`go-live-${f.name}`}>{f.label}</label>
          <input id={`go-live-${f.name}`} type={f.type} autoComplete="off" className="input w-full"
                 value={values[f.name]}
                 onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))} />
        </div>
      ))}
      <button type="submit" className="btn-danger"
              disabled={busy || Object.values(values).some((v) => !v.trim())}>
        {s.submit}
      </button>
      {error && <ErrorNote text={error} />}
    </form>
  );
}
