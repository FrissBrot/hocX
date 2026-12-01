import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AUTOMATION_ITEMS, WebsiteAutomation } from "./website-automation";
import { BEFORE_AFTER_ITEMS, WebsiteBeforeAfter } from "./website-before-after";
import { WebsiteBoard } from "./website-board";
import { SUBMISSIONS_FEATURE, WebsiteSubmissions } from "./website-submissions";
import { VERIFY_DOMAIN_FEATURE, WebsiteVerify } from "./website-verify";
import { WebsiteYear, YEAR_STEPS } from "./website-year";

// Abschnitte der Verkaufsseite (seit 1.9.1): Inhalte aus website.json, «enthalten ab» aus dem
// Katalog, Mockups nur als Illustration (aria-hidden), nur Features aus dem Katalog.

describe("Website-Abschnitte", () => {
  it("Vorher – nachher: je Situation eine Überschrift mit «Bisher» und «Mit hocX»", () => {
    render(<WebsiteBeforeAfter />);
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(BEFORE_AFTER_ITEMS.length);
    expect(screen.getAllByText("Mit hocX")).toHaveLength(BEFORE_AFTER_ITEMS.length);
  });

  it("Board: Text und Checkliste lesbar, das Board selbst ist Illustration", () => {
    render(<WebsiteBoard />);
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    expect(document.querySelector(".ws-tour-visual")).toHaveAttribute("aria-hidden", "true");
  });

  it("Automatisch: nicht buchbare Features fallen weg, sonst «enthalten ab» aus dem Katalog", () => {
    render(<WebsiteAutomation availability={{ packages: { kind: "plan", plan: "Pro" }, todoFines: { kind: "unavailable" }, attendanceFines: { kind: "addon" } }} />);
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(AUTOMATION_ITEMS.length - 1);
    expect(screen.queryByText("Bussen für liegengebliebene Pendenzen")).toBeNull();
    const packages = items.find((item) => within(item).queryByText("Aufgabenpakete")) as HTMLElement;
    expect(within(packages).getByText("Enthalten ab Pro")).toBeVisible();
    expect(screen.getByText("Als Zusatz buchbar")).toBeVisible();
  });

  it("Jahr: alle Schritte als geordnete Liste", () => {
    render(<WebsiteYear />);
    expect(screen.getByRole("list").tagName).toBe("OL");
    expect(screen.getAllByRole("listitem")).toHaveLength(YEAR_STEPS.length);
  });

  it("Abgabebox: Schutzmassnahmen, Ablauf und «enthalten ab»", () => {
    render(<WebsiteSubmissions availability={{ kind: "plan", plan: "Standard" }} />);
    expect(screen.getByText("Enthalten ab Standard")).toBeVisible();
    expect(screen.getByText(/auf Viren geprüft/)).toBeVisible();
    expect(screen.getByRole("heading", { name: "Hochladen ohne Konto" })).toBeVisible();
  });

  it("Echtheitsprüfung: Link nur mit Prüfseite, eigene Prüfadresse nur wenn buchbar", () => {
    const first = render(<WebsiteVerify verifyUrl={null} domainAvailability={{ kind: "unavailable" }} />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.queryByText(/eigene Prüfadresse/)).toBeNull();
    expect(screen.getByText("Nicht gefunden")).toBeVisible();
    expect(screen.queryByText(/signiert/)).toBeNull();
    first.unmount();

    render(<WebsiteVerify verifyUrl="https://pruefen.example.test/verify" domainAvailability={{ kind: "plan", plan: "Pro" }} />);
    expect(screen.getByRole("link", { name: "Prüfseite öffnen →" })).toHaveAttribute("href", "https://pruefen.example.test/verify");
    expect(screen.getByText(/eigene Prüfadresse/)).toBeVisible();
    expect(screen.getByText("Enthalten ab Pro")).toBeVisible();
  });

  it("verweist nur auf Features aus dem Katalog", async () => {
    const { FEATURES } = await import("@/lib/features.generated");
    const codes = FEATURES.map((feature) => feature.code as string);
    for (const item of AUTOMATION_ITEMS) if (item.feature) expect(codes).toContain(item.feature);
    expect(codes).toContain(SUBMISSIONS_FEATURE);
    expect(codes).toContain(VERIFY_DOMAIN_FEATURE);
  });
});
