import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { EventSummary, ParticipantSummary } from "@/types/api";

const apiFetch = vi.fn();
const showToast = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiBaseUrl: "", browserApiFetch: (...args: unknown[]) => apiFetch(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));
// Rich-Text-Editor (TipTap) als einfaches Textfeld: hier zählt nur der Wert.
vi.mock("@/components/ui/rich-text-editor-lazy", () => ({
  LazyRichTextEditor: ({ value, onChange, readOnly }: { value: string; onChange: (v: string) => void; readOnly?: boolean }) => (
    <textarea data-testid="rte" value={value} readOnly={readOnly} onChange={(e) => onChange(e.target.value)} />
  ),
}));

import { blankEvent, clampParticipantCount, createEventBody, EVENT_PARTICIPANT_COUNT_MAX, EventDialog, startDatePatch } from "./event-dialog";
import { EVENT_TEXT_SAVE_DELAY_MS } from "./use-event-autosave";
import { DEFAULT_EVENT_FIELD_CONFIG, publishEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { ConfirmProvider } from "@/contexts/confirm-context";

const MORE = "Mehr: Abgesagt markieren, Stufe ändern, Löschen";

const participants = [
  { id: "p-1", display_name: "Anna Muster" },
  { id: "p-2", display_name: "Beat Beispiel" },
] as ParticipantSummary[];

function makeEvent(overrides: Partial<EventSummary> = {}): EventSummary {
  return { ...blankEvent("2026-05-02"), id: "e-1", tenant_id: "t-1", title: "Wanderung", ...overrides };
}

function renderDialog(props: Partial<Parameters<typeof EventDialog>[0]> = {}) {
  return render(
    <EventDialog
      open
      onClose={vi.fn()}
      event={null}
      availableParticipants={participants}
      knownEventTags={["Sitzung"]}
      cycleConfigs={[]}
      {...props}
    />
  );
}

beforeEach(() => {
  publishEventFieldConfig(DEFAULT_EVENT_FIELD_CONFIG);
  apiFetch.mockReset();
  apiFetch.mockImplementation(async (path: string) => (path === "/api/cycle-configs" ? [] : null));
  showToast.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("EventDialog – Anlegen", () => {
  it("erstellt erst mit Titel und Datum und reicht den neuen Termin weiter", async () => {
    const saved = makeEvent({ id: "e-new", title: "Lager" });
    apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/events" && init?.method === "POST") return saved;
      return path === "/api/cycle-configs" ? [] : null;
    });
    const onCreated = vi.fn();
    renderDialog({ initialDate: "2026-05-02", onCreated });

    const create = screen.getByRole("button", { name: "Termin erstellen" });
    expect(create).toBeDisabled();
    expect(screen.getByRole("status").textContent).toContain("Titel und Datum ausfüllen");

    fireEvent.change(screen.getByLabelText("Titel"), { target: { value: "  Lager  " } });
    expect(create).toBeEnabled();
    fireEvent.click(create);

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(saved));
    const post = apiFetch.mock.calls.find(([path, init]) => path === "/api/events" && init?.method === "POST");
    const body = JSON.parse(post![1].body as string);
    expect(body).toMatchObject({ title: "Lager", event_date: "2026-05-02", event_end_date: null, participant_count: 0, is_cancelled: false });
    // Zyklen nicht angefasst: das Backend ordnet nach Datum zu.
    expect(body.cycle_assignments).toBeUndefined();
    expect(showToast).toHaveBeenCalledWith("Termin erstellt", "success");
  });

  it("bleibt ohne Datum gesperrt (Pflichtfeld)", () => {
    renderDialog({ initialDate: "" });
    fireEvent.change(screen.getByLabelText("Titel"), { target: { value: "Ohne Datum" } });
    expect(screen.getByRole("button", { name: "Termin erstellen" })).toBeDisabled();
  });

  it("zeigt einen Fehler-Toast, wenn das Anlegen scheitert", async () => {
    apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/events" && init?.method === "POST") throw new Error("date must be between 1900-01-01 and 2999-12-31");
      return path === "/api/cycle-configs" ? [] : null;
    });
    const onCreated = vi.fn();
    renderDialog({ initialDate: "2026-05-02", onCreated });
    fireEvent.change(screen.getByLabelText("Titel"), { target: { value: "Lager" } });
    fireEvent.click(screen.getByRole("button", { name: "Termin erstellen" }));
    await waitFor(() => expect(showToast).toHaveBeenCalledWith("date must be between 1900-01-01 and 2999-12-31", "error"));
    expect(onCreated).not.toHaveBeenCalled();
  });

  it("Anlegen zeigt alle Reiter, wählbar ist nur die Übersicht; Erstellen steht unten", () => {
    const { unmount } = renderDialog({ initialDate: "2026-05-02" });
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["Übersicht", "Personen", "Anwesenheit", "Weitere Felder"]);
    expect(tabs.slice(1).every((tab) => tab.hasAttribute("disabled"))).toBe(true);
    expect(screen.getByRole("button", { name: "Abbrechen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Mehr/ })).toBeNull();
    unmount();
    renderDialog({ event: makeEvent(), onUpdate: vi.fn() });
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Übersicht", "Personen", "Weitere Felder"]);
  });
});

