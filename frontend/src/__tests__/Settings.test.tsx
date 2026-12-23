import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Settings from "../pages/Settings";
import { useAuth } from "../stores/auth";
import { useUi } from "../stores/ui";

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return {
    ...actual,
    uploadAvatar: vi.fn(),
    api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn() },
  };
});

describe("Settings — avatar upload", () => {
  beforeEach(async () => {
    useAuth.setState({
      email: "me@x.com", token: "tok",
      profile: { id: 1, email: "me@x.com", avatar_url: null, is_admin: false },
    });
    const { uploadAvatar } = await import("../api/client");
    vi.mocked(uploadAvatar).mockClear();
  });

  it("uploads a valid image and refreshes the profile", async () => {
    const { uploadAvatar } = await import("../api/client");
    vi.mocked(uploadAvatar).mockResolvedValue({ avatar_url: "/uploads/avatars/1.png" });
    render(<Settings />);

    const file = new File(["x"], "avatar.png", { type: "image/png" });
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => expect(uploadAvatar).toHaveBeenCalledWith(file));
    expect(await screen.findByText(/avatar updated/i)).toBeInTheDocument();
  });

  it("rejects a non-image file before calling the API", async () => {
    const { uploadAvatar } = await import("../api/client");
    render(<Settings />);

    const file = new File(["x"], "notes.txt", { type: "text/plain" });
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [file] } });

    expect(await screen.findByText(/png, jpeg, or webp/i)).toBeInTheDocument();
    expect(uploadAvatar).not.toHaveBeenCalled();
  });

  it("hides Remove Avatar when there is no avatar set", async () => {
    // TwoFactorPanel fetches its own status on mount and renders nothing
    // (`if (!status) return null`) until that resolves — give it a real
    // value so the resulting state update happens inside this test's
    // act() boundary instead of leaking into whatever runs next.
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockResolvedValue({ enabled: false });
    render(<Settings />);
    await screen.findByText(/two-factor authentication/i);
    expect(screen.queryByRole("button", { name: /remove avatar/i })).not.toBeInTheDocument();
  });

  it("removes the avatar and refreshes the profile", async () => {
    useAuth.setState({
      email: "me@x.com", token: "tok",
      profile: { id: 1, email: "me@x.com", avatar_url: "/uploads/avatars/1.png", is_admin: false },
    });
    const { api } = await import("../api/client");
    vi.mocked(api.del).mockResolvedValue({});
    render(<Settings />);

    fireEvent.click(await screen.findByRole("button", { name: /remove avatar/i }));

    await waitFor(() => expect(api.del).toHaveBeenCalledWith("/auth/avatar"));
    expect(await screen.findByText(/avatar removed/i)).toBeInTheDocument();
  });
});

describe("Settings — change password", () => {
  beforeEach(() => {
    useAuth.setState({ email: "me@x.com", token: "tok", profile: null });
  });

  it("shows an error when the new password and confirmation don't match", async () => {
    render(<Settings />);
    fireEvent.change(screen.getByLabelText(/current password/i), { target: { value: "old12345" } });
    fireEvent.change(screen.getByLabelText(/^new password$/i), { target: { value: "new-pass-1234" } });
    fireEvent.change(screen.getByLabelText(/confirm new password/i), { target: { value: "different" } });
    fireEvent.click(screen.getByRole("button", { name: /change password/i }));

    expect(await screen.findByText(/don't match/i)).toBeInTheDocument();
    const { api } = await import("../api/client");
    expect(api.post).not.toHaveBeenCalled();
  });

  it("submits the change and shows success", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.post).mockResolvedValue({ message: "Password changed", revoked_sessions: 1 });
    render(<Settings />);
    fireEvent.change(screen.getByLabelText(/current password/i), { target: { value: "old12345" } });
    fireEvent.change(screen.getByLabelText(/^new password$/i), { target: { value: "new-pass-1234" } });
    fireEvent.change(screen.getByLabelText(/confirm new password/i), { target: { value: "new-pass-1234" } });
    fireEvent.click(screen.getByRole("button", { name: /change password/i }));

    expect(await screen.findByText(/other sessions have been signed out/i)).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith("/auth/change-password", {
      current_password: "old12345", new_password: "new-pass-1234",
    });
  });
});

