import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import AccountMenu from "../components/AccountMenu";
import { useAuth } from "../stores/auth";

describe("AccountMenu", () => {
  beforeEach(() => {
    useAuth.setState({ email: "me@x.com", token: "tok", profile: null });
  });

  it("shows just the avatar until opened, then reveals only Log out", () => {
    render(<AccountMenu />, { wrapper: MemoryRouter });

    expect(screen.queryByRole("button", { name: /log out/i })).not.toBeInTheDocument();
    expect(screen.queryByText("me@x.com")).not.toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Account menu"));

    expect(screen.getByRole("button", { name: /log out/i })).toBeInTheDocument();
    expect(screen.queryByText("me@x.com")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /settings/i })).not.toBeInTheDocument();
  });

  it("closes the menu after clicking Log out, and clears the auth token", () => {
    render(<AccountMenu />, { wrapper: MemoryRouter });

    fireEvent.click(screen.getByLabelText("Account menu"));
    fireEvent.click(screen.getByRole("button", { name: /log out/i }));

    expect(screen.queryByRole("button", { name: /log out/i })).not.toBeInTheDocument();
    expect(useAuth.getState().token).toBeNull();
  });

  it("closes the menu when clicking outside", () => {
    render(<div><AccountMenu /><div data-testid="outside" /></div>, { wrapper: MemoryRouter });

    fireEvent.click(screen.getByLabelText("Account menu"));
    expect(screen.getByRole("button", { name: /log out/i })).toBeInTheDocument();

    fireEvent.mouseDown(screen.getByTestId("outside"));
    expect(screen.queryByRole("button", { name: /log out/i })).not.toBeInTheDocument();
  });

  it("renders the avatar image when profile.avatar_url is set", () => {
    useAuth.setState({ profile: { id: 1, email: "me@x.com", avatar_url: "/uploads/avatars/1.png", is_admin: false } });
    const { container } = render(<AccountMenu />, { wrapper: MemoryRouter });
    const img = container.querySelector("img");
    expect(img).toHaveAttribute("src", "/uploads/avatars/1.png");
  });

  it("falls back to the letter avatar when no profile avatar is set", () => {
    render(<AccountMenu />, { wrapper: MemoryRouter });
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Account menu")).toHaveTextContent("M");
  });
});
