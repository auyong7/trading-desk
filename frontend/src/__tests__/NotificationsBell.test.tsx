import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import NotificationsBell from "../components/NotificationsBell";

vi.mock("../api/client", () => ({
  api: {
    get: vi.fn().mockResolvedValue({ alerts: [] }),
    del: vi.fn().mockResolvedValue(undefined),
  },
}));

describe("NotificationsBell — dropdown placement", () => {
  it("docks the panel to the viewport's right edge, not the bell icon's own narrow wrapper", async () => {
    await act(async () => { render(<NotificationsBell />, { wrapper: MemoryRouter }); });

    fireEvent.click(screen.getByLabelText("Notifications"));

    const panel = screen.getByLabelText("Triggered alerts");
    const classes = panel.className.split(/\s+/);
    expect(classes).toContain("fixed");
    expect(classes).not.toContain("absolute");
  });
});
