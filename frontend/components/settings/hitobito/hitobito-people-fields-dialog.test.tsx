// P6 (1.18): Dialog «Übernahme» - Kontaktfelder speichern und Rollen → Funktion mit Kreis-Bestätigung.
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
import { HitobitoPeopleFieldsDialog } from "./hitobito-people-fields-dialog";

function connection(overrides: Record<string, unknown> = {}): ExternalConnection {
  return {
    id: "c1", provider: "hitobito", display_name: "Jungwacht Muster", status: "active", auth_mode: "token", instance_host: "db.jubla.ch",
    sources: [],
    people: {
      instance: "jubla", linked: 2, ignored: 0, pending: 0, conflicts: 0, role_types: ["Group::Flock::Leader"],
      person_fields: { nickname: false, address: false, phone: false, birthdate: false },
      roles_to_function: { enabled: false, include: [], merge: {} },
      function_circle_bound: false,
      ...overrides,
    },
  } as unknown as ExternalConnection;
}

const OPTIONS = { layers: [], groups: [], role_types: [{ type: "Group::Flock::Leader", label: "Scharleitung", group_type: "", category: "leaders", selectable: true, default_on: true }], warnings: [] };

beforeEach(() => {
  apiFetch.mockReset();
  apiFetch.mockImplementation(async (path: string) => {
    if (path.endsWith("/options")) return OPTIONS;
    return connection();
  });
});

describe("HitobitoPeopleFieldsDialog", () => {
  it("speichert die eingeschalteten Kontaktfelder", async () => {
    render(<HitobitoPeopleFieldsDialog connection={connection()} onClose={() => undefined} onChanged={() => undefined} />);
    fireEvent.click(await screen.findByRole("switch", { name: "Übername" }));
    fireEvent.click(screen.getByRole("button", { name: "Personenangaben speichern" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith(
      "/api/integrations/hitobito/connections/c1/person-fields",
      expect.objectContaining({ method: "PUT", body: JSON.stringify({ nickname: true, address: false, phone: false, birthdate: false }) }),
    ));
  });

  it("verlangt bei kreisgebundener Funktions-Liste die Bestätigung, bevor gespeichert wird", async () => {
    render(<HitobitoPeopleFieldsDialog connection={connection({ function_circle_bound: true })} onClose={() => undefined} onChanged={() => undefined} />);
    fireEvent.click(await screen.findByRole("switch", { name: "Rollen als Funktion übernehmen" }));
    const save = screen.getByRole("button", { name: "Rollen speichern" });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByRole("switch", { name: "Leserechte folgen dann jubla.db" }));
    await waitFor(() => expect(save).toBeEnabled());
    fireEvent.click(save);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith(
      "/api/integrations/hitobito/connections/c1/roles-to-function",
      expect.objectContaining({ method: "PUT", body: expect.stringContaining("\"confirm_circle\":true") }),
    ));
  });
});
