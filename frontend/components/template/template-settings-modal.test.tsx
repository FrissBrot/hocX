import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TemplateSummary } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
const confirmMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: api, ApiError: class ApiError extends Error {} }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { TemplateSettingsModal, type TemplatePatternPreview } from "./template-settings-modal";

const template: TemplateSummary = {
  id: "tpl-1",
  name: "Vorstandssitzung",
  description: null,
  protocol_number_pattern: null,
  title_pattern: null,
  classification: 1,
  sensitive_content_internal: false,
  version: 1,
  status: "active",
};

function previewFor(url: string, allowed = false): TemplatePatternPreview {
  const params = new URL(url, "http://x").searchParams;
  const number = params.get("protocol_number_pattern");
  return {
    protocol_date: "2026-12-12",
    protocol_number: number ? `ergebnis:${number}` : null,
    title: null,
    suggested_protocol_number_pattern: "[cycle_yyyy_start]/[n_cycle]",
    suggested_title_pattern: "{vorlage} {n_cycle} – {date:DD.MM.YYYY}",
    suggested_protocol_number: "2026/3",
    suggested_title: `${params.get("name")} 3 – 12.12.2026`,
    sensitive_internal_allowed: allowed,
    placeholders: { n: "3", n_cycle: "3", vorlage: params.get("name") ?? "" },
    unknown_protocol_number_placeholders: [],
    unknown_title_placeholders: (params.get("title_pattern") ?? "").includes("{date:dd-mm}")
      ? [{ token: "{date:dd-mm}", suggestion: "{date:DD.MM}" }]
      : [],
  };
}

function mockApi({ allowed = false } = {}) {
  api.mockImplementation((url: string, init?: RequestInit) => {
    if (url.startsWith("/api/templates/pattern-preview")) return Promise.resolve(previewFor(url, allowed));
    if (url.endsWith("/attendance-defaults")) return Promise.reject(new Error("off"));
    if (url.startsWith("/api/attendance/circles")) return Promise.resolve([]);
    if (url.startsWith("/api/reading-circles")) return Promise.resolve([]);
    if (init?.method === "PATCH") return Promise.resolve({ ...template, ...JSON.parse(String(init.body)) });
    return Promise.resolve(null);
  });
}

function renderModal(overrides: Partial<Parameters<typeof TemplateSettingsModal>[0]> = {}) {
  const onClose = vi.fn();
  const onSaved = vi.fn();
  render(
    <TemplateSettingsModal
      template={template}
      availableCycleConfigs={[]}
      eventTags={[]}
      onClose={onClose}
      onSaved={onSaved}
      {...overrides}
    />
  );
  return { onClose, onSaved };
}

function previewCalls() {
  return api.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/templates/pattern-preview"));
}

