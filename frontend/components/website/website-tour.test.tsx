import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TOUR_FEATURES, TOUR_TABS } from "@/lib/website/tour";

import { WebsiteTour } from "./website-tour";

describe("WebsiteTour", () => {
  it("wechselt die Bereiche per Pfeiltaste (ein Tab-Halt) und zeigt «enthalten ab» aus dem Katalog", () => {
    render(<WebsiteTour availability={{ submissions: { kind: "plan", plan: "Standard" } }} />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs).toHaveLength(TOUR_TABS.length);
    expect(tabs.filter((tab) => tab.tabIndex === 0)).toHaveLength(1);
    expect(screen.getByRole("heading", { name: /alle gleichzeitig schreiben/ })).toBeVisible();

    tabs[0].focus();
    fireEvent.keyDown(tabs[0], { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Pendenzen" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("heading", { name: /woher sie kommen/ })).toBeVisible();

    fireEvent.click(screen.getByRole("tab", { name: "Abgabebox" }));
    expect(screen.getByText("Enthalten ab Standard")).toBeVisible();
    // Die Oberfläche daneben ist nur Illustration
    expect(document.querySelector(".ws-tour-visual")).toHaveAttribute("aria-hidden", "true");
  });

  it("verweist nur auf Features aus dem Katalog", async () => {
    const { FEATURES } = await import("@/lib/features.generated");
    for (const code of Object.values(TOUR_FEATURES)) expect(FEATURES.map((feature) => feature.code)).toContain(code);
  });
});
