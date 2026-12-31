import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AttendanceRow, EventAttendance } from "@/lib/attendance/api";

const apiFetch = vi.fn();
const showToast = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiBaseUrl: "", browserApiFetch: (...args: unknown[]) => apiFetch(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import { ConfirmProvider } from "@/contexts/confirm-context";

import { EventAttendanceTab, attendancePresentCount, attendanceTabCount } from "./event-attendance-tab";

function row(name: string, overrides: Partial<AttendanceRow> = {}): AttendanceRow {
  return {
    participant_id: `p-${name}`,
    name,
    expected: "expected",
    rsvp: null,
    rsvp_at: null,
    rsvp_late: false,
    rsvp_channel: null,
    status: null,
    no_longer_invited: false,
    reason: null,
    ...overrides,
  };
}

function makeData(overrides: Partial<EventAttendance> = {}): EventAttendance {
  return {
    event_id: "e-1",
    title: "Gesamtprobe",
    event_date: "2999-12-20",
    event_end_date: null,
    start_time: "19:00:00",
    location: null,
    attendance_enabled: true,
    closed: false,
    invitation_circle: { id: "c-1", name: "Chor" },
    effective_circle: { id: "c-1", name: "Chor" },
    default_source: "tag",
    default_label: "Probe",
    rsvp_deadline_hours: null,
    effective_deadline_hours: 24,
    deadline_at: null,
    rsvp_deadline_at: null,
    can_manage: true,
    list_visible: true,
    attendance_list_visible: null,
    attendance_list_visible_effective: true,
    counts: { invited: 3, accepted: 1, declined: 1, open: 1, present: 0, late: 0, excused: 0, absent: 0 },
    rows: [row("Anna", { rsvp: "accepted" }), row("Beat", { rsvp: "declined", reason: { category: "holiday", note: null } }), row("Carla")],
    me: null,
    protocols: [],
    contact: null,
    rsvp_link_enabled: true,
    rsvp_link_available: true,
    rsvp_link_confidential: false,
    rsvp_link_active: 0,
    ...overrides,
  };
}

function renderTab(data: EventAttendance, setData = vi.fn()) {
  return render(
    <ConfirmProvider>
      <EventAttendanceTab eventId="e-1" tag="Probe" data={data} setData={setData} reload={vi.fn()} />
    </ConfirmProvider>
  );
}

beforeEach(() => {
  apiFetch.mockReset();
  apiFetch.mockImplementation(async (path: string) => (path === "/api/attendance/circles" ? [] : makeData()));
  showToast.mockReset();
});

describe("EventAttendanceTab", () => {
  it("aus: Schalter, drei Schritte und Vorgabe für den Tag", async () => {
    renderTab(makeData({ attendance_enabled: false, default_source: null }));
    expect(screen.getByText("Einladen")).toBeInTheDocument();
    expect(screen.getByText("Keine Vorgabe für diesen Termin.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Als Vorgabe für den Tag «Probe» speichern" })).toBeInTheDocument();
    const toggle = screen.getByRole("switch", { name: "Anwesenheit erfassen" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    await act(async () => {
      fireEvent.click(toggle);
    });
    expect(apiFetch).toHaveBeenCalledWith("/api/events/e-1/attendance/settings", { method: "PUT", body: JSON.stringify({ attendance_enabled: true }) });
  });

  it("Einstellungen: «überschrieben» erscheint nur bei abweichender Sichtbarkeit", () => {
    const def = renderTab(makeData({ attendance_list_visible: null }));
    fireEvent.click(screen.getByRole("button", { name: "Einstellungen" }));
    expect(screen.queryByText("überschrieben")).toBeNull();
    def.unmount();

    renderTab(makeData({ attendance_list_visible: false, attendance_list_visible_effective: false }));
    fireEvent.click(screen.getByRole("button", { name: "Einstellungen" }));
    expect(screen.getByText("überschrieben")).toBeInTheDocument();
  });

  it("vor Beginn: Rückmeldungen mit Filter, ohne Status-Knöpfe, Hinweis auf den Beginn", () => {
    renderTab(makeData());
    expect(screen.getByText("Kreis «Chor» · 3 Personen")).toBeInTheDocument();
    expect(screen.getByText("von 3 zugesagt")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Anwesenheit von Anna" })).toBeNull();
    expect(screen.getByText(/^Ab Beginn \(/)).toBeInTheDocument();
    expect(screen.getByText("Ferien")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Abgemeldet/ }));
    expect(screen.queryByText("Anna")).toBeNull();
    expect(screen.getByText("Beat")).toBeInTheDocument();
  });

  it("Einstellungen klappen auf und wieder zu", () => {
    renderTab(makeData());
    fireEvent.click(screen.getByRole("button", { name: "Einstellungen" }));
    expect(screen.getByText("Gilt nur für diesen Termin.")).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Anwesenheit erfassen" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: "Fertig" }));
    expect(screen.queryByText("Gilt nur für diesen Termin.")).toBeNull();
  });

  it("An-/Abmelden per Link: Schalter, Zahl der Links, «Links zurückziehen» mit Bestätigung, vertraulich gesperrt", async () => {
    const first = renderTab(makeData({ rsvp_link_active: 2, counts: { invited: 3, accepted: 1, declined: 1, open: 1, present: 0, late: 0, excused: 0, absent: 0, via_link: 1 } }));
    expect(screen.getByText("erlaubt")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Einstellungen" }));
    const toggle = screen.getByRole("switch", { name: "An-/Abmelden per Link erlauben" });
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText(/2 aktive Links/)).toBeInTheDocument();
    expect(screen.getByText(/1 per Link beantwortet/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Links zurückziehen" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("2 Links zurückziehen?")).toBeInTheDocument();
    expect(within(dialog).getByText(/Niemand kann mehr per Link antworten\. Die bisherige Antwort bleibt\./)).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Links zurückziehen" }));
    });
    expect(apiFetch).toHaveBeenCalledWith("/api/events/e-1/attendance/rsvp-links/revoke", { method: "POST", body: undefined });
    await act(async () => {
      fireEvent.click(toggle);
    });
    expect(apiFetch).toHaveBeenCalledWith("/api/events/e-1/attendance/settings", { method: "PUT", body: JSON.stringify({ rsvp_link_enabled: false }) });
    first.unmount();

    renderTab(makeData({ rsvp_link_confidential: true, rsvp_link_available: false }));
    expect(screen.getByText("nie (vertraulich)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Einstellungen" }));
    expect(screen.getByRole("switch", { name: "An-/Abmelden per Link erlauben" })).toBeDisabled();
    expect(screen.getByText("Vertraulich: nie per Link.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Links zurückziehen" })).toBeNull();
  });

  it("Antwort per Link ist in der Liste vermerkt", () => {
    renderTab(makeData({ rows: [row("Anna", { rsvp: "accepted", rsvp_channel: "link" })] }));
    expect(screen.getByText("per Link")).toBeInTheDocument();
  });

  it("ab Beginn: vier Knöpfe je Zeile, ein Tab-Halt, Pfeile wandern, Klick setzt und löscht den Status", async () => {
    const setData = vi.fn();
    const data = makeData({ event_date: "2020-01-05", rows: [row("Anna", { rsvp: "accepted", status: "present" }), row("Beat")] });
    renderTab(data, setData);
    expect(screen.getByText("Abgemeldete sind nicht automatisch entschuldigt – du entscheidest pro Person.")).toBeInTheDocument();
    const anna = screen.getByRole("group", { name: "Anwesenheit von Anna" });
    const buttons = within(anna).getAllByRole("button");
    expect(buttons.map((button) => button.getAttribute("aria-label"))).toEqual(["Anwesend", "Verspätet", "Entschuldigt", "Unentschuldigt"]);
    expect(buttons.map((button) => button.tabIndex)).toEqual([0, -1, -1, -1]);
    expect(buttons[0]).toHaveAttribute("aria-pressed", "true");

    buttons[0].focus();
    fireEvent.keyDown(buttons[0], { key: "ArrowRight" });
    expect(document.activeElement).toBe(buttons[1]);

    await act(async () => {
      fireEvent.click(buttons[1]);
    });
    expect(apiFetch).toHaveBeenCalledWith("/api/events/e-1/attendance/p-Anna/status", { method: "POST", body: JSON.stringify({ status: "late" }) });
    expect(document.activeElement).toBe(buttons[1]);
    await act(async () => {
      fireEvent.click(buttons[0]);
    });
    expect(apiFetch).toHaveBeenLastCalledWith("/api/events/e-1/attendance/p-Anna/status", { method: "POST", body: JSON.stringify({ status: null }) });
    expect(screen.getByRole("button", { name: "Anwesenheit abschliessen" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Übrige auf anwesend" })).toBeInTheDocument();
  });

  it("abgeschlossen: Hinweis mit «Wieder öffnen», Liste nur lesend", () => {
    renderTab(makeData({
      event_date: "2020-01-05",
      closed: true,
      counts: { invited: 2, accepted: 1, declined: 0, open: 1, present: 1, late: 0, excused: 1, absent: 0 },
      rows: [row("Anna", { status: "present" }), row("Beat", { status: "excused" })],
    }));
    expect(screen.getByText("Die Liste ändert sich nicht mehr und zählt in der Statistik.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Wieder öffnen" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /Anwesenheit von/ })).toBeNull();
    expect(screen.getByText("von 2 anwesend")).toBeInTheDocument();
  });

  it("im Protokoll: Hinweis mit Link, keine Erfassung hier", () => {
    renderTab(makeData({ event_date: "2020-01-05", protocols: [{ id: "pr-1", title: "1. Vorstandssitzung", status: "open" }] }));
    expect(screen.getByText("Die Anwesenheit wird im Protokoll erfasst")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "1. Vorstandssitzung" })).toHaveAttribute("href", "/protocols/pr-1");
    expect(screen.queryByRole("group", { name: /Anwesenheit von/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Anwesenheit abschliessen" })).toBeNull();
  });

  it("stellvertretend abmelden: Grund als Knöpfe", async () => {
    renderTab(makeData());
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Carla" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Stellvertretend abmelden" }));
    const dialog = screen.getByRole("dialog", { name: "Carla abmelden" });
    expect(within(dialog).getByText(/Den Grund sehen nur die Person/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Krankheit/Unfall" }));
    expect(within(dialog).getByRole("button", { name: "Krankheit/Unfall" })).toHaveAttribute("aria-pressed", "true");
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Abmelden" }));
    });
    expect(apiFetch).toHaveBeenCalledWith("/api/events/e-1/attendance/p-Carla/rsvp", {
      method: "POST",
      body: JSON.stringify({ rsvp: "declined", reason_category: "health", reason_note: null }),
    });
  });

  it("Mitglied: eigene Rückmeldung, Liste nur für die Leitung", () => {
    renderTab(makeData({ can_manage: false, list_visible: false, rows: [], me: row("Ich") }));
    expect(screen.getByText("Kommst du an «Gesamtprobe»?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ich komme" })).toBeInTheDocument();
    expect(screen.getByText("Die Liste der Eingeladenen ist in deiner Organisation nur für die Leitung sichtbar.")).toBeInTheDocument();
  });

  it("Mitglied nach Anmeldeschluss: statt der Knöpfe die Ansprechperson, keine Rückmeldung mehr", () => {
    renderTab(makeData({ can_manage: false, list_visible: false, rows: [], me: row("Ich"), rsvp_deadline_at: "2020-01-01T12:00:00+01:00", contact: "Anna Bucher" }));
    expect(screen.getByText(/Rückmeldung nicht mehr möglich · Anmeldeschluss war .*\. Fragen an Anna Bucher\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ich komme" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Ich komme nicht" })).toBeNull();
  });
});

describe("Zahlen der Anwesenheit", () => {
  it("Reiterzahl: Zusagen bzw. Anwesende von Eingeladenen, sonst «aus»", () => {
    expect(attendanceTabCount(makeData(), "aus")).toBe("1/3");
    expect(attendanceTabCount(makeData({ attendance_enabled: false }), "aus")).toBe("aus");
    const closed = makeData({ closed: true, counts: { invited: 18, accepted: 10, declined: 2, open: 6, present: 13, late: 1, excused: 3, absent: 1 } });
    expect(attendanceTabCount(closed, "aus")).toBe("14/18");
  });

  it("Vorschlag für die Teilnehmeranzahl nur bei abgeschlossener Anwesenheit", () => {
    expect(attendancePresentCount(makeData())).toBeNull();
    expect(attendancePresentCount(false)).toBeNull();
    expect(attendancePresentCount(makeData({ closed: true, counts: { invited: 5, accepted: 0, declined: 0, open: 0, present: 3, late: 1, excused: 1, absent: 0 } }))).toBe(4);
  });
});
