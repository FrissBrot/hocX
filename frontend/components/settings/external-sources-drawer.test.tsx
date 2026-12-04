import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

import { ConnectionDrawer } from "./external-sources-drawer";
import type { ExternalConnection, ExternalProvider } from "./external-sources-shared";

// Seitenleiste einer Mitglieder-Verbindung (1.13): «Jetzt abgleichen» mit Fortschritt/Ergebnis,
// «davon ausgetreten» und «Fehlen im letzten Abruf». Nie «hitobito» in sichtbaren Texten.

const PROVIDER: ExternalProvider = {
  key: "hitobito", enabled: true, host: "db.jubla.ch", stored_available: true,
  default_interval_minutes: 1440, min_interval_minutes: 360, max_interval_minutes: 1440,
};

function connection(people: Partial<NonNullable<ExternalConnection["people"]>> = {}): ExternalConnection {
  return {
    id: "c1", provider: "hitobito", display_name: "Jungwacht Muster", status: "active", auth_mode: "token", instance_host: "db.jubla.ch",
    account_label: null, has_stored_password: true, consent_at: null, sync_interval_minutes: 1440, next_sync_at: "2026-12-05T06:00:00Z",
    last_attempt_at: "2026-12-04T06:00:00Z", last_success_at: "2026-12-04T06:00:00Z", last_error_code: null, paused_at: null,
    created_at: "2026-12-01T10:00:00Z", created_by_name: "Anna", is_own: true, sources: [],
    people: {
      instance: "jubla", layer_group_id: "100", layer_name: "Jungwacht Muster", group_ids: ["100"], role_types: ["Group::Flock::Leader"],
      linked: 22, ignored: 0, pending: 0, conflicts: 0, exited: 1, missing: 2, ...people,
    },
  } as ExternalConnection;
}

const MISSING = {
  total: 2,
  items: [
    {
      id: "l1", state: "linked", external_id: "4", person: { id: "p1", display_name: "Kai Frei", has_login: false }, url: null,
      updated_at: "2026-12-04T06:00:00Z", last_seen_on: "2026-12-03", missing_runs: 1, exit_status: "next_sync", exit_expected_at: "2026-12-05T06:00:00Z",
    },
    {
      id: "l2", state: "linked", external_id: "3", person: { id: "p2", display_name: "Pia Keller", has_login: true }, url: null,
      updated_at: "2026-12-04T06:00:00Z", last_seen_on: "2026-12-02", missing_runs: 2, exit_status: "confirmation", exit_expected_at: null,
    },
  ],
};

function renderDrawer(props: Partial<Parameters<typeof ConnectionDrawer>[0]> = {}) {
  const onSync = vi.fn();
  render(
    <ConnectionDrawer
      connection={connection()} provider={PROVIDER} busy={false} anyBusy={false} togglingId={null}
      onClose={() => undefined} onSync={onSync} onEdit={() => undefined} onDelete={() => undefined} onToggle={() => undefined}
      {...props}
    />,
  );
  return { onSync, drawer: within(screen.getByRole("dialog", { name: "Jungwacht Muster" })) };
}

beforeEach(() => {
  apiFetch.mockReset();
  apiFetch.mockImplementation(async (path: string) => (String(path).includes("state=missing") ? MISSING : []));
});

describe("ConnectionDrawer (Mitglieder)", () => {
  it("zeigt «davon ausgetreten» und die Personen, die im letzten Abruf fehlen", async () => {
    const { drawer } = renderDrawer();
    expect(drawer.getByText("22 Personen, davon 1 ausgetreten")).toBeInTheDocument();
    const section = within(drawer.getByRole("region", { name: "Fehlen im letzten Abruf" }));
    expect(await section.findByText("Kai Frei")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith("/api/integrations/hitobito/connections/c1/people?state=missing&limit=20");
    expect(section.getByText("zuletzt gesehen am 03.12.2026")).toBeInTheDocument();
    expect(section.getByText(/^Abgleich am .*05\.12\.2026/)).toBeInTheDocument();
    expect(section.getByText("wartet auf Bestätigung")).toBeInTheDocument();
    expect(section.getByText(/2 Personen sind in jubla\.db nicht mehr/)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/hitobito/i);
  });

  it("lädt den Abschnitt nicht, wenn niemand fehlt", () => {
    const { drawer } = renderDrawer({ connection: connection({ missing: 0, exited: 0 }) });
    expect(drawer.getByText("22 Personen")).toBeInTheDocument();
    expect(drawer.queryByRole("region", { name: "Fehlen im letzten Abruf" })).not.toBeInTheDocument();
    expect(apiFetch.mock.calls.every(([path]) => !String(path).includes("state=missing"))).toBe(true);
  });

  it("«Jetzt abgleichen» per Tastatur, mit Fortschritt und Ergebnis als Statusmeldung", async () => {
    const { drawer, onSync } = renderDrawer();
    const button = drawer.getByRole("button", { name: "Jetzt abgleichen" });
    button.focus();
    expect(button).toHaveFocus();
    fireEvent.click(button);
    expect(onSync).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(apiFetch).toHaveBeenCalled());
  });

  it("meldet Fortschritt und Ergebnis in einer Live-Region", () => {
    const { drawer } = renderDrawer({ busy: true, anyBusy: true });
    expect(drawer.getAllByRole("status").some((node) => node.textContent === "Abgleich läuft …")).toBe(true);
  });

  it("zeigt das Ergebnis des letzten Abgleichs mit Ausgetretenen", () => {
    const { drawer } = renderDrawer({ lastResult: { created: 0, updated: 2, deleted: 1, kept: 1 } });
    const status = drawer.getAllByRole("status").find((node) => node.textContent?.startsWith("Letzter Abgleich"));
    expect(status?.textContent).toBe("Letzter Abgleich: 0 neu, 2 geändert, 1 ausgetreten, 1 offen.");
  });
});
