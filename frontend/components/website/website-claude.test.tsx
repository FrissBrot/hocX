import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CLAUDE_FEATURE, WebsiteClaude } from "./website-claude";

describe("WebsiteClaude", () => {
  it("zeigt die Zusagen als Liste und «enthalten ab» aus dem Katalog", () => {
    render(<WebsiteClaude availability={{ kind: "plan", plan: "Pro" }} />);
    expect(screen.getByText("Enthalten ab Pro")).toBeVisible();
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    expect(screen.getByText(/Nur lesend: Claude kann in hocX nichts ändern/)).toBeVisible();
    // Das Chat-Mockup ist nur Illustration
    expect(document.querySelector(".ws-tour-visual")).toHaveAttribute("aria-hidden", "true");
  });

  it("verspricht kein Abo, wenn das Feature keinem Abo zugeordnet ist", () => {
    render(<WebsiteClaude availability={{ kind: "unavailable" }} />);
    expect(screen.queryByText(/Enthalten ab/)).toBeNull();
    expect(screen.queryByText("Als Zusatz buchbar")).toBeNull();
  });

  it("verweist auf ein Feature aus dem Katalog", async () => {
    const { FEATURES } = await import("@/lib/features.generated");
    expect(FEATURES.map((feature) => feature.code)).toContain(CLAUDE_FEATURE);
  });
});
