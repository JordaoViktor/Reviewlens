import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { GateBadge, ReviewStatusBadge, SeverityBadge, StatusBadge } from "@/components/Badges";
import { ErrorBanner } from "@/components/ui";

describe("accessible badges and safe text rendering", () => {
  it("renders severity labels with accessible names", () => {
    render(<SeverityBadge severity="high" />);
    expect(screen.getByLabelText("Severity: High")).toHaveTextContent("High");
  });

  it("renders gate, status and review status labels", () => {
    render(
      <div>
        <GateBadge state="fail" />
        <StatusBadge status="false_positive" />
        <ReviewStatusBadge status="completed" />
      </div>,
    );
    expect(screen.getByLabelText("Quality gate: Fail")).toBeInTheDocument();
    expect(screen.getByLabelText("Status: False Positive")).toBeInTheDocument();
    expect(screen.getByLabelText("Review status: Completed")).toBeInTheDocument();
  });

  it("renders untrusted HTML as plain text", () => {
    const hostile = "<script>alert('xss')</script><img src=x onerror=alert(1)>";
    const { container } = render(<ErrorBanner error={new Error(hostile)} />);
    expect(screen.getByText(hostile)).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
  });
});
