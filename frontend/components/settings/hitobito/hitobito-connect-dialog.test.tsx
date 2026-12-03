import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  }
  return { browserApiFetch: apiFetch, ApiError };
});

import { ApiError } from "@/lib/api/client";

import { HitobitoConnectDialog } from "./hitobito-connect-dialog";
import { defaultDecision, groupTree, type HitobitoPreviewPerson } from "./hitobito-shared";

// «Mitglieder aus hitobito verbinden»: Token nur im Body, Zustimmung Pflicht, Voreinstellung
// Leitungsteam (Kinder aus), Ehemaligen-Gruppe gesperrt, Vorschläge nie automatisch verknüpft,
// Fehlertexte übersetzt, Ablauf per Tastatur (Enter schickt den Schritt ab).

const TOKEN = "a".repeat(50);
const INSTANCES = {
  enabled: true, token_storage_available: true, default_interval_minutes: 1440, min_interval_minutes: 360, max_interval_minutes: 1440,
  instances: [
    { host: "db.scout.ch", key: "midata", profile: "pbs", known: true },
    { host: "db.jubla.ch", key: "jubla", profile: "jubla", known: true },
  ],
};
const OPTIONS = {
  instance: "jubla", profile: "jubla", layer_group_id: "100", warnings: [],
  layers: [{ id: "100", name: "Jungwacht Muster", type: "Group::Flock", role_count: 20 }],
  groups: [
    { id: "100", name: "Jungwacht Muster", type: "Group::Flock", parent_id: null, kind: "layer", selectable: true, default_on: true },
    { id: "101", name: "Asterix", type: "Group::ChildGroup", parent_id: "100", kind: "child", selectable: true, default_on: true },
    { id: "104", name: "Ehemalige", type: "Group::FlockAlumnusGroup", parent_id: "100", kind: "alumni", selectable: false, default_on: false },
  ],
  role_types: [
    { type: "Group::Flock::Leader", label: "Scharleitung", group_type: "Group::Flock", category: "leaders", selectable: true, default_on: true },
    { type: "Group::ChildGroup::Child", label: "Kind", group_type: "Group::ChildGroup", category: "children", selectable: true, default_on: false },
    { type: "Group::Flock::Alumnus", label: "Austritt", group_type: "Group::Flock", category: "alumni", selectable: false, default_on: false },
  ],
};
const PREVIEW = {
  layer_name: "Jungwacht Muster", only_in_hocx: 2, warnings: [],
  people: [
    { external_id: "1", first_name: "Lena", last_name: "Sommer", email: "lena@example.org", level: "sure", shared_email: false, candidates: [{ id: "p1", display_name: "Lena Sommer", has_login: true }], roles: ["Scharleitung · Jungwacht Muster"] },
    { external_id: "16", first_name: "Ben", last_name: "Zwilling", email: "familie@example.org", level: "suggestion", shared_email: true, candidates: [{ id: "p2", display_name: "Anna Zwilling", has_login: false }], roles: [] },
    { external_id: "2", first_name: "Tim", last_name: "Berger", email: null, level: "new", shared_email: false, candidates: [], roles: [] },
  ],
};

function route(responses: Record<string, unknown>) {
  apiFetch.mockImplementation(async (path: string) => {
    const key = Object.keys(responses).find((prefix) => path.startsWith(prefix));
    if (!key) throw new Error(`unexpected ${path}`);
    const value = responses[key];
    if (value instanceof Error) throw value;
    return value;
  });
}

beforeEach(() => {
  apiFetch.mockReset();
});

