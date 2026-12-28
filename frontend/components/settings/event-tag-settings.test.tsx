import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { EventTagSettings, buildTagPatch } from "./event-tag-settings";

const config = { "Höck": { color: "#3B82F6", important: true, reminder: { days: [3], audience: "accepted" } }, Lager: { attendance: false } };
const tags = [
  { tag: "Höck", event_count: 4, next_date: "2027-03-19" },
  { tag: "Lager", event_count: 1, next_date: null },
  { tag: "Konzert", event_count: 0, next_date: null },
];

beforeEach(() => {
  vi.clearAllMocks();
  api.mockImplementation((url: string, init?: { method?: string; body?: string }) => {
    if (url === "/api/tag-config/tags") return Promise.resolve(tags);
    if (url === "/api/tag-config" && init?.method === "PATCH") return Promise.resolve({ ...config, Konzert: JSON.parse(init.body ?? "{}").Konzert });
    if (url === "/api/tag-config") return Promise.resolve(config);
    if (url === "/api/event-reminder-settings") return Promise.resolve({ enabled: true, days: [2], audience: "invited" });
    if (url === "/api/attendance/circles") return Promise.resolve([{ id: "c1", name: "Leitungsteam" }]);
    return Promise.reject(new Error(url));
  });
});

describe("Vorgaben je Terminart", () => {
  it("schickt nur geänderte Felder; null setzt die Erinnerung zurück", () => {
    const entry = { color: "#3B82F6", reminder: { days: [3], audience: null } };
    const base = { color: "#3B82F6", important: false, attendance: false, circleId: "", deadline: null, reminder: { days: [3], audience: null } };
    expect(buildTagPatch(entry, base)).toEqual({});
    expect(buildTagPatch(entry, { ...base, reminder: null })).toEqual({ reminder: null });
    expect(buildTagPatch(entry, { ...base, color: "", deadline: 24, circleId: "c1" })).toEqual({ color: "", rsvp_deadline_hours: 24, invitation_circle_id: "c1" });
    expect(buildTagPatch(undefined, { ...base, color: "", reminder: null })).toEqual({});
  });

  it("zeigt Terminarten mit Herkunft und die Reihenfolge der Auflösung", async () => {
    render(<EventTagSettings />);
    expect(await screen.findByText("Höck")).toBeTruthy();
    expect(screen.getByText("Konzert")).toBeTruthy();
    expect(screen.getByText("Die Vorgabe der Organisation")).toBeTruthy();
    expect(screen.getByText("3 Tage vorher")).toBeTruthy();
    expect(screen.getAllByText("Wie die Organisation").length).toBe(2);
  });

  it("speichert eigene Erinnerungszeitpunkte einer Terminart ohne Eintrag", async () => {
    render(<EventTagSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Terminart «Konzert» bearbeiten" }));
    expect(await screen.findByText(/Ohne eigene Zeitpunkte gilt die Vorgabe der Organisation: 2 Tage vorher/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Erinnerungen dieser Terminart"), { target: { value: "own" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(api.mock.calls.some(([, init]) => init?.method === "PATCH")).toBe(true));
    const patch = api.mock.calls.find(([, init]) => init?.method === "PATCH")!;
    expect(JSON.parse(patch[1].body)).toEqual({ Konzert: { reminder: { days: [2], audience: null } } });
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Gespeichert", "success"));
  });
});
