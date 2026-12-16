import { render, screen } from "@testing-library/react";
import { RiskBadge, ScoreBar } from "../components/risk";
import { Empty, statusTone, Table } from "../components/ui";

describe("UI components", () => {
  it("renders risk badge with score", () => {
    render(<RiskBadge category="critical" score={0.91} />);
    expect(screen.getByText("critical")).toBeInTheDocument();
    expect(screen.getByText("0.91")).toBeInTheDocument();
  });
  it("shows n/a for missing model score", () => {
    render(<ScoreBar label="ML" value={null} />);
    expect(screen.getByText("n/a")).toBeInTheDocument();
  });
  it("maps statuses to tones", () => {
    expect(statusTone("resolved")).toBe("green");
    expect(statusTone("escalated")).toBe("red");
    expect(statusTone("false_positive")).toBe("violet");
  });
  it("renders empty state for empty tables", () => {
    render(<Table rows={[]} columns={[{ key: "a", label: "A" }]} empty="Nothing" />);
    expect(screen.getByText("Nothing")).toBeInTheDocument();
  });
  it("renders empty component hint", () => {
    render(<Empty title="T" hint="H" />);
    expect(screen.getByText("H")).toBeInTheDocument();
  });
});
