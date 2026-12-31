import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { parseBudgetChf, parseBudgetHours, ProjectDialog } from "./project-dialog";
import { ProjectCloseDialog } from "./project-close-dialog";
import { itemHref } from "./project-links";
import { ProjectOverviewTab } from "./project-overview-tab";
import { isPastProject, ProjectsView } from "./projects-view";
import type { ProjectAccess, ProjectOverview, ProjectRead, ProjectTypeRead } from "./types";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), useSearchParams: () => new URLSearchParams() }));

const ACCESS: ProjectAccess = {
  manage: true, meetingsRead: true, meetingsEdit: true, financesRead: false, accounting: false, billingRead: false, billingManage: false,
  partners: false, time: false, timeTrack: false, participantsRead: true, eventView: false,
};

const TYPES: ProjectTypeRead[] = [
  { id: "t-camp", system_key: "camp", name: null, term: "event", tabs: [], time_enabled: false, approval_required: false, project_required_for_time: false, default_circle_id: null, sort_index: 0, archived_at: null, lock_version: 1 },
  { id: "t-gen", system_key: "general", name: null, term: "project", tabs: [], time_enabled: false, approval_required: false, project_required_for_time: false, default_circle_id: null, sort_index: 1, archived_at: null, lock_version: 1 },
];

const PROJECT: ProjectRead = {
  id: "p-1", number: 14, title: "Sommerlager 2027", type: { id: "t-camp", system_key: "camp", name: null, term: "event" }, status: "active",
  start_date: "2027-07-10", end_date: "2027-07-20", leader: { id: "u-1", display_name: "Timo Weber" }, deputy: null, partner: null,
  partner_hidden: false, location: "Zeltplatz", description: null, tags: [], circle_id: null, classification: 1, billing_mode: "none",
  budget_minutes: null, budget_rappen: null, closed_at: null, closed_reason: null, reopened_at: null, reopened_reason: null, archived_at: null,
  lock_version: 3, created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-01T10:00:00Z", can_edit: true, can_manage: true,
};

beforeEach(() => {
  fetchMock.mockReset();
});

describe("Hilfsfunktionen", () => {
  it("liest Stunden und Franken", () => {
    expect(parseBudgetHours("80")).toBe(4800);
    expect(parseBudgetHours("7,5")).toBe(450);
    expect(parseBudgetHours("")).toBeNull();
    expect(parseBudgetHours("abc")).toBeUndefined();
    expect(parseBudgetChf("12'000.00")).toBe(1_200_000);
    expect(parseBudgetChf("0")).toBe(0);
    expect(parseBudgetChf("x")).toBeUndefined();
  });

  it("ordnet vergangene Anlässe nach Ende bzw. Start ein", () => {
    expect(isPastProject({ start_date: "2026-01-01", end_date: "2026-01-03" }, "2026-06-01")).toBe(true);
    expect(isPastProject({ start_date: "2026-05-30", end_date: "2026-06-02" }, "2026-06-01")).toBe(false);
    expect(isPastProject({ start_date: null, end_date: null }, "2026-06-01")).toBe(false);
  });

  it("führt in den Bereich des Objekts", () => {
    expect(itemHref({ kind: "event", id: "e1" })).toBe("/events?event=e1");
    expect(itemHref({ kind: "todo", id: "t1" })).toBe("/todos?todo=t1");
    expect(itemHref({ kind: "file", id: "f1" })).toBe("/files?open=f1");
  });
});

describe("Projektliste", () => {
  it("lädt mit Standardfilter «offen» und zeigt Nummer, Titel und Status", async () => {
    fetchMock.mockResolvedValue({ items: [{ ...PROJECT, archived: false }], total: 1 });
    render(<ProjectsView access={ACCESS} types={TYPES} people={[]} ownUserId="u-1" />);
    expect(await screen.findAllByText("Sommerlager 2027")).not.toHaveLength(0);
    expect(fetchMock.mock.calls[0][0]).toContain("status=open");
    expect(screen.getAllByText("PR-14").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("switch", { name: "Nur meine" }));
    await waitFor(() => expect(fetchMock.mock.calls.at(-1)?.[0]).toContain("leader_id=u-1"));
  });

  it("zeigt Ampel mit Form und Grund, Pendenzen und nächsten Termin aus dem Stand der Zeile", async () => {
    const stats = {
      light: "yellow" as const, reason: { code: "hours_high" as const, level: "warning" as const, tab: "time" as const, count: null, percent: 85, days: null },
      todos_open: 4, minutes_recorded: 6120, budget_minutes: 7200, next_event: { id: "e1", title: "Abnahme", date: "2027-04-08" },
    };
    fetchMock.mockResolvedValue({ items: [{ ...PROJECT, archived: false, stats }], total: 1 });
    render(<ProjectsView access={ACCESS} types={TYPES} people={[]} ownUserId="u-1" />);
    expect((await screen.findAllByText("Stundenbudget zu 85 % verbraucht"))[0]).toHaveClass("project-ampel-yellow");
    expect(fetchMock.mock.calls[0][0]).toContain("stats=true");
    expect(screen.getByText("102 / 120")).toBeInTheDocument();
    expect(screen.getAllByText(/^Abnahme, /).length).toBeGreaterThan(0);
  });

  it("bietet bei Filter ohne Treffer «Filter zurücksetzen» an", async () => {
    fetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<ProjectsView access={ACCESS} types={TYPES} people={[]} ownUserId="u-1" />);
    fireEvent.click(await screen.findByRole("switch", { name: "Nur meine" }));
    expect(await screen.findByText("Kein Projekt passt")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Filter zurücksetzen" }));
    await waitFor(() => expect(screen.getByRole("switch", { name: "Nur meine" })).not.toBeChecked());
  });

  it("zeigt im Verein «Anlässe» mit Gruppen und Leerzustand mit zwei Einstiegen", async () => {
    fetchMock.mockResolvedValue({ items: [], total: 0 });
    render(<ProjectsView access={{ ...ACCESS, eventView: true }} types={TYPES} people={[]} ownUserId={null} />);
    expect(await screen.findByText("Noch keine Anlässe")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Anlässe" })).toBeInTheDocument();
  });
});

describe("Projekt-Dialog", () => {
  it("wählt zuerst die Art, sperrt «Ende vor Start» und legt mit der gewählten Art an", async () => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(url.startsWith("/api/reading-circles") ? [] : { ...PROJECT, id: "p-new" }));
    const onSaved = vi.fn();
    render(<ProjectDialog access={ACCESS} types={TYPES} people={[]} project={null} onClose={vi.fn()} onSaved={onSaved} />);
    // Schritt 1: nur die Art, erst «Weiter» zeigt das Formular
    expect(screen.queryByLabelText("Titel")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /Lager/ }));
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByRole("button", { name: "Ändern" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Titel/), { target: { value: "Herbstlager" } });
    const submit = screen.getByRole("button", { name: "Anlass anlegen" });
    expect(submit).not.toBeDisabled();
    fireEvent.click(submit);
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const call = fetchMock.mock.calls.find(([url]) => url === "/api/projects");
    expect(JSON.parse(call?.[1].body)).toMatchObject({ title: "Herbstlager", type_id: "t-camp" });
  });

  it("zeigt «Die Art ist fix», sobald Zeit oder Rechnungen am Projekt hängen, und schickt die Art nicht mit", async () => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(url.startsWith("/api/reading-circles") ? [] : PROJECT));
    const onSaved = vi.fn();
    render(<ProjectDialog access={ACCESS} types={TYPES} people={[]} project={{ ...PROJECT, type_locked: true }} onClose={vi.fn()} onSaved={onSaved} />);
    expect(screen.getByText(/Die Art ist fix/)).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Projektart" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const call = fetchMock.mock.calls.find(([url]) => url === "/api/projects/p-1");
    expect(JSON.parse(call?.[1].body)).not.toHaveProperty("type_id");
  });
});