describe("Settings — two-factor authentication", () => {
  beforeEach(async () => {
    useAuth.setState({ email: "me@x.com", token: "tok", profile: null });
    const { api } = await import("../api/client");
    vi.mocked(api.post).mockReset();
  });

  it("sends the password when starting the setup", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockResolvedValue({ enabled: false });
    vi.mocked(api.post).mockResolvedValue({ secret: "ABC", otpauth_uri: "", qr_code_data_uri: "data:," });
    render(<Settings />);
    fireEvent.change(await screen.findByLabelText(/enter your password to start/i), { target: { value: "old12345" } });
    fireEvent.click(screen.getByRole("button", { name: /enable 2fa/i }));
    expect(await screen.findByText("ABC")).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith("/auth/2fa/setup", { password: "old12345" });
  });

  it("asks for a code when changing the password with 2FA on", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockResolvedValue({ enabled: true });
    vi.mocked(api.post).mockResolvedValue({ message: "Password changed", revoked_sessions: 0 });
    render(<Settings />);
    const form = within(screen.getByRole("button", { name: /^change password$/i }).closest("form")!);
    fireEvent.change(await form.findByLabelText(/current 2fa code/i), { target: { value: "123456" } });
    fireEvent.change(form.getByLabelText(/current password/i), { target: { value: "old12345" } });
    fireEvent.change(form.getByLabelText(/^new password$/i), { target: { value: "new-pass-1234" } });
    fireEvent.change(form.getByLabelText(/confirm new password/i), { target: { value: "new-pass-1234" } });
    fireEvent.click(form.getByRole("button"));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/auth/change-password", {
      current_password: "old12345", new_password: "new-pass-1234", code: "123456",
    }));
  });
});

describe("Settings — logout other sessions", () => {
  beforeEach(async () => {
    useAuth.setState({ email: "me@x.com", token: "tok", profile: null });
    const { api } = await import("../api/client");
    vi.mocked(api.post).mockClear();
  });

  it("requires a second click to confirm before calling the API", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.post).mockResolvedValue({ revoked: 2 });
    render(<Settings />);

    fireEvent.click(screen.getByRole("button", { name: /log out of all other sessions/i }));
    expect(api.post).not.toHaveBeenCalled();
    const confirmButton = await screen.findByRole("button", { name: /click again to confirm/i });

    fireEvent.click(confirmButton);

    expect(await screen.findByText(/2 other sessions have been signed out/i)).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith("/auth/logout-others");
  });

  it("cancel reverts the confirm state without calling the API", async () => {
    const { api } = await import("../api/client");
    render(<Settings />);

    fireEvent.click(screen.getByRole("button", { name: /log out of all other sessions/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^cancel$/i }));

    expect(screen.getByRole("button", { name: /log out of all other sessions/i })).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });
});

/** The admin column renders BrokerSettingsPanel, AiSettingsPanel, and
 * AutoExecutePanel, whose rows reuse the same "Turn On"/"Turn Off" labels,
 * and whose hint text cross-references each other's section titles — scope
 * queries by matching only the Section's own `.card-title` element (never a
 * hint paragraph mentioning that title in passing) so the
 * identically-labeled buttons across cards can't be confused for one
 * another. */
function panelByTitle(titlePattern: RegExp): ReturnType<typeof within> {
  const title = Array.from(document.querySelectorAll(".card-title"))
    .find((el) => titlePattern.test(el.textContent ?? ""));
  if (!title) throw new Error(`No .card-title matching ${titlePattern}`);
  return within(title.closest(".card") as HTMLElement);
}
const brokerSettingsPanel = () => panelByTitle(/broker settings/i);
const aiSettingsPanel = () => panelByTitle(/ai settings/i);
const autoExecutePanel = () => panelByTitle(/automated trade execution/i);

