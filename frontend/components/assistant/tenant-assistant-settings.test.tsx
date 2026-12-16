import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiFetch: vi.fn(),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("next/link", () => ({ default: ({ children, href }: { children: React.ReactNode; href: string }) => <a href={href}>{children}</a> }));

import type { AssistantTenantSettings } from "@/lib/assistant/api";
import { TenantAssistantSettings } from "./tenant-assistant-settings";

function settings(enabled: boolean): AssistantTenantSettings {
  return {
    enabled,
    offer_reason: null,
    paused: false,
    provider: null,
    usage: { month: "2026-12-01", quota: 0, used: 0, reserved: 0, remaining: 0, questions: { help: 0, data: 0, deep: 0, free: 0 }, history: [], limit_reached: false, composition: { plan: 0, packages: [] } },
    tariffs: { S: 1, M: 5, L: 25 },
    help_per_day: 5,
    data: { enabled: false, offer_reason: null, areas: [], all_areas: ["protocols", "todos", "events", "files"], confidential: false, finance: false },
    history: { days: 0, max_days: 30 },
  } as unknown as AssistantTenantSettings;
}

describe("TenantAssistantSettings (Schritte)", () => {
  it("zeigt Schritt 2 ausgegraut mit «Braucht Schritt 1», solange der Assistent aus ist", () => {
    render(<TenantAssistantSettings initialSettings={settings(false)} />);
    expect(screen.getByText("Alles ist ab Werk aus. Jeder Schritt baut auf dem vorigen auf.")).toBeTruthy();
    expect(screen.getByText("Braucht Schritt 1.")).toBeTruthy();
    expect(screen.queryByText("Freigegebene Bereiche")).toBeNull();
  });

  it("verlangt die Bestätigung mit sichtbarem Fehlertext und sperrt Speichern bis dahin", () => {
    render(<TenantAssistantSettings initialSettings={settings(false)} />);
    fireEvent.click(screen.getByRole("switch", { name: /Assistent für die Organisation einschalten/ }));
    expect(screen.getByText(/Bitte bestätige den Hinweis/)).toBeTruthy();
    expect((screen.getAllByRole("button", { name: "Speichern" })[0] as HTMLButtonElement).disabled).toBe(true);
  });

  it("zeigt bei eingeschaltetem Assistenten Schritt 2 mit den Bereichen und Schritt 3 mit Finanzzahlen", () => {
    render(<TenantAssistantSettings initialSettings={settings(true)} />);
    expect(screen.queryByText("Braucht Schritt 1.")).toBeNull();
    // Neues Design: die Bereiche stehen direkt, ohne «Einrichten»-Zwischenschritt
    expect(screen.getByText("Freigegebene Bereiche")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Einrichten" })).toBeNull();
    // Schritt 3: vertraulich + neuer Schalter «Fragen zu Finanzzahlen» + Verlauf
    expect(screen.getByRole("switch", { name: /Fragen zu Finanzzahlen/ })).toBeTruthy();
    expect(screen.getByText("Verlauf")).toBeTruthy();
  });

  it("sperrt «Fragen zu Finanzzahlen», solange vertrauliche Inhalte aus sind", () => {
    render(<TenantAssistantSettings initialSettings={settings(true)} />);
    const finance = screen.getByRole("switch", { name: /Fragen zu Finanzzahlen/ }) as HTMLButtonElement;
    expect(finance.disabled).toBe(true);
  });
});