describe("EventDialog – Bearbeiten", () => {
  it("speichert den Titel automatisch nach der Tipp-Pause", async () => {
    vi.useFakeTimers();
    const onUpdate = vi.fn().mockResolvedValue(true);
    renderDialog({ event: makeEvent(), onUpdate });
    expect(screen.queryByRole("button", { name: "Termin erstellen" })).toBeNull();

    fireEvent.change(screen.getByLabelText("Titel"), { target: { value: "Wanderung Rigi" } });
    expect(onUpdate).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(EVENT_TEXT_SAVE_DELAY_MS);
      await vi.runAllTimersAsync();
    });
    expect(onUpdate).toHaveBeenCalledWith({ title: "Wanderung Rigi" });
    expect(screen.getByRole("status").textContent).toBe("Alle Änderungen gespeichert");
  });

  it("meldet «Nicht gespeichert» und sendet mit «Nochmals» erneut", async () => {
    const onUpdate = vi.fn().mockResolvedValueOnce(false).mockResolvedValue(true);
    renderDialog({ event: makeEvent(), onUpdate });
    fireEvent.click(screen.getByRole("button", { name: MORE }));
    await act(async () => {
      fireEvent.click(screen.getByRole("menuitem", { name: "Als abgesagt markieren" }));
    });
    expect(onUpdate).toHaveBeenCalledWith({ is_cancelled: true });
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Nicht gespeichert"));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Nochmals" }));
    });
    expect(onUpdate).toHaveBeenCalledTimes(2);
    expect(onUpdate).toHaveBeenLastCalledWith({ is_cancelled: true });
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Alle Änderungen gespeichert"));
  });

  it("zeigt Stufe und «Abgesagt» als Chips im Kopf", () => {
    renderDialog({ event: makeEvent({ is_cancelled: true, location: "Turnhalle" }), onUpdate: vi.fn(), onClassificationChanged: vi.fn() });
    expect(screen.getByRole("button", { name: /^Stufe ändern/ })).toBeInTheDocument();
    expect(screen.getAllByText("Abgesagt").length).toBeGreaterThan(0);
    expect(screen.getByTitle("Turnhalle")).toBeInTheDocument();
  });

  it("wählt Personen einer Rolle mit Ausgangsstand für den Server", async () => {
    const onUpdate = vi.fn().mockResolvedValue(true);
    renderDialog({ event: makeEvent({ organizer_ids: ["p-2"] }), onUpdate });
    fireEvent.click(screen.getByRole("tab", { name: /Personen/ }));
    expect(screen.getByText("Beat Beispiel")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Bearbeiten" })[0]);
    expect(screen.getByRole("textbox", { name: "Organisatoren wählen" })).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("checkbox", { name: "Anna Muster" }));
    });
    expect(onUpdate).toHaveBeenCalledWith({ organizer_ids: ["p-2", "p-1"], role_ids_base: { organizer_ids: ["p-2"] } });
  });

  // 1.12.2 (A-5): Leser ohne participants.read sehen die Namen der Eingetragenen; wer bearbeiten
  // darf, aber keine Mitglieder sieht, bekommt keinen Auswahl-Knopf, sondern einen Hinweis
  it("zeigt eingetragene Personen mit Namen und ohne Auswahl, wenn Mitglieder nicht sichtbar sind", () => {
    renderDialog({ event: makeEvent({ organizer_ids: ["p-2"] }), onUpdate: vi.fn(), canPickPeople: false });
    fireEvent.click(screen.getByRole("tab", { name: /Personen/ }));
    expect(screen.getByText("Beat Beispiel")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Bearbeiten" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Hinzufügen" })).toBeNull();
    expect(screen.getByTestId("event-people-no-permission").textContent).toContain("Mitglieder ansehen");
  });

  it("zeigt Lesern die Namen ohne Hinweis und ohne Auswahl", () => {
    renderDialog({ event: makeEvent({ organizer_ids: ["p-2"] }), readOnly: true, canPickPeople: false });
    fireEvent.click(screen.getByRole("tab", { name: /Personen/ }));
    expect(screen.getByText("Beat Beispiel")).toBeInTheDocument();
    expect(screen.queryByTestId("event-people-no-permission")).toBeNull();
  });

  it("zeigt im Menü Löschen und Absage", async () => {
    const onDelete = vi.fn();
    const onUpdate = vi.fn().mockResolvedValue(true);
    renderDialog({ event: makeEvent(), onUpdate, onDelete });
    fireEvent.click(screen.getByRole("button", { name: MORE }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Termin löschen" }));
    expect(onDelete).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: MORE }));
    await act(async () => {
      fireEvent.click(screen.getByRole("menuitem", { name: "Als abgesagt markieren" }));
    });
    expect(onUpdate).toHaveBeenCalledWith({ is_cancelled: true });
  });

  it("ohne Recht: Hinweis, Felder gesperrt, kein Menü", () => {
    renderDialog({ event: makeEvent(), onUpdate: vi.fn(), readOnly: true });
    expect(screen.getByText(/^Nur Ansicht: Für Änderungen/)).toBeInTheDocument();
    expect(screen.getByText("Nur Ansicht")).toBeInTheDocument();
    expect(screen.getByLabelText("Titel")).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: MORE })).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("zeigt «Abrechnung» nur mit Kassenrecht, auch in der Leseansicht (1.16)", () => {
    const { unmount } = renderDialog({ event: makeEvent(), onUpdate: vi.fn(), readOnly: true, canSeeSettlement: true });
    expect(screen.getByRole("link", { name: "Abrechnung" })).toHaveAttribute("href", "/finances/events/e-1");
    unmount();
    renderDialog({ event: makeEvent(), onUpdate: vi.fn() });
    expect(screen.queryByRole("link", { name: "Abrechnung" })).toBeNull();
  });
});