describe("Settings — Broker/AI Settings split", () => {
  beforeEach(async () => {
    useAuth.setState({
      email: "me@x.com", token: "tok",
      profile: { id: 1, email: "me@x.com", avatar_url: null, is_admin: true },
    });
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockClear();
    vi.mocked(api.post).mockClear();
    vi.mocked(api.put).mockClear();
    vi.mocked(api.del).mockClear();
  });

  it("puts Alpaca keys under Broker Settings and the Anthropic key under AI Settings", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "ANTHROPIC_API_KEY", configured: true, value: null, masked_value: "••••1234", updated_at: null, updated_by: null },
          { key: "ALPACA_PAPER", configured: true, value: "true", masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      if (path === "/settings/system/ai-jobs/status") return { running: {} } as unknown;
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
    render(<Settings />);

    expect(await aiSettingsPanel().findByText("••••1234")).toBeInTheDocument();
    // ALPACA_PAPER is a radio-button group — the current value shows as the
    // highlighted option, not a raw "true"/"false" text value.
    expect(await brokerSettingsPanel().findByRole("radio", { name: /paper/i }))
      .toHaveAttribute("aria-checked", "true");
    expect(brokerSettingsPanel().getByRole("radio", { name: /live/i })).toHaveAttribute("aria-checked", "false");
    // Not cross-leaked into the other card.
    expect(brokerSettingsPanel().queryByText("ANTHROPIC_API_KEY")).not.toBeInTheDocument();
    expect(aiSettingsPanel().queryByText("ALPACA_PAPER")).not.toBeInTheDocument();
  });

  it("saves a new Anthropic key from the AI Settings card", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "ANTHROPIC_API_KEY", configured: false, value: null, masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      if (path === "/settings/system/ai-jobs/status") return { running: {} } as unknown;
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    const input = await aiSettingsPanel().findByPlaceholderText(/new value/i);
    fireEvent.change(input, { target: { value: "sk-ant-newkey" } });
    fireEvent.click(aiSettingsPanel().getAllByRole("button", { name: /^save$/i })[0]);

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      "/settings/system/ANTHROPIC_API_KEY", { value: "sk-ant-newkey" },
    ));
  });

  it("saves a new Alpaca key from the Broker Settings card", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "ALPACA_API_KEY", configured: false, value: null, masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      if (path === "/settings/system/ai-jobs/status") return { running: {} } as unknown;
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    const input = await brokerSettingsPanel().findByPlaceholderText(/new value/i);
    fireEvent.change(input, { target: { value: "AKIANEWKEY" } });
    fireEvent.click(brokerSettingsPanel().getAllByRole("button", { name: /^save$/i })[0]);

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      "/settings/system/ALPACA_API_KEY", { value: "AKIANEWKEY" },
    ));
  });

  it("switches to live only through the go-live form", async () => {
    const { api } = await import("../api/client");
    const checks = [{ check: "At least 60 paper market days", passed: false, detail: "3 days" }];
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "ALPACA_PAPER", configured: true, has_db_row: true, value: "true", masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      if (path === "/settings/system/go-live") return { ready: false, checks } as unknown;
      if (path === "/settings/system/ai-jobs/status") return { running: {} } as unknown;
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
    vi.mocked(api.post).mockResolvedValue({ ready: true, checks: [] });
    render(<Settings />);

    fireEvent.click(await brokerSettingsPanel().findByRole("radio", { name: /live/i }));
    expect(brokerSettingsPanel().getByRole("button", { name: /^save$/i })).toBeDisabled();
    expect(await brokerSettingsPanel().findByText(/60 paper market days/i)).toBeInTheDocument();
    expect(brokerSettingsPanel().getByText(/3 days/)).toBeInTheDocument();

    const submit = brokerSettingsPanel().getByRole("button", { name: /switch to live/i });
    expect(submit).toBeDisabled();
    for (const [label, value] of [
      [/live api key/i, "LIVEKEY"], [/live secret key/i, "LIVESECRET"],
      [/authenticator code/i, "123456"], [/reason/i, "Paper period finished"],
    ] as const) {
      fireEvent.change(brokerSettingsPanel().getByLabelText(label), { target: { value } });
    }
    fireEvent.click(submit);
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/settings/system/go-live", {
      api_key: "LIVEKEY", secret_key: "LIVESECRET", code: "123456", reason: "Paper period finished",
    }));
    expect(api.put).not.toHaveBeenCalled();
  });
});

