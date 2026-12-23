import { FormEvent, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { LogIn, Moon, Sun } from "lucide-react";
import { errorText, loginRequest, verify2FARequest } from "../api/client";
import { ErrorNote } from "../components/ui";
import { useAuth } from "../stores/auth";
import { useUi } from "../stores/ui";
import { useT } from "../i18n";

export default function Login() {
  const t = useT();
  const { theme, toggleTheme, language, toggleLanguage } = useUi();
  const { token, email: signedInAs, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Without a token but with an email, ProtectedRoute restores the session.
  if (token || signedInAs) return <Navigate to="/" replace />;

  const goToDestination = () => {
    navigate((location.state as { from?: string })?.from ?? "/", { replace: true });
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await loginRequest(email, password);
      if (result.mfa_required && result.mfa_token) {
        setMfaToken(result.mfa_token);
        return;
      }
      login(result.access_token!, email);
      goToDestination();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const submitCode = async (e: FormEvent) => {
    e.preventDefault();
    if (!mfaToken) return;
    setBusy(true);
    setError(null);
    try {
      const tokens = await verify2FARequest(mfaToken, code);
      login(tokens.access_token, email);
      goToDestination();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex h-screen items-center justify-center px-4">
      <form onSubmit={mfaToken ? submitCode : submit} className="card w-full max-w-80 space-y-3 p-6 pb-12">
        <div className="flex justify-end gap-1">
          <button
            type="button"
            onClick={toggleLanguage}
            aria-label={t.layout.switchLanguageAria}
            title={t.layout.switchLanguageAria}
            className="focus-ring flex h-6 w-6 items-center justify-center rounded border border-transparent text-center text-[11px] font-normal text-zinc-400 transition-colors hover:border-zinc-700 hover:bg-zinc-800/40 hover:text-zinc-200"
          >
            {language === "en" ? "中" : "EN"}
          </button>
          <button
            type="button"
            onClick={toggleTheme}
            aria-label={theme === "dark" ? t.layout.switchToLightTheme : t.layout.switchToDarkTheme}
            title={theme === "dark" ? t.layout.switchToLightTheme : t.layout.switchToDarkTheme}
            className="focus-ring flex h-6 w-6 items-center justify-center rounded border border-transparent text-zinc-400 transition-colors hover:border-zinc-700 hover:bg-zinc-800/40 hover:text-zinc-200"
          >
            {theme === "dark"
              ? <Sun size={12} aria-hidden="true" />
              : <Moon size={12} aria-hidden="true" />}
          </button>
        </div>
        <div className="flex items-center justify-center gap-2 text-center text-xl font-bold tracking-tight text-emerald-500">
          <img src="/logo.svg" alt="" width={28} height={28} data-testid="brand-icon" className="h-7 w-7 shrink-0" />
          <span>{t.layout.brandPrefix}<span className="text-zinc-400">{t.layout.brandSuffix}</span></span>
        </div>
        {error && <ErrorNote id="login-error" text={error} />}
        {mfaToken ? (
          <>
            <div>
              <label className="label" htmlFor="totp-code">{t.loginPage.twoFactor.codeLabel}</label>
              <input id="totp-code" aria-describedby={error ? "login-error" : undefined} aria-invalid={error ? true : undefined} type="text" required autoFocus className="input w-full"
                     value={code} onChange={(e) => setCode(e.target.value)} />
              <p className="mt-1 text-[11px] text-zinc-500">{t.loginPage.twoFactor.codeHint}</p>
            </div>
            <div className="space-y-2 pt-2">
              <button type="submit" disabled={busy} className="btn-primary w-full">
                {busy ? t.loginPage.twoFactor.verifying : t.loginPage.twoFactor.verify}
              </button>
              <button type="button" className="btn w-full"
                      onClick={() => { setMfaToken(null); setCode(""); setError(null); }}>
                {t.loginPage.twoFactor.back}
              </button>
            </div>
          </>
        ) : (
          <>
            <div>
              <label className="label" htmlFor="email">{t.loginPage.emailLabel}</label>
              <input id="email" aria-describedby={error ? "login-error" : undefined} aria-invalid={error ? true : undefined} type="email" required className="input w-full"
                     value={email} onChange={(e) => setEmail(e.target.value)} />
            </div>
            <div>
              <label className="label" htmlFor="password">{t.loginPage.passwordLabel}</label>
              <input id="password" aria-describedby={error ? "login-error" : undefined} aria-invalid={error ? true : undefined} type="password" required className="input w-full"
                     value={password} onChange={(e) => setPassword(e.target.value)} />
            </div>
            <div className="pt-2">
              <button type="submit" disabled={busy} className="btn-primary w-full">
                <LogIn size={14} aria-hidden="true" />
                {busy ? t.loginPage.signingIn : t.loginPage.signIn}
              </button>
            </div>
          </>
        )}
      </form>
    </div>
  );
}