describe("EventDialog – Zusatzfelder (event_field_config)", () => {
  it("übernimmt Namen und blendet ausgeblendete Spezialfelder aus", () => {
    publishEventFieldConfig({
      ...DEFAULT_EVENT_FIELD_CONFIG,
      spezial_text1: { label: "Material", hidden: false },
      spezial_text2: { label: "", hidden: true },
      spezial_text3: { label: "", hidden: true },
      spezial_time1: { label: "Treffpunkt-Zeit", hidden: false },
      spezial_time2: { label: "", hidden: true },
      spezial2_ids: { label: "", hidden: true },
      spezial1_ids: { label: "Fahrer", hidden: false },
    });
    renderDialog({ event: makeEvent(), onUpdate: vi.fn(), fieldSettingsHref: "/tenant-settings/events" });

    fireEvent.click(screen.getByRole("tab", { name: /Weitere Felder/ }));
    expect(screen.getByText("Material")).toBeInTheDocument();
    expect(screen.getByText("Treffpunkt-Zeit")).toBeInTheDocument();
    expect(screen.queryByText("Spezial Text 2")).toBeNull();
    expect(screen.getByRole("link", { name: "Zu den Einstellungen" })).toHaveAttribute("href", "/tenant-settings/events#event-fields");

    fireEvent.click(screen.getByRole("tab", { name: /Personen/ }));
    expect(screen.getByText("Fahrer")).toBeInTheDocument();
    expect(screen.queryByText("Spezial 2")).toBeNull();
    expect(screen.getByText("Spezial 3")).toBeInTheDocument();
  });
});