describe("Settings — Auto Execute panel", () => {
  beforeEach(async () => {
    useAuth.setState({
      email: "me@x.com", token: "tok",
      profile: { id: 1, email: "me@x.com", avatar_url: null, is_admin: true },
    });
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockClear();
    vi.mocked(api.post).mockClear();
    vi.mocked(api.put).mockClear();
    vi.mocked(api.del).mockClear();
  });

  it("toggles auto-execute via the existing execution endpoint", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") return [] as unknown;
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
    vi.mocked(api.post).mockResolvedValue({ enabled: true });
    render(<Settings />);

    const toggle = await autoExecutePanel().findByRole("button", { name: /^turn on$/i });
    fireEvent.click(toggle);

    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/execution/auto-execute", { enabled: true }));
  });

  it("toggles the AUTO_EXECUTE_AI_SETUPS fallback default via /settings/system", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "AUTO_EXECUTE_AI_SETUPS", configured: true, has_db_row: true, value: "false", masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    // both the live toggle (mocked "enabled: false") and this fallback
    // default (value: "false") render a "Turn On" button — the fallback
    // default's is the second one, right below the live toggle.
    const toggles = await autoExecutePanel().findAllByRole("button", { name: /^turn on$/i });
    fireEvent.click(toggles[1]);

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      "/settings/system/AUTO_EXECUTE_AI_SETUPS", { value: "true" },
    ));
  });

  it("blocks enabling auto-execute (live and fallback default) when not in paper mode", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "AUTO_EXECUTE_AI_SETUPS", configured: true, has_db_row: true, value: "false", masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      return { enabled: false, paper_mode: false, ai_configured: true } as unknown;
    });
    render(<Settings />);

    const toggles = await autoExecutePanel().findAllByRole("button", { name: /^turn on$/i });
    expect(toggles[0]).toBeDisabled();
    expect(toggles[1]).toBeDisabled();
    fireEvent.click(toggles[0]);
    fireEvent.click(toggles[1]);

    expect(api.post).not.toHaveBeenCalledWith("/execution/auto-execute", expect.anything());
    expect(api.put).not.toHaveBeenCalledWith("/settings/system/AUTO_EXECUTE_AI_SETUPS", expect.anything());
  });

  it("blocks enabling auto-execute when the AI key isn't configured, but still allows disabling", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "AUTO_EXECUTE_AI_SETUPS", configured: true, has_db_row: true, value: "true", masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      return { enabled: true, paper_mode: true, ai_configured: false } as unknown;
    });
    vi.mocked(api.post).mockResolvedValue({ enabled: false });
    render(<Settings />);

    // Both controls are currently ON, so both render "Turn Off" and must stay
    // clickable — the guard only blocks the OFF -> ON transition.
    const toggles = await autoExecutePanel().findAllByRole("button", { name: /^turn off$/i });
    expect(toggles[0]).not.toBeDisabled();
    fireEvent.click(toggles[0]);

    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/execution/auto-execute", { enabled: false }));
  });
});