describe("TemplateSettingsModal", () => {
  beforeEach(() => {
    api.mockReset();
    confirmMock.mockReset();
    mockApi();
  });

  it("zeigt Bereiche als Reiter und wechselt per Pfeiltaste", async () => {
    renderModal();
    const tablist = screen.getByRole("tablist", { name: "Bereiche" });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual(expect.arrayContaining([expect.stringContaining("Allgemein")]));
    expect(tabs[0].getAttribute("aria-selected")).toBe("true");
    tabs[0].focus();
    fireEvent.keyDown(tablist, { key: "ArrowDown" });
    expect(tabs[1].getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("heading", { name: "Nummer & Titel" })).toBeTruthy();
  });

  it("schlägt bei leerem Muster den Standard vor (Vorschau aus dem Backend) und übernimmt ihn", async () => {
    renderModal();
    fireEvent.click(screen.getByRole("tab", { name: /Nummer & Titel/ }));
    await waitFor(() => expect(screen.getByText("2026/3")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "Vorschlag für die Protokollnummer übernehmen" }));
    expect(screen.getByLabelText(/^Protokollnummer/)).toHaveProperty("value", "[cycle_yyyy_start]/[n_cycle]");
    // Live-Vorschau rechnet das Backend mit dem neuen Muster
    await waitFor(() => expect(previewCalls().some((url) => url.includes("protocol_number_pattern=%5Bcycle_yyyy_start%5D"))).toBe(true));
    expect(await screen.findAllByText("ergebnis:[cycle_yyyy_start]/[n_cycle]")).not.toHaveLength(0);
    // Geändert-Punkt am Bereich und Zähler im Fuss
    expect(screen.getByText("1 Bereich geändert")).toBeTruthy();
    expect(within(screen.getByRole("tab", { name: /Nummer & Titel/ })).getByText("Geändert")).toBeTruthy();
  });

  it("fügt einen Platzhalter-Chip an der Cursorposition ein", () => {
    renderModal();
    fireEvent.click(screen.getByRole("tab", { name: /Nummer & Titel/ }));
    const input = screen.getByLabelText(/^Protokollnummer/) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "P-" } });
    input.setSelectionRange(2, 2);
    const chip = screen.getByRole("button", { name: "Platzhalter [n] einfügen: Alle Protokolle dieser Vorlage" });
    expect(chip.getAttribute("title")).toBe("Alle Protokolle dieser Vorlage");
    fireEvent.click(chip);
    expect(input.value).toBe("P-[n]");
  });

  it("zeigt ohne Änderungen «Alles gespeichert» und schliesst ohne Rückfrage", () => {
    const { onClose } = renderModal();
    expect(screen.getByText("Alles gespeichert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(confirmMock).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it("fragt beim Schliessen mit Änderungen nach und nennt die Bereiche", async () => {
    confirmMock.mockResolvedValue(false);
    const { onClose } = renderModal();
    fireEvent.change(screen.getByLabelText(/^Beschreibung/), { target: { value: "Neu" } });
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(confirmMock).toHaveBeenCalled());
    expect(confirmMock.mock.calls[0][0]).toMatchObject({
      title: "Änderungen verwerfen?",
      confirmLabel: "Verwerfen",
      cancelLabel: "Weiter bearbeiten",
      tone: "danger",
    });
    expect(confirmMock.mock.calls[0][0].message).toContain("«Allgemein»");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("zeigt einen leeren Namen als Fehler und speichert nicht", async () => {
    const { onSaved } = renderModal();
    const name = screen.getByLabelText("Name der Vorlage");
    fireEvent.change(name, { target: { value: " " } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    });
    expect(name.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByText("Gib der Vorlage einen Namen.")).toBeTruthy();
    expect(api.mock.calls.some(([, init]) => (init as RequestInit | undefined)?.method === "PATCH")).toBe(false);
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("speichert die Klassifizierung zuerst (Bestätigung) und meldet einen Teilerfolg", async () => {
    api.mockImplementation((url: string, init?: RequestInit) => {
      if (url.startsWith("/api/templates/pattern-preview")) return Promise.resolve(previewFor(url));
      if (init?.method === "PATCH") {
        const body = JSON.parse(String(init.body));
        if ("classification" in body) return Promise.resolve({ ...template, classification: 2 });
        return Promise.reject(new Error("Name bereits vergeben"));
      }
      if (url.endsWith("/attendance-defaults")) return Promise.reject(new Error("off"));
      return Promise.resolve([]);
    });
    const { onSaved } = renderModal();
    fireEvent.change(screen.getByLabelText(/^Beschreibung/), { target: { value: "Neu" } });
    fireEvent.click(screen.getByRole("tab", { name: /Zugriff/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Vertraulich/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    });
    const patches = api.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === "PATCH");
    expect(JSON.parse(String(patches[0][1].body))).toEqual({ classification: 2 });
    expect(patches[0][1].stepUpDescription).toBeTruthy();
    expect(await screen.findByText(/Die Klassifizierung ist gespeichert, der Rest nicht: Name bereits vergeben/)).toBeTruthy();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("sperrt die Ausnahme, wenn die Organisation sie nicht erlaubt", async () => {
    renderModal();
    fireEvent.click(screen.getByRole("tab", { name: /Zugriff/ }));
    const exception = screen.getByRole("switch", { name: "Trotzdem «Intern» lassen" });
    await waitFor(() => expect(screen.getByText("Deine Organisation erlaubt das nicht.")).toBeTruthy());
    expect((exception as HTMLInputElement).disabled).toBe(true);
  });

  it("gibt die Ausnahme frei, wenn die Organisation sie erlaubt", async () => {
    mockApi({ allowed: true });
    renderModal();
    fireEvent.click(screen.getByRole("tab", { name: /Zugriff/ }));
    await waitFor(() => expect(previewCalls().length).toBeGreaterThan(0));
    await waitFor(() => expect((screen.getByRole("switch", { name: "Trotzdem «Intern» lassen" }) as HTMLInputElement).disabled).toBe(false));
    expect(screen.queryByText("Deine Organisation erlaubt das nicht.")).toBeNull();
  });

  it("markiert einen unbekannten Platzhalter sofort, schlägt den passenden vor und speichert nicht", async () => {
    const { onSaved } = renderModal();
    fireEvent.click(screen.getByRole("tab", { name: /Nummer & Titel/ }));
    const title = screen.getByLabelText(/^Titel/);
    fireEvent.change(title, { target: { value: "Sitzung {date:dd-mm}" } });
    expect(await screen.findByText("Unbekannter Platzhalter {date:dd-mm}. Meinst du {date:DD.MM}?")).toBeTruthy();
    expect(title.getAttribute("aria-invalid")).toBe("true");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    });
    expect(api.mock.calls.some(([, init]) => (init as RequestInit | undefined)?.method === "PATCH")).toBe(false);
    expect(onSaved).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "{date:dd-mm} durch {date:DD.MM} ersetzen" }));
    expect(title).toHaveProperty("value", "Sitzung {date:DD.MM}");
  });
});