describe("Hilfsfunktionen", () => {
  it("begrenzt die Teilnehmerzahl auf den Spaltenbereich", () => {
    expect(clampParticipantCount(-3)).toBe(0);
    expect(clampParticipantCount(12.7)).toBe(12);
    expect(clampParticipantCount(Number.NaN)).toBe(0);
    expect(clampParticipantCount(1e12)).toBe(EVENT_PARTICIPANT_COUNT_MAX);
  });

  it("verschiebt den Start hinter das Enddatum: das Enddatum wandert mit (gleiche Dauer)", async () => {
    const onUpdate = vi.fn().mockResolvedValue(true);
    renderDialog({ event: makeEvent({ event_date: "2026-05-02", event_end_date: "2026-05-04" }), onUpdate });

    await act(async () => {
      fireEvent.change(screen.getByLabelText("Startdatum"), { target: { value: "10.05.2026" } });
    });

    // Sonst lehnt das Backend die Änderung ab («Enddatum liegt vor dem Start»): Lager lassen sich nicht verschieben.
    expect(onUpdate).toHaveBeenCalledWith({ event_date: "2026-05-10", event_end_date: "2026-05-12" });
  });

  it("schickt ein Enddatum nur, wenn es nach dem Start liegt", () => {
    const draft = { ...blankEvent("2026-05-02"), title: " Lager ", event_end_date: "2026-05-01" };
    expect(createEventBody(draft, undefined).event_end_date).toBeNull();
    expect(createEventBody({ ...draft, event_end_date: "2026-05-04" }, undefined).event_end_date).toBe("2026-05-04");
    expect(createEventBody(draft, undefined).title).toBe("Lager");
  });
});

describe("EventDialog – Anlass aus hitobito", () => {
  const hitobito = {
    provider: "hitobito", managed: true, link_state: "linked" as const, remote_state: "active" as const, connection_name: "Jungwacht", source_name: "jubla.db",
    locked_fields: ["title", "event_date", "location", "spezial_count1", "leadership_ids"], counts: { spezial_count1: 10 }, unlinked_people: 4,
  };

  it("sperrt übernommene Felder und bietet «Verknüpfung aufheben» an", async () => {
    const onUpdate = vi.fn(() => true);
    apiFetch.mockImplementation(async () => ({ state: "unlinked" }));
    render(
      <ConfirmProvider>
        <EventDialog open onClose={vi.fn()} event={makeEvent({ title: "Sommerlager", spezial_count1: 10, integration_source: hitobito })}
          availableParticipants={participants} knownEventTags={[]} cycleConfigs={[]} onUpdate={onUpdate} />
      </ConfirmProvider>
    );
    expect(screen.getByLabelText("Titel")).toHaveAttribute("readonly");
    expect(screen.getByText(/Verwaltet über jubla.db \(Jungwacht\)/)).toBeInTheDocument();
    expect(screen.getByText(/4 Personen aus jubla.db sind nicht mit hocX verknüpft/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Weitere Felder/ }));
    expect(screen.getByRole("spinbutton", { name: /Spezial Zahl 1/ })).toHaveAttribute("readonly");
    expect(screen.getByRole("spinbutton", { name: /Spezial Zahl 2/ })).not.toHaveAttribute("readonly");
    fireEvent.click(screen.getByRole("tab", { name: /Übersicht/ }));
    fireEvent.click(screen.getByRole("button", { name: "Verknüpfung aufheben" }));
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Verknüpfung aufheben" }).length).toBeGreaterThan(1));
    fireEvent.click(screen.getAllByRole("button", { name: "Verknüpfung aufheben" }).at(-1)!);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/events/e-1/hitobito/unlink", expect.objectContaining({ method: "POST" })));
    await waitFor(() => expect(onUpdate).toHaveBeenCalledWith({}));
    expect(await screen.findByText(/Die Verknüpfung mit jubla.db \(Jungwacht\) ist aufgehoben/)).toBeInTheDocument();
    expect(screen.getByLabelText("Titel")).not.toHaveAttribute("readonly");
  });
});

describe("EventDialog – Herkunft OpenHolidays", () => {
  it("zeigt den Hinweis für nachgeführte und von Hand geänderte Termine", () => {
    const { unmount } = renderDialog({ event: makeEvent({ title: "Bundesfeiertag", event_category_id: 5, integration_source: { provider: "openholidays", managed: true } }) });
    expect(screen.getByText("Aus OpenHolidays übernommen. Änderst du ihn, wird er nicht mehr automatisch nachgeführt.")).toBeInTheDocument();
    unmount();
    renderDialog({ event: makeEvent({ title: "1. August Brunch", integration_source: { provider: "openholidays", managed: false } }) });
    expect(screen.getByText("Von Hand geändert – wird nicht mehr nachgeführt.")).toBeInTheDocument();
  });

  it("zeigt nichts bei eigenen Terminen", () => {
    renderDialog({ event: makeEvent({ integration_source: null }) });
    expect(screen.queryByText(/OpenHolidays/)).not.toBeInTheDocument();
    expect(screen.queryByText(/nicht mehr nachgeführt/)).not.toBeInTheDocument();
  });
});

