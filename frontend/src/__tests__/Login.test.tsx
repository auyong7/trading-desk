import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import Login from "../pages/Login";
import { useAuth } from "../stores/auth";
import * as client from "../api/client";

describe("Login — branding", () => {
  it("shows the logo mark next to the wordmark", () => {
    useAuth.setState({ token: null });
    render(<Login />, { wrapper: MemoryRouter });

    const logo = screen.getByTestId("brand-icon");
    expect(logo.tagName).toBe("IMG");
    expect(logo).toHaveAttribute("src", "/logo.svg");
  });
});

describe("Login — two-factor step", () => {
  it("shows a code-entry step when the account requires 2FA", async () => {
    useAuth.setState({ token: null });
    vi.spyOn(client, "loginRequest").mockResolvedValue({
      mfa_required: true,
      mfa_token: "fake-mfa-token",
    });
    render(<Login />, { wrapper: MemoryRouter });

    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText(/password/i), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));

    await waitFor(() => expect(screen.getByLabelText(/two-factor code/i)).toBeInTheDocument());
  });

  it("completes login once a valid code is submitted", async () => {
    useAuth.setState({ token: null });
    vi.spyOn(client, "loginRequest").mockResolvedValue({
      mfa_required: true,
      mfa_token: "fake-mfa-token",
    });
    vi.spyOn(client, "verify2FARequest").mockResolvedValue({
      access_token: "access-abc",
    });
    render(<Login />, { wrapper: MemoryRouter });

    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText(/password/i), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    await waitFor(() => expect(screen.getByLabelText(/two-factor code/i)).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText(/two-factor code/i), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: /verify/i }));

    await waitFor(() => expect(useAuth.getState().token).toBe("access-abc"));
  });
});
