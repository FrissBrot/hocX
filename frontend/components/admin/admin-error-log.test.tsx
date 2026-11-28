import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { AdminErrorLog } from "./admin-error-log";

const GROUPS = [{ error_type: "KeyError", count: 7, tenants: 2, first_at: "2026-11-10T10:00:00Z", last_at: "2026-11-20T10:00:00Z" }];

const ROUTE_GROUPS = [{ error_type: "TimeoutError", route: "GET /api/photos/albums/{id}", count: 14, tenants: 2, first_at: "2026-11-19T10:00:00Z", last_at: "2026-11-28T10:00:00Z" }];
const SUMMARY = { last_24h: 6, previous_24h: 10, tenants_24h: 3, top_error_type: "TimeoutError", top_error_count: 4 };

function respond(path: string) {
  if (path.includes("/summary")) return SUMMARY;
  if (path.includes("/groups")) return path.includes("group_by=route") ? ROUTE_GROUPS : GROUPS;
  return { items: [], total: 0 };
}

function renderLog() {
  return render(<AdminErrorLog initialPage={{ items: [], total: 0 }} initialFilterOptions={{ error_types: ["KeyError"], sources: ["backend"] }} />);
}

describe("AdminErrorLog", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockImplementation((path: string) => Promise.resolve(respond(path)));
  });

  it("zeigt die Gruppenansicht und springt per Klick zu den Einträgen des Typs", async () => {
    renderLog();
    fireEvent.click(screen.getByRole("tab", { name: "Gruppiert" }));
    expect((await screen.findAllByText("7")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "KeyError" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenLastCalledWith(expect.stringContaining("error_type=KeyError")));
    expect(screen.getByRole("tab", { name: "Einträge" })).toHaveAttribute("aria-selected", "true");
  });

  it("zeigt die Kennzahlen der letzten 24 Stunden mit Vergleich", async () => {
    renderLog();
    const tiles = await screen.findByRole("region", { name: "Kennzahlen der Fehler" });
    expect(within(tiles).getByText("Fehler (24 h)").parentElement).toHaveTextContent("6");
    // Weniger Fehler als davor: Richtung nach unten, als Text.
    expect(within(tiles).getByText(/40 % zu den 24 h davor/)).toBeInTheDocument();
    expect(within(tiles).getByText("Betroffene Mandanten (24 h)").parentElement).toHaveTextContent("3");
    expect(within(tiles).getByText("Häufigster Fehler").parentElement).toHaveTextContent("TimeoutError");
  });

  it("bleibt ohne Kennzahlen benutzbar, wenn der Abruf scheitert", async () => {
    browserApiFetchMock.mockImplementation((path: string) => (path.includes("/summary") ? Promise.reject(new Error("x")) : Promise.resolve(respond(path))));
    renderLog();
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/admin/error-logs/summary"));
    expect(screen.queryByRole("region", { name: "Kennzahlen der Fehler" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Einträge" })).toBeInTheDocument();
  });

  it("gruppiert auf Wunsch nach Route und zeigt sie als Zweitzeile", async () => {
    renderLog();
    fireEvent.click(screen.getByRole("tab", { name: "Gruppiert" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Nach Route" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(expect.stringContaining("group_by=route")));
    expect(await screen.findByText("GET /api/photos/albums/{id}")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "TimeoutError" })).toHaveClass("table-row-link");
  });

  it("sucht verzögert in Liste und Gruppen und nennt den leeren Zustand der Suche", async () => {
    renderLog();
    fireEvent.change(screen.getByPlaceholderText("Typ, Meldung oder Route"), { target: { value: "  timeout " } });
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(expect.stringMatching(/\/error-logs\?.*q=timeout/)));
    expect(await screen.findByText("Keine Fehler für diese Suche.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Gruppiert" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith(expect.stringMatching(/\/error-logs\/groups\?.*q=timeout/)));
  });
});