describe("EventDialog – Reiter «Aktivitäten» (Design 53288f050355)", () => {
  const marker = (id: string, start: string, end: string, extra: Record<string, unknown> = {}) => ({
    id, origin: "external", kind: "activity", title: `Aktivität ${id}`, description: null, location: "Lagerplatz", url: null,
    starts_at: start, ends_at: end, all_day: false, tz: "Europe/Zurich", source_id: "s", source_title: "eCamp", provider: "ecamp3",
    photo_count: 0, metadata: {}, editable: false, preview_thumbnail_urls: [], ...extra,
  });

  it("zeigt Aktivitäten im Zeitraum nach Tagen, mit Fotozahl und Link zur Verwaltung", async () => {
    apiFetch.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/time-markers?")) {
        return {
          total: 4,
          items: [
            marker("lager", "2026-07-11T00:00", "2026-07-19T00:00", { kind: "period" }),
            marker("b", "2026-07-12T14:00", "2026-07-12T17:30", { photo_count: 51, preview_thumbnail_urls: ["/api/stored-files/x/thumbnail"] }),
            marker("a", "2026-07-11T09:00", "2026-07-11T11:30"),
            marker("c", "2026-07-12T20:00", "2026-07-12T21:00"),
          ],
        };
      }
      return path === "/api/cycle-configs" ? [] : null;
    });
    renderDialog({ event: makeEvent({ event_date: "2026-07-11", event_end_date: "2026-07-18" }), canSeeActivities: true, canManageActivities: true });
    const tab = await screen.findByRole("tab", { name: /Aktivitäten/ });
    expect(tab).toHaveTextContent("3");
    const query = String(apiFetch.mock.calls.find(([path]) => String(path).startsWith("/api/time-markers"))?.[0]);
    expect(query).toContain("date_from=2026-07-11");
    expect(query).toContain("date_to=2026-07-18");
    expect(query).toContain("previews=2");
    fireEvent.click(tab);
    expect(screen.getByText("aus eCamp · 3 Aktivitäten")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Aktivitäten verwalten" })).toHaveAttribute("href", "/events/activities");
    expect(screen.getByRole("link", { name: "51 Fotos von «Aktivität b» ansehen" })).toHaveAttribute("href", "/photos/activities/b");
    expect(screen.getByText("2 Tage · 3 Aktivitäten")).toBeInTheDocument();
    expect(screen.getByText("51 Fotos im Termin")).toBeInTheDocument();
    expect(screen.getByLabelText("Aktivitäten nach Tagen")).toHaveAttribute("tabindex", "0");
    expect(screen.queryByText("Aktivität lager")).not.toBeInTheDocument();
  });

  it("ohne Aktivitäten oder ohne Recht gibt es den Reiter nicht", async () => {
    apiFetch.mockImplementation(async (path: string) => (path.startsWith("/api/time-markers?") ? { total: 0, items: [] } : path === "/api/cycle-configs" ? [] : null));
    renderDialog({ event: makeEvent(), canSeeActivities: true });
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith(expect.stringContaining("/api/time-markers?")));
    expect(screen.queryByRole("tab", { name: /Aktivitäten/ })).not.toBeInTheDocument();
    apiFetch.mockClear();
    renderDialog({ event: makeEvent() });
    expect(apiFetch).not.toHaveBeenCalledWith(expect.stringContaining("/api/time-markers"));
  });
});

describe("startDatePatch", () => {
  it("lässt das Enddatum stehen, solange der Start nicht dahinter rutscht", () => {
    expect(startDatePatch({ event_date: "2026-05-02", event_end_date: "2026-05-04" }, "2026-05-03")).toEqual({ event_date: "2026-05-03" });
    expect(startDatePatch({ event_date: "2026-05-02", event_end_date: null }, "2026-06-01")).toEqual({ event_date: "2026-06-01" });
  });

  it("zieht das Enddatum bei gleicher Dauer nach, eintägig wird ohne Ende", () => {
    expect(startDatePatch({ event_date: "2026-12-30", event_end_date: "2027-01-02" }, "2027-02-01")).toEqual({ event_date: "2027-02-01", event_end_date: "2027-02-04" });
    expect(startDatePatch({ event_date: "2026-05-02", event_end_date: "2026-05-02" }, "2026-05-09")).toEqual({ event_date: "2026-05-09", event_end_date: null });
  });

  it("lässt das Ende weg, wenn es hinter 2999 läge", () => {
    expect(startDatePatch({ event_date: "2999-12-01", event_end_date: "2999-12-05" }, "2999-12-30")).toEqual({ event_date: "2999-12-30", event_end_date: null });
  });
});
