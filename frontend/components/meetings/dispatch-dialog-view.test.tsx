import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => api(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { DispatchDialog, type DispatchPreview } from "./dispatch-dialog";

function preview(overrides: Partial<DispatchPreview> = {}): DispatchPreview {
  return {
    kind: "protocol",
    title: "Höck Leitungsteam",
    event_date: "2999-03-19",
    confidential: false,
    draft: false,
    recipients: [
      { id: "a", name: "Anna Beispiel", reason: null },
      { id: "b", name: "Beat Beispiel", reason: "mail_off" },
      { id: "d", name: "David Beispiel", reason: "no_email" },
    ],
    agenda: [],
    pdf_available: true,
    pdf_reason: null,
    rsvp_available: false,
    default_subject: "Protokoll Höck Leitungsteam",
    email_enabled: true,
    history: [],
    ...overrides,
  };
}

beforeEach(() => api.mockReset());

async function open(value: DispatchPreview) {
  api.mockResolvedValue(value);
  await act(async () => {
    render(<DispatchDialog kind="protocol" targetId="p-1" open onClose={() => undefined} />);
  });
}

describe("Versand-Dialog: Aufbau wie Mockup Nr. 99", () => {
  it("Protokoll: Wahl «Als PDF anhängen» / «Nur Link», Empfänger mit Suche, Zähler und Gründen", async () => {
    await open(preview({ history: [{ id: "h1", created_at: "2999-03-12T18:04:00+01:00", recipient_count: 14, sent: 13, failed: 1, queued: 0, skipped: 0, pdf: true }] }));
    expect(screen.getByRole("radio", { name: /Als PDF anhängen/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /Nur Link/ })).not.toBeChecked();
    expect(screen.getByText(/Schon am 12\.03\.2999 an 14 Personen gesendet\. Du sendest sie nochmals\./)).toBeInTheDocument();
    expect(screen.getByText("Protokoll gesendet")).toBeInTheDocument();
    expect(screen.getByText("1 fehlgeschlagen")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Empfänger/ }));
    expect(screen.getByText("2 von 3 gewählt")).toBeInTheDocument();
    expect(screen.getByText("App")).toBeInTheDocument();
    expect(screen.getByText("nicht erreichbar")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "David Beispiel" })).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox", { name: "Person suchen" }), { target: { value: "beat" } });
    expect(screen.queryByText("Anna Beispiel")).toBeNull();
    expect(screen.getByText("Beat Beispiel")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "An 2 Personen senden" })).toBeEnabled();
  });

  it("vertraulich: PDF gesperrt, Vorschau ohne Titel", async () => {
    await open(preview({ confidential: true, pdf_available: false, pdf_reason: "confidential" }));
    const pdf = screen.getByRole("radio", { name: /Als PDF anhängen/ });
    expect(pdf).toBeDisabled();
    expect(screen.getByRole("radio", { name: /Nur Link/ })).toBeChecked();
    fireEvent.click(screen.getByRole("tab", { name: "Vorschau" }));
    const pane = screen.getByText("Neue Mitteilung – in hocX ansehen").closest(".dispatch-preview") as HTMLElement;
    expect(within(pane).queryByText(/Höck Leitungsteam/)).toBeNull();
    expect(within(pane).getByText("In hocX ansehen")).toBeInTheDocument();
  });
});
