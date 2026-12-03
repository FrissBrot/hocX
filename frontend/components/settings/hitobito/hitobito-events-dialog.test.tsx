import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, showToast } = vi.hoisted(() => ({ apiFetch: vi.fn(), showToast: vi.fn() }));
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  }
  return { browserApiFetch: apiFetch, ApiError };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import type { ExternalConnection } from "../external-sources-shared";
import { HitobitoEventsDialog } from "./hitobito-events-dialog";
import { roleRows, summaryCounts, type EventLink } from "./hitobito-events-shared";

// Anlässe aus hitobito: Liste mit Zahlen je Rolle, Entscheid «neu erstellen» mit Zuordnung
// (Rollengruppe → Personenfeld/Anzahl), Bedienung mit der Tastatur über echte Knöpfe und Felder.

const CONNECTION = {
  id: "c1", provider: "hitobito", display_name: "Jungwacht Muster", status: "active", auth_mode: "token", instance_host: "db.jubla.ch",
  account_label: null, has_stored_password: true, consent_at: null, sync_interval_minutes: 1440, next_sync_at: null, last_attempt_at: null,
  last_success_at: null, last_error_code: null, paused_at: null, created_at: "2026-12-01T10:00:00Z", created_by_name: "Anna", is_own: true,
  sources: [], people: { instance: "jubla" },
} as unknown as ExternalConnection;

const CAMP: EventLink = {
  id: "l1", external_id: "500", state: "pending", remote_state: "active", title: "Sommerlager 2027", type: "Event::Camp",
  starts_on: "2027-07-12", ends_on: "2027-07-20", start_time: "14:00", end_time: "11:00", location: "Waldegg", has_description: true,
  motto: "Ritter", cost: null,
  stats: {
    roles: {
      "Event::Role::Leader": { total: 1, linked: 1, kind: "leader", key: "leader" },
      "Event::Role::AssistantLeader": { total: 2, linked: 2, kind: "leader", key: "assistant_leader" },
      "Event::Role::Participant": { total: 10, linked: 0, kind: "participant", key: "participant" },
    },
    participations: 13, guests: 0,
  },
  field_map: { title: true, dates: true, location: true, description: true, cancelled: true, texts: {}, times: {}, category_id: 1, tag: null },
  role_map: { "kind:leader": { people: "leadership_ids", count: null }, "kind:participant": { people: "participant_ids", count: "participant_count" } },
  from_rule: false, auto_apply: false, event: null, unlinked_people: 10, suggestions: [],
};
const PAGE = {
  status: { enabled: true, last_success_at: "2026-12-03T08:00:00Z", last_attempt_at: null, next_sync_at: null, last_error_code: null,
    counts: { pending: 1, linked: 0, ignored: 0, unlinked: 0, deleted: 0 } },
  items: [CAMP],
};

beforeEach(() => {
  apiFetch.mockReset();
  showToast.mockReset();
  apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.startsWith("/api/event-field-config")) return {};
    if (init?.method === "POST") return { result: "created", link: { ...CAMP, state: "linked" } };
    return PAGE;
  });
});

describe("hitobito-events-shared", () => {
  it("groups roles by kind and counts all participants", () => {
    const rows = roleRows(CAMP, CAMP.role_map);
    expect(rows.map((row) => row.key)).toEqual([
      "kind:leader", "Event::Role::AssistantLeader", "Event::Role::Leader", "kind:participant", "Event::Role::Participant",
    ]);
    expect(rows[0]).toMatchObject({ group: true, total: 3, linked: 3 });
    expect(summaryCounts(CAMP)).toEqual({ participants: 10, leaders: 3, unlinked: 10 });
  });
});

describe("HitobitoEventsDialog", () => {
  it("lists new events with numbers and creates an event with a count mapping", async () => {
    render(<HitobitoEventsDialog connection={CONNECTION} onClose={() => undefined} />);
    const row = (await screen.findByText("Sommerlager 2027")).closest("tr")!;
    expect(within(row).getByText("10 Teilnehmende")).toBeTruthy();
    expect(within(row).getByText("Lager")).toBeTruthy();
    // Tastatur: «Entscheiden» ist ein echter Knopf (Fokus + Enter/Klick)
    const decide = within(row).getByRole("button", { name: "Entscheiden" });
    decide.focus();
    expect(document.activeElement).toBe(decide);
    fireEvent.click(decide);
    const helperCount = await screen.findByRole("combobox", { name: "Anzahl der Rolle Leitung (alle Leitungsrollen)" });
    fireEvent.change(helperCount, { target: { value: "spezial_count1" } });
    expect(screen.getByText(/Aus jubla.db übernimmt hocX keine Namen/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Termin erstellen" }));
    await waitFor(() => expect(showToast).toHaveBeenCalledWith("Termin erstellt", "success"));
    const [path, init] = apiFetch.mock.calls.find(([, options]) => options?.method === "POST")!;
    expect(path).toBe("/api/integrations/hitobito/connections/c1/events/l1/decide");
    const body = JSON.parse(init.body);
    expect(body.action).toBe("create");
    expect(body.role_map["kind:leader"]).toEqual({ people: "leadership_ids", count: "spezial_count1" });
    expect(body.role_map["kind:participant"].count).toBe("participant_count");
    expect(body.save_rule).toBe(true);
  });

  it("explains a missing events scope", async () => {
    apiFetch.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/event-field-config")) return {};
      return { ...PAGE, status: { ...PAGE.status, last_error_code: "events_scope_missing" }, items: [] };
    });
    render(<HitobitoEventsDialog connection={CONNECTION} onClose={() => undefined} />);
    expect(await screen.findByText(/fehlt der Bereich «Anlässe»/)).toBeTruthy();
    expect(screen.getByText(/«Teilnehmende von Anlässen»/)).toBeTruthy();
  });
});