describe("Settings — Scheduled Jobs panel", () => {
  const ANTHROPIC_CONFIGURED_ROW = {
    key: "ANTHROPIC_API_KEY", configured: true, value: null,
    masked_value: "••••1234", updated_at: null, updated_by: null,
  };

  beforeEach(async () => {
    useAuth.setState({
      email: "me@x.com", token: "tok",
      profile: { id: 1, email: "me@x.com", avatar_url: null, is_admin: true },
    });
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockClear();
    vi.mocked(api.post).mockClear();
    vi.mocked(api.put).mockClear();
    vi.mocked(api.del).mockClear();
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") return [ANTHROPIC_CONFIGURED_ROW] as unknown;
      if (path === "/settings/system/ai-jobs/status") return { running: {} } as unknown;
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
  });

  const aiJobsPanel = () => panelByTitle(/scheduled jobs/i);

  it("shows a Cancel button with the returned task_id after Generate Now, and cancels it", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.post).mockResolvedValue({ task_id: "abc-123" });
    render(<Settings />);

    const generateButtons = await aiJobsPanel().findAllByRole("button", { name: /generate now/i });
    fireEvent.click(generateButtons[0]);

    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/settings/system/ai-jobs/auto_trade_setups/run"));

    const cancelButton = await aiJobsPanel().findByRole("button", { name: /^cancel$/i });
    vi.mocked(api.del).mockResolvedValue({});
    fireEvent.click(cancelButton);

    await waitFor(() => expect(api.del).toHaveBeenCalledWith("/settings/system/ai-jobs/tasks/abc-123"));
    // Cancelling clears the tracked task — the row reverts to "Generate Now".
    expect(await aiJobsPanel().findAllByRole("button", { name: /generate now/i })).toHaveLength(2);
  });

  it("toggles a job on via its own settings key", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    const toggles = await aiJobsPanel().findAllByRole("button", { name: /^turn on$/i });
    fireEvent.click(toggles[0]);

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      "/settings/system/AI_JOB_AUTO_TRADE_SETUPS_ENABLED", { value: "true" },
    ));
  });

  it("lists only the still-scheduled jobs (brief, playbooks and sector rotation are click-only)", async () => {
    render(<Settings />);
    expect(await aiJobsPanel().findAllByRole("button", { name: /generate now/i })).toHaveLength(2);
    expect(aiJobsPanel().queryByText(/daily brief/i)).toBeNull();
    expect(aiJobsPanel().queryByText(/earnings playbook/i)).toBeNull();
    expect(aiJobsPanel().queryByText(/sector rotation/i)).toBeNull();
  });

  it("restores the Cancel button from the server on mount, surviving a refresh", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") return [ANTHROPIC_CONFIGURED_ROW] as unknown;
      if (path === "/settings/system/ai-jobs/status") {
        return { running: { weekly_digest: "still-going-456" } } as unknown;
      }
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
    render(<Settings />);

    // Never clicked Generate Now in this test — the Cancel button must come
    // purely from GET /settings/system/ai-jobs/status reporting the task as
    // still active/reserved on the worker.
    const cancelButton = await aiJobsPanel().findByRole("button", { name: /^cancel$/i });
    expect(cancelButton).toBeInTheDocument();

    vi.mocked(api.del).mockResolvedValue({});
    fireEvent.click(cancelButton);
    await waitFor(() => expect(api.del).toHaveBeenCalledWith(
      "/settings/system/ai-jobs/tasks/still-going-456",
    ));
  });

  it("disables Generate Now (but not the on/off toggle) when the Anthropic key isn't configured", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "ANTHROPIC_API_KEY", configured: false, value: null, masked_value: null, updated_at: null, updated_by: null },
          { key: "AI_JOB_AUTO_TRADE_SETUPS_ENABLED", configured: true, has_db_row: true, value: "true", masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      if (path === "/settings/system/ai-jobs/status") return { running: {} } as unknown;
      return { enabled: false, paper_mode: true, ai_configured: false } as unknown;
    });
    render(<Settings />);

    // AI_JOB_AUTO_TRADE_SETUPS_ENABLED is "on", so its own button is "Turn Off";
    // the other is "Turn On" — both directions stay clickable without a
    // key, since the Status column (not the toggle) is what communicates
    // "can't run". Only "Generate Now" — an immediate real Anthropic call —
    // is blocked.
    const turnOff = await aiJobsPanel().findAllByRole("button", { name: /^turn off$/i });
    expect(turnOff).toHaveLength(1);
    expect(turnOff[0]).not.toBeDisabled();

    const turnOn = aiJobsPanel().getAllByRole("button", { name: /^turn on$/i });
    expect(turnOn).toHaveLength(1);
    for (const button of turnOn) expect(button).not.toBeDisabled();

    const generateNow = aiJobsPanel().getAllByRole("button", { name: /generate now/i });
    expect(generateNow).toHaveLength(2);
    for (const button of generateNow) expect(button).toBeDisabled();

    // Status column shows both dimensions — the stored on/off preference
    // AND that it can't actually run — rather than collapsing to one.
    expect(aiJobsPanel().getAllByText(/blocked/i).length).toBe(2);
    expect(aiJobsPanel().getByText(/^on, blocked/i)).toBeInTheDocument();
    expect(aiJobsPanel().getAllByText(/^off, blocked/i).length).toBe(1);
  });

  it("lets the admin turn a job on before the Anthropic key is configured", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") {
        return [
          { key: "ANTHROPIC_API_KEY", configured: false, value: null, masked_value: null, updated_at: null, updated_by: null },
        ] as unknown;
      }
      if (path === "/settings/system/ai-jobs/status") return { running: {} } as unknown;
      return { enabled: false, paper_mode: true, ai_configured: false } as unknown;
    });
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    const toggles = await aiJobsPanel().findAllByRole("button", { name: /^turn on$/i });
    fireEvent.click(toggles[0]);

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      "/settings/system/AI_JOB_AUTO_TRADE_SETUPS_ENABLED", { value: "true" },
    ));
  });
});

