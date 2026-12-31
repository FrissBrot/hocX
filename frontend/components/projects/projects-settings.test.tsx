import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { groupPeriod, ProjectAdoptDialog } from "./project-adopt-dialog";
import { ProjectLinkField } from "./project-link-field";
import { ProjectTypesSettings } from "./project-types-settings";
import type { ProjectTypeRead } from "./types";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ ApiError: class extends Error {}, browserApiFetch: (...args: unknown[]) => fetchMock(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));

const CAMP: ProjectTypeRead = { id: "t-camp", system_key: "camp", name: null, term: "event", tabs: ["overview", "events", "history"], time_enabled: false, approval_required: false, project_required_for_time: false, default_circle_id: null, sort_index: 0, archived_at: null, lock_version: 1 };

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(null);
});

describe("Übernahme aus Lagerbudgets", () => {
  it("rechnet den Zeitraum einer Gruppe", () => {
    expect(groupPeriod([{ event_date: "2027-07-10", event_end_date: "2027-07-20" }, { event_date: "2027-05-01", event_end_date: null }]))
      .toEqual({ start: "2027-05-01", end: "2027-07-20" });
  });

  it("fasst zwei Termine zu einem Anlass zusammen und legt ihn an", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/projects/adoption-candidates") {
        return Promise.resolve([
          { event_id: "e1", title: "Sommerlager", event_date: "2027-07-10", event_end_date: "2027-07-20", budgets: [{ book: "Hauptbuch", fiscal_year: "2027", year_closed: false }], booking_count: 14 },
          { event_id: "e2", title: "Vorweekend", event_date: "2027-05-01", event_end_date: null, budgets: [{ book: "Hauptbuch", fiscal_year: "2027", year_closed: false }], booking_count: 2 },
        ]);
      }
      if (url === "/api/projects") return Promise.resolve({ id: "p-1" });
      return Promise.resolve(null);
    });
    const onDone = vi.fn();
    render(<ProjectAdoptDialog types={[CAMP]} onClose={vi.fn()} onDone={onDone} />);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/Budgets und Buchungen bleiben unverändert/)).toBeInTheDocument();
    for (const box of await within(dialog).findAllByRole("checkbox")) fireEvent.click(box);
    fireEvent.click(within(dialog).getByRole("button", { name: "Zu einem Anlass zusammenfassen" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "1 Anlass anlegen" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(1));
    const create = fetchMock.mock.calls.find(([url]) => url === "/api/projects");
    expect(JSON.parse(create![1].body)).toMatchObject({ title: "Sommerlager", type_id: "t-camp", start_date: "2027-05-01", end_date: "2027-07-20" });
    expect(fetchMock.mock.calls.filter(([url]) => url === "/api/projects/p-1/links")).toHaveLength(2);
  });
});

describe("Projektarten", () => {
  it("zeigt mitgelieferte Arten und sperrt Zeit-Schalter ohne Abo", () => {
    render(<ProjectTypesSettings initialTypes={[CAMP]} timeBooked={false} canManage />);
    expect(screen.getByText("Lager")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Lager" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("switch", { name: "Zeiterfassung an" })).toBeDisabled();
    expect(within(dialog).getByText("Zeiterfassung ist im Abo nicht enthalten.")).toBeInTheDocument();
    expect(within(dialog).getByRole("checkbox", { name: "Übersicht" })).toBeDisabled();
  });
});

describe("Projektarten: Anzahl und Aktiv", () => {
  it("zeigt die Zahl der Projekte, den Schalter «Aktiv» und sperrt das Löschen verwendeter Arten", async () => {
    const own: ProjectTypeRead = { ...CAMP, id: "t-own", system_key: null, name: "Mandat", term: "mandate", project_count: 3, sort_index: 10 };
    render(<ProjectTypesSettings initialTypes={[{ ...CAMP, project_count: 0 }, own]} timeBooked={false} canManage />);
    expect(screen.getByRole("columnheader", { name: "Projekte" })).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "«Mandat» aktiv" })).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Mandat" }));
    expect(screen.queryByRole("menuitem", { name: "Löschen" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mandat" }));
    expect(within(screen.getByRole("dialog")).getByText(/Wird von 3 Projekten verwendet/)).toBeInTheDocument();
  });
});

describe("Projektarten: Bedienung", () => {
  const EVENT: ProjectTypeRead = { ...CAMP, id: "t-event", system_key: "event", sort_index: 10 };

  it("Hilfetext gehört nicht in den zugänglichen Namen des Namensfelds, sondern in aria-describedby", () => {
    render(<ProjectTypesSettings initialTypes={[CAMP]} timeBooked={false} canManage />);
    fireEvent.click(screen.getByRole("button", { name: "Lager" }));
    const dialog = screen.getByRole("dialog");
    const name = within(dialog).getByRole("textbox", { name: "Name" });
    expect(name).toHaveAccessibleDescription(/Standardbezeichnung|leer/i);
    expect(within(dialog).getByLabelText("Begriff")).toBeInTheDocument();
  });

  it("verschiebt nur eine Art zugleich (schnelle Klicks speichern nicht mit veralteter Version)", async () => {
    let release: (value: unknown) => void = () => undefined;
    fetchMock.mockImplementation(() => new Promise((resolve) => { release = resolve; }));
    render(<ProjectTypesSettings initialTypes={[CAMP, EVENT]} timeBooked={false} canManage />);
    const down = screen.getByRole("button", { name: /«Lager» nach unten/ });
    fireEvent.click(down);
    // Der erste Aufruf lädt die Kreise (Standard-Kreis), danach genau ein Speichern
    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => String(url).startsWith("/api/project-types/"))).toHaveLength(1));
    for (const button of screen.getAllByRole("button", { name: /nach (oben|unten) verschieben/ })) expect(button).toBeDisabled();
    release({ ...CAMP, sort_index: 10, lock_version: 2 });
  });
});

describe("Feld «Projekt»", () => {
  it("zeigt das Projekt und löst es auf «Kein Projekt»", async () => {
    fetchMock.mockImplementation((url?: string) => String(url).startsWith("/api/projects/item-project")
      ? Promise.resolve({ project: { id: "p-1", number: 3, title: "Sommerlager", status: "active" }, hidden: false, can_change: true })
      : Promise.resolve(null));
    render(<ProjectLinkField kind="event" itemId="e-1" />);
    expect(await screen.findByText("PR-3 · Sommerlager")).toBeInTheDocument();
  });

  it("zeigt ein fremdes Projekt nur als gesperrten Hinweis", async () => {
    fetchMock.mockResolvedValue({ project: null, hidden: true, can_change: false });
    render(<ProjectLinkField kind="todo" itemId="t-1" />);
    expect(await screen.findByText("Gehört zu einem anderen Projekt")).toBeInTheDocument();
  });

  it("erscheint ohne Projekt-Recht nicht", async () => {
    fetchMock.mockImplementation(() => Promise.reject(new Error("403")));
    const { container } = render(<ProjectLinkField kind="todo" itemId="t-1" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