describe("Übersicht", () => {
  it("zeigt Ampel mit Wort und Gründen als Link in den Reiter", () => {
    const overview: ProjectOverview = {
      counts: { todo: 4, event: 1, file: 0 }, truncated: false, todos_open: 3, todos_overdue: 2,
      next_todos: [], next_events: [{ kind: "event", id: "e1", title: "Vorweekend", date: "2027-06-01", status: null, classification: 1, writable: true }],
      minutes_recorded: null, budget_minutes: null,
      traffic_light: { level: "yellow", reasons: [{ code: "todos_overdue", level: "warning", tab: "todos", count: 2, percent: null, days: null }] },
    };
    const onOpenTab = vi.fn();
    render(<ProjectOverviewTab project={PROJECT} overview={overview} tabs={["overview", "todos", "events", "history"]} onOpenTab={onOpenTab} />);
    expect(screen.getByText("Achtung")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "2 Pendenzen überfällig" }));
    expect(onOpenTab).toHaveBeenCalledWith("todos");
    expect(screen.getByRole("link", { name: "Vorweekend" })).toHaveAttribute("href", "/events?event=e1");
  });
});

describe("Übersicht: Verrechnet und Stunden", () => {
  it("zeigt «Verrechnet» mit offenem Betrag nur mit Zahlen vom Backend und den verbrauchten Anteil", () => {
    const overview: ProjectOverview = {
      counts: { todo: 0 }, truncated: false, todos_open: 0, todos_overdue: 0, next_todos: [], next_events: [],
      minutes_recorded: 4410, budget_minutes: 4800, traffic_light: { level: "green", reasons: [] },
      billed_rappen: 620000, unbilled_rappen: 264000,
    };
    render(<ProjectOverviewTab project={PROJECT} overview={overview} tabs={["overview", "todos"]} onOpenTab={vi.fn()} currency="CHF" />);
    expect(screen.getByText("Verrechnet")).toBeInTheDocument();
    expect(screen.getByText(/2.640\.00 offen/)).toBeInTheDocument();
    // 4410 / 4800 Minuten = 91.875 % → abgerundet 91 %
    expect(screen.getByRole("img", { name: "91 % verbraucht" })).toBeInTheDocument();
  });

  it("lässt «Verrechnet» ohne Leserecht weg", () => {
    const overview: ProjectOverview = {
      counts: {}, truncated: false, todos_open: 0, todos_overdue: 0, next_todos: [], next_events: [],
      minutes_recorded: null, budget_minutes: null, traffic_light: { level: "grey", reasons: [] }, billed_rappen: null, unbilled_rappen: null,
    };
    render(<ProjectOverviewTab project={PROJECT} overview={overview} tabs={["overview"]} onOpenTab={vi.fn()} />);
    expect(screen.queryByText("Verrechnet")).not.toBeInTheDocument();
  });
});

describe("Abschliessen", () => {
  it("sperrt den Abschluss bei Zeit im Entwurf und nennt den Grund", async () => {
    fetchMock.mockResolvedValue({ todos_open: 2, time_draft: 3, time_submitted: 0, unbilled_minutes: null, unbilled_rappen: null, invoices_open: null, supplier_invoices_open: null, blocked: true });
    render(<ProjectCloseDialog project={PROJECT} currency="CHF" onClose={vi.fn()} onClosed={vi.fn()} onOpenTab={vi.fn()} />);
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("3 Zeiteinträge noch im Entwurf")).toBeInTheDocument();
    expect(within(dialog).getByText(/2 Pendenzen offen/)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Projekt abschliessen" })).toBeDisabled();
  });
});