describe("Settings — AI provider & model", () => {
  const aiJobsPanel = () => panelByTitle(/scheduled jobs/i);
  const row = (key: string, extra: Record<string, unknown>) => ({
    key, configured: true, has_db_row: true, value: null, masked_value: null,
    updated_at: null, updated_by: null, ...extra,
  });
  const mockSettings = async (rows: unknown[]) => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === "/settings/system") return rows as unknown;
      if (path === "/settings/system/ai-jobs/status") return { running: {} } as unknown;
      return { enabled: false, paper_mode: true, ai_configured: true } as unknown;
    });
    return api;
  };

  beforeEach(async () => {
    useAuth.setState({
      email: "me@x.com", token: "tok",
      profile: { id: 1, email: "me@x.com", avatar_url: null, is_admin: true },
    });
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockClear();
    vi.mocked(api.put).mockClear();
    vi.mocked(api.del).mockClear();
  });

  it("renders AI_PROVIDER as a radio group and saves the chosen provider", async () => {
    const api = await mockSettings([row("AI_PROVIDER", { value: "anthropic" })]);
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    const group = await aiSettingsPanel().findByRole("radiogroup", { name: "AI_PROVIDER" });
    expect(within(group).getByRole("radio", { name: /anthropic/i })).toHaveAttribute("aria-checked", "true");
    expect(within(group).getByRole("radio", { name: /openai/i })).toHaveAttribute("aria-checked", "false");

    fireEvent.click(within(group).getByRole("radio", { name: /openai/i }));
    fireEvent.click(aiSettingsPanel().getAllByRole("button", { name: /^save$/i })[0]);
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      "/settings/system/AI_PROVIDER", { value: "openai" },
    ));
  });

  it("resets AI_PROVIDER to anthropic", async () => {
    const api = await mockSettings([row("AI_PROVIDER", { value: "openai" })]);
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    await aiSettingsPanel().findByRole("radiogroup", { name: "AI_PROVIDER" });
    fireEvent.click(aiSettingsPanel().getByRole("button", { name: /^reset$/i }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      "/settings/system/AI_PROVIDER", { value: "anthropic" },
    ));
  });

  it("lists rows as rate limit, provider, Anthropic key, OpenAI key, model", async () => {
    await mockSettings([
      row("ANTHROPIC_API_KEY", {}), row("AI_MODEL", { value: "claude-sonnet-5" }),
      row("OPENAI_API_KEY", {}), row("AI_PROVIDER", { value: "anthropic" }),
      row("AI_RATE_LIMIT_PER_MINUTE", { value: "5" }),
    ]);
    render(<Settings />);

    await aiSettingsPanel().findByRole("radiogroup", { name: "AI_PROVIDER" });
    const text = aiSettingsPanel().getByText("AI_RATE_LIMIT_PER_MINUTE").closest(".card")!.textContent!;
    const order = ["AI_RATE_LIMIT_PER_MINUTE", "AI_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AI_MODEL"]
      .map((k) => text.indexOf(k));
    expect(order.every((i) => i >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
  });

  it("only lets the admin key in the active provider's API key", async () => {
    await mockSettings([
      row("AI_PROVIDER", { value: "anthropic" }),
      row("ANTHROPIC_API_KEY", { configured: false }),
      row("OPENAI_API_KEY", { configured: false }),
    ]);
    render(<Settings />);

    expect(await aiSettingsPanel().findByLabelText("ANTHROPIC_API_KEY")).toBeEnabled();
    expect(aiSettingsPanel().getByLabelText("OPENAI_API_KEY")).toBeDisabled();
  });

  it("enables the OpenAI key and disables the Anthropic key when OpenAI is the saved provider", async () => {
    await mockSettings([
      row("AI_PROVIDER", { value: "openai" }),
      row("ANTHROPIC_API_KEY", { masked_value: "••••1234" }),
      row("OPENAI_API_KEY", { masked_value: "••••abcd" }),
    ]);
    render(<Settings />);

    expect(await aiSettingsPanel().findByLabelText("OPENAI_API_KEY")).toBeEnabled();
    expect(aiSettingsPanel().getByLabelText("ANTHROPIC_API_KEY")).toBeDisabled();
    expect(aiSettingsPanel().getByText("••••abcd")).toBeInTheDocument();
  });

  it("offers Claude models in the AI_MODEL dropdown for Anthropic and saves the pick", async () => {
    const api = await mockSettings([
      row("AI_PROVIDER", { value: "anthropic" }),
      row("AI_MODEL", { value: "claude-sonnet-5" }),
    ]);
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    const select = await aiSettingsPanel().findByRole("combobox", { name: "AI_MODEL" });
    const options = within(select).getAllByRole("option").map((o) => (o as HTMLOptionElement).value);
    expect(options.every((v) => v === "" || v.startsWith("claude-"))).toBe(true);
    expect(select).toHaveValue("claude-sonnet-5");

    fireEvent.change(select, { target: { value: "claude-haiku-4-5-20251001" } });
    fireEvent.click(within(select.parentElement!).getByRole("button", { name: /^save$/i }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      "/settings/system/AI_MODEL", { value: "claude-haiku-4-5-20251001" },
    ));
  });

  it("offers OpenAI models when OpenAI is the provider and shows its default instead of a leftover Claude model", async () => {
    await mockSettings([
      row("AI_PROVIDER", { value: "openai" }),
      row("AI_MODEL", { value: "claude-sonnet-5" }),
    ]);
    render(<Settings />);

    const select = await aiSettingsPanel().findByRole("combobox", { name: "AI_MODEL" });
    const options = within(select).getAllByRole("option").map((o) => (o as HTMLOptionElement).value);
    expect(options.some((v) => v.startsWith("gpt-"))).toBe(true);
    expect(options.some((v) => v.startsWith("claude-"))).toBe(false);
    expect(select).toHaveValue("gpt-5.6-terra");
    expect(within(select.parentElement!).getByRole("button", { name: /^save$/i })).toBeDisabled();
  });

  it("shows the Anthropic default instead of a leftover OpenAI model", async () => {
    await mockSettings([
      row("AI_PROVIDER", { value: "anthropic" }),
      row("AI_MODEL", { value: "gpt-5.6-sol" }),
    ]);
    render(<Settings />);

    const select = await aiSettingsPanel().findByRole("combobox", { name: "AI_MODEL" });
    expect(select).toHaveValue("claude-sonnet-5");
  });

  it("keeps a saved model that isn't in the dropdown list when it belongs to the active provider", async () => {
    await mockSettings([
      row("AI_PROVIDER", { value: "openai" }),
      row("AI_MODEL", { value: "gpt-4.1" }),
    ]);
    render(<Settings />);

    const select = await aiSettingsPanel().findByRole("combobox", { name: "AI_MODEL" });
    expect(select).toHaveValue("gpt-4.1");
  });

  it.each([["openai", "gpt-5.6-terra"], ["anthropic", "claude-sonnet-5"]])(
    "shows the %s default (%s) as selected when no model has been chosen", async (provider, expected) => {
      await mockSettings([row("AI_PROVIDER", { value: provider }), row("AI_MODEL", { value: "" })]);
      render(<Settings />);

      const select = await aiSettingsPanel().findByRole("combobox", { name: "AI_MODEL" });
      expect(select).toHaveValue(expected);
    });

  it("resets AI_MODEL to the active provider's default model, not the first (cheapest) entry", async () => {
    const api = await mockSettings([
      row("AI_PROVIDER", { value: "openai" }),
      row("AI_MODEL", { value: "gpt-5.6-sol" }),
    ]);
    vi.mocked(api.put).mockResolvedValue({});
    render(<Settings />);

    const select = await aiSettingsPanel().findByRole("combobox", { name: "AI_MODEL" });
    fireEvent.click(within(select.parentElement!).getByRole("button", { name: /^reset$/i }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/settings/system/AI_MODEL", { value: "gpt-5.6-terra" }));
  });

  it.each([["openai"], ["anthropic"]])("labels each %s model with its tier and sorts cheapest first", async (provider) => {
    await mockSettings([row("AI_PROVIDER", { value: provider }), row("AI_MODEL", { value: "" })]);
    render(<Settings />);

    const select = await aiSettingsPanel().findByRole("combobox", { name: "AI_MODEL" });
    const labels = within(select).getAllByRole("option").filter((o) => (o as HTMLOptionElement).value !== "")
      .map((o) => o.textContent ?? "");
    const costs = labels.map((l) => l.match(/\$+/)![0].length);
    expect(costs).toEqual([...costs].sort((x, y) => x - y));
    expect(costs[0]).toBe(1);
    expect(costs[costs.length - 1]).toBe(4);
    expect(labels.filter((l) => /normal/i.test(l))).toHaveLength(1);
  });

  it("tags the OpenAI models with the user-supplied tiers", async () => {
    await mockSettings([row("AI_PROVIDER", { value: "openai" }), row("AI_MODEL", { value: "" })]);
    render(<Settings />);

    const select = await aiSettingsPanel().findByRole("combobox", { name: "AI_MODEL" });
    const labels = within(select).getAllByRole("option").map((o) => o.textContent ?? "").slice(1);
    expect(labels).toEqual([
      "gpt-5-2025-08-07 · Cheapest · $",
      "gpt-5.6-terra · Normal · $$",
      "gpt-5.6-sol · Best · $$$",
      "gpt-6-astra · Superb · $$$$",
    ]);
  });

  it("translates the model tier tags in zh-TW", async () => {
    useUi.setState({ language: "zh-TW" });
    try {
      await mockSettings([row("AI_PROVIDER", { value: "openai" }), row("AI_MODEL", { value: "" })]);
      render(<Settings />);

      await waitFor(() => panelByTitle(/AI 設定/));
      const select = await panelByTitle(/AI 設定/).findByRole("combobox", { name: "AI_MODEL" });
      const labels = within(select).getAllByRole("option").map((o) => o.textContent ?? "").slice(1);
      expect(labels.map((l) => l.split(" · ")[1])).toEqual(["最便宜", "標準", "最佳", "頂級"]);
    } finally {
      cleanup(); // unmount first so the language reset doesn't re-render outside act
      useUi.setState({ language: "en" });
    }
  });

  it("enables Generate Now when OpenAI is active and its key is configured, even without an Anthropic key", async () => {
    await mockSettings([
      row("AI_PROVIDER", { value: "openai" }),
      row("OPENAI_API_KEY", { configured: true, masked_value: "••••abcd" }),
      row("ANTHROPIC_API_KEY", { configured: false }),
    ]);
    render(<Settings />);

    const buttons = await aiJobsPanel().findAllByRole("button", { name: /generate now/i });
    for (const button of buttons) expect(button).not.toBeDisabled();
  });

  it("disables Generate Now when OpenAI is active but only the Anthropic key is configured", async () => {
    await mockSettings([
      row("AI_PROVIDER", { value: "openai" }),
      row("OPENAI_API_KEY", { configured: false }),
      row("ANTHROPIC_API_KEY", { configured: true, masked_value: "••••1234" }),
    ]);
    render(<Settings />);

    const buttons = await aiJobsPanel().findAllByRole("button", { name: /generate now/i });
    for (const button of buttons) expect(button).toBeDisabled();
  });

  it("defaults to the Anthropic key when AI_PROVIDER isn't in the response", async () => {
    await mockSettings([
      row("OPENAI_API_KEY", { configured: false }),
      row("ANTHROPIC_API_KEY", { configured: true, masked_value: "••••1234" }),
    ]);
    render(<Settings />);

    const buttons = await aiJobsPanel().findAllByRole("button", { name: /generate now/i });
    for (const button of buttons) expect(button).not.toBeDisabled();
  });
});
