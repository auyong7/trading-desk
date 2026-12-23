import { useAuth } from "../stores/auth";
import { getT } from "../i18n";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : `HTTP ${status}`);
    this.status = status;
    this.detail = detail;
  }
}

interface TokenPair {
  access_token: string;
}

interface LoginResult {
  access_token?: string;
  mfa_required: boolean;
  mfa_token?: string;
}

type RefreshResult = "ok" | "denied" | "unavailable";
let refreshInFlight: Promise<RefreshResult> | null = null;

/** Exchange the httpOnly refresh cookie for a new access token. Shared
 *  across concurrent callers so only one /auth/refresh call goes out, and
 *  one tab at a time, because each refresh cookie works once. */
export async function refreshSession(): Promise<RefreshResult> {
  const { setTokens } = useAuth.getState();
  const refresh = async (): Promise<RefreshResult> => {
    try {
      const resp = await fetch("/auth/refresh", { method: "POST", credentials: "same-origin" });
      if (!resp.ok) return resp.status === 401 ? "denied" : "unavailable";
      const data = (await resp.json()) as TokenPair;
      setTokens(data.access_token);
      return "ok";
    } catch {
      return "unavailable";
    }
  };
  refreshInFlight ??= (async () => {
    try {
      // navigator.locks is missing on plain http and in tests
      return await (navigator.locks ? navigator.locks.request("tp-refresh", refresh) : refresh());
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

async function request<T>(method: string, path: string, body?: unknown,
                          isRetry = false, signal?: AbortSignal): Promise<T> {
  const token = useAuth.getState().token;
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  const resp = await fetch(path, {
    method,
    credentials: "same-origin",
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal,
  });

  if (resp.status === 401) {
    // access token expired: renew silently once, then retry the request
    if (!isRetry && (await refreshSession()) === "ok") {
      return request<T>(method, path, body, true, signal);
    }
    // refresh failed or already retried — ProtectedRoute redirects to login
    useAuth.getState().logout();
  }
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try {
      detail = (await resp.json()).detail ?? detail;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as T;
}

// `signal`: pass an AbortSignal to cancel a request whose response would
// otherwise arrive after it's no longer wanted (e.g. the user switched to a
// different symbol before a slower request settled) — see lib/backfill.ts's
// pollWhileBackfilling for the pattern this exists for.
export const api = {
  get: <T>(path: string, signal?: AbortSignal) => request<T>("GET", path, undefined, false, signal),
  post: <T>(path: string, body?: unknown, signal?: AbortSignal) =>
    request<T>("POST", path, body, false, signal),
  put: <T>(path: string, body?: unknown, signal?: AbortSignal) =>
    request<T>("PUT", path, body, false, signal),
  del: <T>(path: string, signal?: AbortSignal) => request<T>("DELETE", path, undefined, false, signal),
};

/** OAuth2 password flow — form-encoded, not JSON. When the account has 2FA
 * enabled, this returns mfa_required=true + a short-lived mfa_token instead
 * of tokens; call verify2FARequest to complete login. */
export async function loginRequest(email: string, password: string): Promise<LoginResult> {
  const resp = await fetch("/auth/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ username: email, password }),
  });
  if (!resp.ok) {
    let detail = "Login failed";
    try {
      detail = (await resp.json()).detail ?? detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as LoginResult;
}

export async function verify2FARequest(mfaToken: string, code: string): Promise<TokenPair> {
  const resp = await fetch("/auth/login/verify-2fa", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mfa_token: mfaToken, code }),
  });
  if (!resp.ok) {
    let detail = "Invalid two-factor code";
    try {
      detail = (await resp.json()).detail ?? detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as TokenPair;
}

/** True for the error a fetch() throws when its AbortSignal fires — a
 * cancelled-in-flight request, not a real failure, so callers should
 * usually skip both their error state and any fallback state update. */
export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function errorText(err: unknown): string {
  const raw = (() => {
    if (err instanceof ApiError) {
      return typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
    }
    return err instanceof Error ? err.message : String(err);
  })();
  // A handful of backend error strings are fixed/deterministic rather than
  // free-form — worth translating rather than leaving as raw English.
  return getT().common.apiErrorTranslations[raw] ?? raw;
}

export async function uploadAvatar(file: File): Promise<{ avatar_url: string }> {
  const { token } = useAuth.getState();
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  const formData = new FormData();
  formData.append("file", file);
  const resp = await fetch("/auth/avatar", { method: "POST", headers, body: formData });
  if (!resp.ok) {
    let detail = "Avatar upload failed";
    try {
      detail = (await resp.json()).detail ?? detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as { avatar_url: string };
}
