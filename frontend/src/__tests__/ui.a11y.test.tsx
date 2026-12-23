import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ErrorNote, Section, StatCard } from "../components/ui";
import { AllocationDonut, EquityChart } from "../components/charts";

describe("shared UI semantics", () => {
  it("Section exposes its title as a heading labelling a region", () => {
    render(<Section title="Positions"><p>body</p></Section>);
    expect(screen.getByRole("heading", { level: 2, name: "Positions" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Positions" })).toBeInTheDocument();
  });

  it("clickable StatCard is a native button; plain StatCard is not", () => {
    const onClick = vi.fn();
    const { rerender } = render(<StatCard label="Widgets" value="1" onClick={onClick} />);
    fireEvent.click(screen.getByRole("button", { name: /Widgets/ }));
    expect(onClick).toHaveBeenCalledTimes(1);
    rerender(<StatCard label="Widgets" value="1" />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("ErrorNote is announced as an alert", () => {
    render(<ErrorNote text="Boom" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Boom");
  });
});

describe("chart text alternatives", () => {
  it("EquityChart exposes a summary and a data table", () => {
    render(<EquityChart points={[{ date: "2024-01-01", value: 100 }, { date: "2024-06-01", value: 120 }]} />);
    expect(screen.getByRole("group", { name: /100.*120.*\+20\.00%/ })).toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveTextContent("2024-06-01");
  });

  it("AllocationDonut lists every slice in its table", () => {
    render(<AllocationDonut slices={[{ name: "AAPL", value: 10 }, { name: "MSFT", value: 5 }]} />);
    expect(screen.getByRole("table")).toHaveTextContent("MSFT");
  });

  // #15: sr-only on the <table> itself is ignored (a table sizes to its content),
  // which widened the page and made iOS Safari zoom out. It must sit on a wrapper div.
  it("hides the data table via an sr-only wrapper div, not on the table", () => {
    render(<EquityChart points={[{ date: "2024-01-01", value: 100 }, { date: "2024-06-01", value: 120 }]} />);
    const table = screen.getByRole("table");
    expect(table).not.toHaveClass("sr-only");
    expect(table.parentElement?.tagName).toBe("DIV");
    expect(table.parentElement).toHaveClass("sr-only");
  });
});
