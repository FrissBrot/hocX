import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TOUR_TABS, tourFeatureCodes } from "@/lib/website/tour";

import { WebsiteTour } from "./website-tour";

describe("WebsiteTour", () => {
  it("wechselt die Bereiche per Pfeiltaste (ein Tab-Halt) und zeigt «enthalten ab» aus dem Katalog", () => {
    render(<WebsiteTour availability={{ abgabebox: { kind: "plan", plan: "Standard" }, document_designer: { kind: "plan", plan: "Pro" } }} />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs).toHaveLength(TOUR_TABS.length);
    expect(tabs.filter((tab) => tab.tabIndex === 0)).toHaveLength(1);
    expect(screen.getByRole("heading", { name: /alle gleichzeitig schreiben/ })).toBeVisible();

    tabs[0].focus();
    fireEvent.keyDown(tabs[0], { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Pendenzen" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("heading", { name: /Wer macht was bis wann/ })).toBeVisible();

    fireEvent.click(screen.getByRole("tab", { name: "Abgabebox" }));
    expect(screen.getByText("Enthalten ab Standard")).toBeVisible();

    // Echtheitsprüfung ist Grundfunktion, nur das eigene Erscheinungsbild ist buchbar
    fireEvent.click(screen.getByRole("tab", { name: "Dokumente" }));
    const designPoint = screen.getByText(/Logo, Farben und Schriften/).closest("li") as HTMLElement;
    expect(within(designPoint).getByText("Enthalten ab Pro")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Prüfseite öffnen →" })).toBeNull();
    // Die Oberfläche daneben ist nur Illustration
    expect(document.querySelector(".ws-tour-visual")).toHaveAttribute("aria-hidden", "true");
  });

  it("lässt nicht buchbare Reiter und Punkte weg und verlinkt die Prüfseite, wenn gesetzt", () => {
    render(
      <WebsiteTour
        availability={{ abgabebox: { kind: "unavailable" }, todo_fines: { kind: "unavailable" } }}
        verifyUrl="https://pruefen.example.test/verify"
      />
    );
    expect(screen.queryByRole("tab", { name: "Abgabebox" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Pendenzen" }));
    expect(screen.queryByText(/eine Busse, wenn etwas liegen bleibt/)).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Dokumente" }));
    expect(screen.getByRole("link", { name: "Prüfseite öffnen →" })).toHaveAttribute("href", "https://pruefen.example.test/verify");
  });

  it("verweist nur auf Features aus dem Katalog", async () => {
    const { FEATURES } = await import("@/lib/features.generated");
    for (const code of tourFeatureCodes()) expect(FEATURES.map((feature) => feature.code)).toContain(code);
  });
});
