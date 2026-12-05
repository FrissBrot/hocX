import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CASH_FEATURE, CLAUDE_FEATURE, WebsiteEveryday } from "./website-everyday";
import { CALM_ITEMS, WebsiteWhy } from "./website-why";

// Landing Page v3: «Im Alltag» und «Warum hocX» - Texte lesbar, Oberflächen nur Illustration,
// Funktionen nur, wenn sie laut Katalog buchbar sind.

describe("Website v3: Im Alltag und Warum hocX", () => {
  it("zeigt Kalender immer, Kasse und Claude mit «enthalten ab» aus dem Katalog", () => {
    render(<WebsiteEveryday cash={{ kind: "plan", plan: "Standard" }} claude={{ kind: "all" }} />);
    expect(screen.getByRole("heading", { name: /direkt im Kalender auf dem Handy/ })).toBeVisible();
    expect(screen.getByText(/iPhone, Android oder in Outlook/)).toBeVisible();
    expect(screen.getByText("Enthalten ab Standard")).toBeVisible();
    expect(screen.getByRole("heading", { name: /Fragen Sie Ihre Protokolle/ })).toBeVisible();
    expect(screen.getByText("Namen sind standardmässig ausgeblendet")).toBeVisible();
    // Kasse als Überblick, nicht als Buchhaltung; Bussen stehen auf «hocX Nonprofit»
    expect(screen.getByText(/Ihre Buchhaltung ersetzt das nicht/)).toBeVisible();
    expect(document.body.textContent).not.toMatch(/Busse/);
    for (const visual of document.querySelectorAll(".ws-spot-visual")) expect(visual).toHaveAttribute("aria-hidden", "true");
  });

  it("lässt nicht buchbare Kasse und Claude weg", () => {
    render(<WebsiteEveryday cash={{ kind: "unavailable" }} claude={{ kind: "unavailable" }} />);
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(1);
    expect(screen.queryByText(/Kasse/)).toBeNull();
  });

  it("Warum hocX: «Heute» als beschriebenes Bild, «Mit hocX» als Liste", () => {
    render(<WebsiteWhy />);
    expect(screen.getByRole("img", { name: /Zahlen in Excel/ })).toBeVisible();
    expect(screen.getAllByRole("listitem")).toHaveLength(CALM_ITEMS.length);
  });

  it("verweist nur auf Features aus dem Katalog", async () => {
    const { FEATURES } = await import("@/lib/features.generated");
    const codes = FEATURES.map((feature) => feature.code as string);
    for (const code of [CASH_FEATURE, CLAUDE_FEATURE]) expect(codes).toContain(code);
  });
});
