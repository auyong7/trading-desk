import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import Layout from "../components/Layout";
import { useAuth } from "../stores/auth";
import { useUi } from "../stores/ui";

vi.mock("../lib/ticker", () => ({
  isValidTicker: () => true,
  symbolExists: vi.fn().mockResolvedValue(false),
}));
vi.mock("../components/NotificationsBell", () => ({ default: () => null }));
vi.mock("../components/MarketClock", () => ({ default: () => null }));

describe("Layout — language switcher", () => {
  it("renders English nav labels by default", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en" });
    render(<Layout />, { wrapper: MemoryRouter });
    expect(screen.getByRole("link", { name: "Overview" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  });

  it("switches nav labels and <html lang> to Traditional Chinese when toggled", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en" });
    render(<Layout />, { wrapper: MemoryRouter });

    fireEvent.click(screen.getByLabelText("Switch language"));

    expect(screen.getByRole("link", { name: "總覽" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Overview" })).not.toBeInTheDocument();
    expect(document.documentElement.lang).toBe("zh-Hant-TW");
  });

  it("switches the brand wordmark to 美股操盤台 when toggled", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en" });
    render(<Layout />, { wrapper: MemoryRouter });

    expect(screen.getByTestId("brand")).toHaveTextContent("TRADINGDESK");

    fireEvent.click(screen.getByLabelText("Switch language"));

    expect(screen.getByTestId("brand")).toHaveTextContent("美股操盤台");
  });

  it("shows the logo mark next to the wordmark, collapsed or not", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en", sidebarCollapsed: true });
    render(<Layout />, { wrapper: MemoryRouter });

    const logo = screen.getByTestId("brand-icon");
    expect(logo.tagName).toBe("IMG");
    expect(logo).toHaveAttribute("src", "/logo.svg");
  });

  it("shows the account avatar in the top-right header cluster, revealing logout when opened", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en" });
    render(<Layout />, { wrapper: MemoryRouter });

    const avatarButton = screen.getByLabelText("Account menu");
    expect(avatarButton.closest("header")).not.toBeNull();
    expect(screen.queryByRole("button", { name: /log out/i })).not.toBeInTheDocument();

    fireEvent.click(avatarButton);

    expect(screen.getByRole("button", { name: /log out/i })).toBeInTheDocument();
  });

  it("shows a hover title on the language and theme toggles, matching the logout button's pattern", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en", theme: "dark" });
    render(<Layout />, { wrapper: MemoryRouter });

    expect(screen.getByLabelText("Switch language")).toHaveAttribute("title", "Switch language");
    expect(screen.getByLabelText("Switch to light theme")).toHaveAttribute("title", "Switch to light theme");

    fireEvent.click(screen.getByLabelText("Account menu"));
    expect(screen.getByRole("button", { name: /log out/i })).toBeInTheDocument();
  });

  it("closes the mobile drawer from the floating toggle button, not just the backdrop", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en", sidebarCollapsed: false });
    render(<Layout />, { wrapper: MemoryRouter });

    fireEvent.click(screen.getByLabelText("Open navigation menu"));
    expect(screen.getAllByLabelText("Close navigation menu").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByTestId("sidebar-toggle"));
    expect(screen.queryAllByLabelText("Close navigation menu")).toHaveLength(0);
  });

  it("keeps the floating toggle desktop-only until the mobile drawer opens (no stray peek at the screen edge when closed)", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en", sidebarCollapsed: false });
    render(<Layout />, { wrapper: MemoryRouter });

    const toggle = screen.getByTestId("sidebar-toggle");
    expect(toggle.className.split(/\s+/)).toContain("hidden");

    fireEvent.click(screen.getByLabelText("Open navigation menu"));
    expect(toggle.className.split(/\s+/)).not.toContain("hidden");
  });

  it("shows the logo as a plain, non-clickable brand mark, unrelated to the open-menu button", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en" });
    render(<Layout />, { wrapper: MemoryRouter });

    const mobileLogo = screen.getByTestId("mobile-brand-icon");
    expect(mobileLogo.closest("button")).toBeNull();
    expect(mobileLogo).toHaveAttribute("src", "/logo.svg");
    expect(mobileLogo.className.split(/\s+/)).toEqual(expect.arrayContaining(["h-6", "w-6"]));

    // the open-menu button is the same round floating-pill style as the
    // desktop sidebar toggle, positioned independently (fixed to the
    // viewport, not tied to the logo's layout)
    const openButton = screen.getByLabelText("Open navigation menu");
    expect(openButton.querySelector("img")).toBeNull();
    expect(openButton.tagName).toBe("BUTTON");
    expect(openButton.className.split(/\s+/)).toEqual(
      expect.arrayContaining(["fixed", "rounded-full"]),
    );
  });

  it("shows the same open-nav pill button (not the backdrop close button) once the drawer is open", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en" });
    render(<Layout />, { wrapper: MemoryRouter });

    fireEvent.click(screen.getByLabelText("Open navigation menu"));
    expect(screen.queryByLabelText("Open navigation menu")).not.toBeInTheDocument();
    expect(screen.getAllByLabelText("Close navigation menu").length).toBeGreaterThan(0);
  });

  it("shows a hover title on the sidebar expand/collapse toggle, matching its aria-label", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en", sidebarCollapsed: false });
    render(<Layout />, { wrapper: MemoryRouter });

    const toggle = screen.getByTestId("sidebar-toggle");
    expect(toggle).toHaveAttribute("title", "Collapse sidebar");
    expect(toggle).toHaveAttribute("aria-label", "Collapse sidebar");
  });

  it("shows a hover title on the mobile open-nav pill, matching its aria-label", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en" });
    render(<Layout />, { wrapper: MemoryRouter });

    const openButton = screen.getByLabelText("Open navigation menu");
    expect(openButton).toHaveAttribute("title", "Open navigation menu");
  });

  it("hides the back-to-top button until #main is scrolled down, then scrolls it back to 0", () => {
    useAuth.setState({ email: "me@x.com" });
    useUi.setState({ language: "en" });
    render(<Layout />, { wrapper: MemoryRouter });

    expect(screen.queryByLabelText("Back to top")).not.toBeInTheDocument();

    const main = document.getElementById("main") as HTMLElement;
    const scrollTo = vi.fn();
    Object.defineProperty(main, "scrollTop", { value: 500, writable: true });
    main.scrollTo = scrollTo;
    fireEvent.scroll(main);

    const backToTop = screen.getByLabelText("Back to top");
    expect(backToTop).toBeInTheDocument();

    fireEvent.click(backToTop);
    expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: "smooth" });
  });
});
