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

import type { ExternalConnection } from "../external-sources-shared";
import { HitobitoConflictsDialog, HitobitoEditDialog } from "./hitobito-dialogs";

// Einstellungen einer hitobito-Verbindung: Auswahl ändern lädt Gruppen/Rollen mit dem gespeicherten
// Token (kein Token im Request) und schickt nur eine geänderte Auswahl.

const CONNECTION = {
  id: "c1", provider: "hitobito", display_name: "Jungwacht Muster", status: "active", auth_mode: "token", instance_host: "db.jubla.ch",
  account_label: null, has_stored_password: true, consent_at: null, sync_interval_minutes: 1440, next_sync_at: null, last_attempt_at: null,
  last_success_at: null, last_error_code: null, paused_at: null, created_at: "2026-12-01T10:00:00Z", created_by_name: "Anna", is_own: true,
  sources: [],
  people: { instance: "jubla", layer_group_id: "100", layer_name: "Jungwacht Muster", group_ids: ["100", "101"], role_types: ["Group::Flock::Leader"], linked: 6, ignored: 0, pending: 0, conflicts: 0 },
} as ExternalConnection;
const OPTIONS = {
  instance: "jubla", profile: "jubla", layer_group_id: "100", warnings: [],
  layers: [{ id: "100", name: "Jungwacht Muster", type: "Group::Flock", role_count: 20 }],
  groups: [
    { id: "100", name: "Jungwacht Muster", type: "Group::Flock", parent_id: null, kind: "layer", selectable: true, default_on: true },
    { id: "101", name: "Asterix", type: "Group::ChildGroup", parent_id: "100", kind: "child", selectable: true, default_on: true },
  ],
  role_types: [
    { type: "Group::Flock::Leader", label: "Scharleitung", group_type: "Group::Flock", category: "leaders", selectable: true, default_on: true },
    { type: "Group::ChildGroup::Child", label: "Kind", group_type: "Group::ChildGroup", category: "children", selectable: true, default_on: false },
  ],
};

beforeEach(() => apiFetch.mockReset());

describe("HitobitoEditDialog", () => {
  it("loads the selection with the stored token and sends only a changed selection", async () => {
    apiFetch.mockImplementation(async (path?: string) => (String(path ?? "").endsWith("/options") ? OPTIONS : CONNECTION));
    const onSaved = vi.fn();
    render(<HitobitoEditDialog connection={CONNECTION} onClose={() => undefined} onSaved={onSaved} />);
    fireEvent.click(screen.getByRole("button", { name: "Auswahl ändern" }));
    const children = await screen.findByRole("checkbox", { name: /^Kinder/ });
    expect(apiFetch.mock.calls[0][0]).toBe("/api/integrations/hitobito/connections/c1/options");
    expect(apiFetch.mock.calls[0][1]?.body).toBeUndefined();
    fireEvent.click(children);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const [, init] = apiFetch.mock.calls.find(([path, options]) => path === "/api/integrations/hitobito/connections/c1" && options?.method === "PATCH")!;
    const body = JSON.parse(init.body);
    expect(body.selection).toEqual({ layer_group_id: "100", group_ids: ["100", "101"], role_types: ["Group::Flock::Leader", "Group::ChildGroup::Child"] });
    expect(body.token).toBeNull();
  });

  it("does not send a selection when nothing changed", async () => {
    apiFetch.mockResolvedValue(CONNECTION);
    render(<HitobitoEditDialog connection={CONNECTION} onClose={() => undefined} onSaved={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalled());
    expect(JSON.parse(apiFetch.mock.calls[0][1].body).selection).toBeNull();
  });
});

describe("HitobitoConflictsDialog", () => {
  it("shows an empty state that explains what appears here and fits the dialog to its content", async () => {
    apiFetch.mockResolvedValue({ items: [], total: 0 });
    render(<HitobitoConflictsDialog connection={CONNECTION} onClose={() => undefined} onChanged={() => undefined} />);
    expect(await screen.findByRole("heading", { name: "Keine offenen Entscheidungen" })).toBeInTheDocument();
    expect(screen.getByText(/Hier erscheinen neue Personen ohne eindeutige Zuordnung/)).toBeInTheDocument();
    expect(apiFetch.mock.calls[0][0]).toBe("/api/integrations/hitobito/connections/c1/conflicts?limit=200");
    expect(document.querySelector(".modal-shell.hitobito-conflicts")).toHaveClass("is-settled");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("keeps the full height and hides the empty state while decisions are open", async () => {
    apiFetch.mockResolvedValue({
      items: [{
        id: "k1", kind: "match", field: "", person: null, external_name: "Mia Muster", hocx_value: null, external_value: null,
        shared_email: false, candidate: null, created_at: "2026-12-01T10:00:00Z",
      }],
      total: 1,
    });
    render(<HitobitoConflictsDialog connection={CONNECTION} onClose={() => undefined} onChanged={() => undefined} />);
    expect(await screen.findByText("Mia Muster")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Keine offenen Entscheidungen" })).not.toBeInTheDocument();
    expect(document.querySelector(".modal-shell.hitobito-conflicts")).not.toHaveClass("is-settled");
  });
});
