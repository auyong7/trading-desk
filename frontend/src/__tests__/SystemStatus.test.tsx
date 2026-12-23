import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SystemStatus from "../pages/SystemStatus";

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return { ...actual, api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn() } };
});

const SNAPSHOT = {
  api: { status: "ok", db: "ok", redis: "ok" },
  celery: { online: 1, workers: [{ name: "celery@w1", queues: ["celery", "bulk"], active_tasks: 2 }] },
  queues: { depth: { celery: 0, bulk: 3, backfill: 0, ondemand: 0, backtest: 0 } },
  tasks: {
    sampled: 40, success: 38, failure: 2, last_finished: "2026-11-06T07:58:00+00:00",
    last_failure: { exc_type: "HTTPError", exc_message: "401 Unauthorized", date_done: "2026-11-06T07:00:00+00:00" },
  },
  host: { mem_total_mb: 961, mem_available_mb: 222, swap_total_mb: 2047, swap_used_mb: 596,
          load_1m: 0.5, load_5m: 0.4, load_15m: 0.3 },
  data: { symbols_latest_bar: 62, last_ingestion: "2026-11-05T21:00:00+00:00", feed_status: "down", missing_candle_alerts: [] },
  alerts: { configured: ["webhook", "email"], verified: ["email"],
            last_test: { at: "2026-11-05T21:30:00+00:00", channels: { webhook: "HTTP 404", email: "ok" } } },
  timestamp: "2026-11-06T08:00:00+00:00",
};

describe("SystemStatus", () => {
  beforeEach(async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockReset();
  });

  it("renders every section from /health/system", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockResolvedValue(SNAPSHOT);
    render(<SystemStatus />);

    expect(await screen.findByText("celery@w1")).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith("/health/system");
    expect(screen.getByText("Queue backlog (waiting tasks)")).toBeInTheDocument();
    expect(screen.getByText(/739 \/ 961 MB/)).toBeInTheDocument();
    expect(screen.getByText("HTTPError")).toBeInTheDocument();
    expect(screen.getByText("62")).toBeInTheDocument();
    // times render in US Eastern (08:00 UTC is 3:00 AM EST), never the viewer's local zone
    expect(screen.getByText(/Updated Nov 6, 3:00 AM ET/)).toBeInTheDocument();
    expect(screen.getByText("Nov 5, 4:00 PM ET")).toBeInTheDocument();
  });

  it("shows an admin-only message on 403", async () => {
    const { api, ApiError } = await import("../api/client");
    vi.mocked(api.get).mockRejectedValue(new ApiError(403, "Admin privileges required"));
    render(<SystemStatus />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/administrators only/i);
  });

  it("shows a section-level error without hiding the other sections", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockResolvedValue({ ...SNAPSHOT, celery: { error: "broker down" } });
    render(<SystemStatus />);
    expect(await screen.findByText("broker down")).toBeInTheDocument();
    expect(screen.getByText(/739 \/ 961 MB/)).toBeInTheDocument();
  });

  it("shows each alert channel's last test and sends a new one", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockResolvedValue(SNAPSHOT);
    vi.mocked(api.post).mockResolvedValue({});
    render(<SystemStatus />);
    expect(await screen.findByText("HTTP 404")).toBeInTheDocument();
    expect(screen.getByText("Nov 5, 4:30 PM ET")).toBeInTheDocument();
    vi.mocked(api.get).mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
    await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith("/health/alerts/test");
  });

  it("warns when no alert channel is set up", async () => {
    const { api } = await import("../api/client");
    vi.mocked(api.get).mockResolvedValue({ ...SNAPSHOT, alerts: { configured: [], verified: [], last_test: null } });
    render(<SystemStatus />);
    expect(await screen.findByText(/No alert channel is set up/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send test alert" })).toBeNull();
  });
});