describe("HitobitoConnectDialog", () => {
  it("requires token and consent, sends the token only in the body and preselects the leaders", async () => {
    route({ "/api/integrations/hitobito/instances": INSTANCES, "/api/integrations/hitobito/options": OPTIONS, "/api/integrations/hitobito/preview": PREVIEW });
    render(<HitobitoConnectDialog onClose={() => undefined} />);
    const submit = await screen.findByRole("button", { name: "Gruppen laden" });
    expect(screen.getByRole("radio", { name: /Jubla/ })).toBeChecked();
    expect(submit).toBeDisabled();
    const tokenField = screen.getByLabelText(/^API-Schlüssel/);
    fireEvent.change(tokenField, { target: { value: TOKEN } });
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /berechtigt/ }));
    expect(submit).toBeEnabled();
    // Tastatur: Enter im Feld schickt den Schritt ab
    fireEvent.submit(tokenField.closest("form")!);
    await screen.findByText("Welche Gruppen und Rollen zählen?");
    const [optionsPath, optionsInit] = apiFetch.mock.calls.find(([path]) => path === "/api/integrations/hitobito/options")!;
    expect(optionsPath).not.toContain(TOKEN);
    expect(JSON.parse(optionsInit.body)).toMatchObject({ host: "db.jubla.ch", token: TOKEN });
    expect(screen.getByRole("checkbox", { name: /Ehemalige – nicht wählbar/ })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: /Leitungsteam/ })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Kinder/ })).not.toBeChecked();
    expect(screen.queryByText("Austritt")).toBeNull();
  });

  it("never links suggestions automatically and sends the decisions on connect", async () => {
    route({
      "/api/integrations/hitobito/instances": INSTANCES, "/api/integrations/hitobito/options": OPTIONS, "/api/integrations/hitobito/preview": PREVIEW,
      "/api/integrations/hitobito/connections": { connection: { id: "c1" }, created: 1, updated: 0, deleted: 0, unchanged: 0, kept: 1, linked: 1, exited: 0, pending: 1, conflicts: 0, errors: 0 },
    });
    const onConnected = vi.fn();
    render(<HitobitoConnectDialog onClose={() => undefined} onConnected={onConnected} />);
    fireEvent.change(await screen.findByLabelText(/^API-Schlüssel/), { target: { value: TOKEN } });
    fireEvent.click(screen.getByRole("checkbox", { name: /berechtigt/ }));
    fireEvent.click(screen.getByRole("button", { name: "Gruppen laden" }));
    fireEvent.click(await screen.findByRole("button", { name: "Zur Vorschau" }));
    await screen.findByText("Ben Zwilling");
    expect(screen.getByText("gemeinsame E-Mail (Familie?)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    fireEvent.click(await screen.findByRole("button", { name: "Verbinden und übernehmen" }));
    await waitFor(() => expect(onConnected).toHaveBeenCalled());
    const [, init] = apiFetch.mock.calls.find(([path]) => path === "/api/integrations/hitobito/connections")!;
    const body = JSON.parse(init.body);
    expect(body.consent).toBe(true);
    expect([...body.decisions].sort((a: { external_id: string }, b: { external_id: string }) => a.external_id.localeCompare(b.external_id))).toEqual([
      { external_id: "1", action: "link", participant_id: "p1" },
      { external_id: "16", action: "later", participant_id: null },
      { external_id: "2", action: "create", participant_id: null },
    ]);
  });

  it("shows a translated error when hitobito rejects the token", async () => {
    route({
      "/api/integrations/hitobito/instances": INSTANCES,
      "/api/integrations/hitobito/options": new ApiError("x", "validation", 400, { code: "token_rejected" }),
    });
    render(<HitobitoConnectDialog onClose={() => undefined} />);
    fireEvent.change(await screen.findByLabelText(/^API-Schlüssel/), { target: { value: TOKEN } });
    fireEvent.click(screen.getByRole("checkbox", { name: /berechtigt/ }));
    fireEvent.click(screen.getByRole("button", { name: "Gruppen laden" }));
    expect(await screen.findByText(/hitobito kennt diesen API-Schlüssel nicht/)).toBeInTheDocument();
  });

  // 1.12.0: jede bekannte Ursache beim «Gruppen laden» bekommt eine eigene Meldung statt «Das hat nicht geklappt»
  it.each([
    [new ApiError("x", "validation", 400, { code: "scope_missing" }), /fehlt ein Zugriffsbereich.*«Personen» und «Gruppen»/],
    [new ApiError("x", "validation", 400, { code: "scope_missing_groups" }), /fehlt der Zugriffsbereich «Gruppen»/],
    [new ApiError("x", "validation", 400, { code: "no_layers" }), /sieht keine Rollen/],
    [new ApiError("x", "validation", 400, { code: "instance_outdated" }), /noch nicht an/],
    [new ApiError("x", "validation", 424, { code: "network" }), /gerade nicht erreichbar/],
    [new ApiError("x", "validation", 424, { code: "bad_response" }), /unerwartet geantwortet/],
    [new ApiError("x", "validation", 424, { code: "host_not_allowed" }), /anderen Server verwiesen/],
    [new ApiError("x", "timeout"), /zu lange nicht geantwortet/],
    [new ApiError("x", "backend", 503, "hocX wird gerade aktualisiert"), /hocX ist gerade kurz nicht erreichbar/],
  ])("explains the cause when loading groups fails (%#)", async (failure, text) => {
    route({ "/api/integrations/hitobito/instances": INSTANCES, "/api/integrations/hitobito/options": failure });
    render(<HitobitoConnectDialog onClose={() => undefined} />);
    fireEvent.change(await screen.findByLabelText(/^API-Schlüssel/), { target: { value: TOKEN } });
    fireEvent.click(screen.getByRole("checkbox", { name: /berechtigt/ }));
    fireEvent.click(screen.getByRole("button", { name: "Gruppen laden" }));
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByText(/Das hat nicht geklappt/)).not.toBeInTheDocument();
  });

  it("keeps the generic text only for unknown failures", async () => {
    route({ "/api/integrations/hitobito/instances": INSTANCES, "/api/integrations/hitobito/options": new ApiError("x", "backend", 500, "boom") });
    render(<HitobitoConnectDialog onClose={() => undefined} />);
    fireEvent.change(await screen.findByLabelText(/^API-Schlüssel/), { target: { value: TOKEN } });
    fireEvent.click(screen.getByRole("checkbox", { name: /berechtigt/ }));
    fireEvent.click(screen.getByRole("button", { name: "Gruppen laden" }));
    expect(await screen.findByText(/Das hat nicht geklappt/)).toBeInTheDocument();
  });
});

describe("hitobito helpers", () => {
  it("orders groups as a tree and defaults decisions safely", () => {
    expect(groupTree(OPTIONS.groups as never).map((group) => group.id)).toEqual(["100", "101", "104"]);
    const [sure, suggestion, created] = PREVIEW.people as HitobitoPreviewPerson[];
    expect(defaultDecision(sure)).toEqual({ action: "link", participant_id: "p1" });
    expect(defaultDecision(suggestion).action).toBe("later");
    expect(defaultDecision(created).action).toBe("create");
  });
});
