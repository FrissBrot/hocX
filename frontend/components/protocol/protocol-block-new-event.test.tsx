import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn(), ApiError: class extends Error {} }));

import { browserApiFetch } from "@/lib/api/client";
import { newEventPayload, newEventReady } from "./protocol-block-new-event";
import { ProtocolBlockLinkDialog } from "./protocol-block-link-dialog";
import type { EventSummary } from "@/types/api";

// Termin direkt im Protokoll-Block anlegen (1.17): Schritt 1 → «Neuer Termin» → Schritt 2 →
// «Erstellen und verknüpfen». Angelegt wird erst mit dem letzten Knopf (ein Aufruf).

const event = (id: string, title: string, extra: Partial<EventSummary> = {}) =>
  ({ id, title, event_date: "2027-03-14", start_time: "10:00:00", location: "Dorfplatz", tag: "Auftritt", ...extra }) as EventSummary;

function mockApi(defaults = { classification_default: 2, classification_selectable: [1, 2], protocol_level: 2 }) {
  vi.mocked(browserApiFetch).mockImplementation(async (input: unknown) => {
    const path = String(input ?? "");
    if (path.includes("/linkable-events")) return [event("e-1", "Auftritt am Frühlingsmarkt")];
    if (path.includes("/new-event-defaults")) return defaults;
    if (path === "/api/tag-config") return { Auftritt: { attendance: true } };
    return null;
  });
}

beforeEach(() => vi.mocked(browserApiFetch).mockReset());

describe("Neuer Termin im Block", () => {
  it("sammelt die Felder, zeigt Stufe und Anwesenheit und legt erst beim letzten Knopf an", async () => {
    mockApi();
    const onCreateEvent = vi.fn().mockResolvedValue(true);
    const onLinkEvent = vi.fn();
    const onClose = vi.fn();
    render(
      <ProtocolBlockLinkDialog mode="event" elementId="el-1" agendaTitle="Vorstandsessen" onClose={onClose} onLinkEvent={onLinkEvent} onCreateEvent={onCreateEvent} />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Neuen Termin erstellen" }));
    expect(screen.getByText("Wird im Kalender angelegt und gleich verknüpft")).toBeInTheDocument();
    // Titel aus dem Traktandum, «Weiter» erst mit Datum
    expect(screen.getByDisplayValue("Vorstandsessen")).toBeInTheDocument();
    const next = screen.getByRole("button", { name: "Weiter" });
    expect(next).toBeDisabled();
    const date = screen.getByRole("textbox", { name: "Datum" });
    fireEvent.change(date, { target: { value: "20.03.2027" } });
    fireEvent.blur(date);
    // Stufe wie das Protokoll (vertraulich) vorgewählt
    expect(await screen.findByRole("radio", { name: "Vertraulich" })).toBeChecked();
    expect(screen.getByText(/Anwesenheit: aus/)).toBeInTheDocument();
    await waitFor(() => expect(next).toBeEnabled());
    fireEvent.click(next);
    expect(screen.getByText("Welche Felder im Protokoll stehen")).toBeInTheDocument();
    expect(onCreateEvent).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Erstellen und verknüpfen" }));
    await waitFor(() => expect(onCreateEvent).toHaveBeenCalled());
    const [draft, fields] = onCreateEvent.mock.calls[0];
    expect(draft).toMatchObject({ title: "Vorstandsessen", event_date: "2027-03-20", classification: 2 });
    expect(fields.length).toBeGreaterThan(0);
    expect(onLinkEvent).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it("weist auf einen ähnlichen Termin am selben Tag hin und verknüpft ihn statt anzulegen", async () => {
    mockApi();
    const onLinkEvent = vi.fn().mockResolvedValue(true);
    render(
      <ProtocolBlockLinkDialog mode="event" elementId="el-1" agendaTitle="Frühlingsmarkt" onClose={vi.fn()} onLinkEvent={onLinkEvent} onCreateEvent={vi.fn()} />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Neuen Termin erstellen" }));
    const date = screen.getByRole("textbox", { name: "Datum" });
    fireEvent.change(date, { target: { value: "14.03.2027" } });
    fireEvent.blur(date);
    fireEvent.click(await screen.findByRole("button", { name: "Diesen verknüpfen" }));
    expect(screen.getByText("Welche Felder im Protokoll stehen")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Verknüpfen" }));
    await waitFor(() => expect(onLinkEvent).toHaveBeenCalledWith(expect.objectContaining({ id: "e-1" }), expect.any(Array)));
  });

  it("zeigt den Hinweis, wenn die eigene Clearance unter der Stufe des Protokolls liegt", async () => {
    mockApi({ classification_default: 1, classification_selectable: [1], protocol_level: 2 });
    render(<ProtocolBlockLinkDialog mode="event" elementId="el-1" agendaTitle="X" onClose={vi.fn()} onLinkEvent={vi.fn()} onCreateEvent={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Neuen Termin erstellen" }));
    expect(await screen.findByText(/Deine Rolle reicht dafür nicht/)).toBeInTheDocument();
  });

  it("bietet beim Wechseln des Termins kein Anlegen an", async () => {
    mockApi();
    render(<ProtocolBlockLinkDialog mode="event" pickOnly elementId="el-1" agendaTitle="X" onClose={vi.fn()} onLinkEvent={vi.fn()} onCreateEvent={vi.fn()} />);
    await screen.findByText("Auftritt am Frühlingsmarkt");
    expect(screen.queryByRole("button", { name: "Neuen Termin erstellen" })).toBeNull();
  });

  it("Payload lässt leere Felder weg", () => {
    const draft = { title: " Probe ", event_date: "2027-01-05", tag: "", start_time: "19:30", end_time: "", location: " ", classification: null };
    expect(newEventReady(draft)).toBe(true);
    expect(newEventPayload(draft)).toEqual({ title: "Probe", event_date: "2027-01-05", start_time: "19:30" });
    expect(newEventReady({ ...draft, event_date: "" })).toBe(false);
  });
});
