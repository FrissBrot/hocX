import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.fn();
const showToastMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
  ApiError: class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  },
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import { ApiError } from "@/lib/api/client";
import { localIsoDate } from "@/lib/documents/todo-export-filter";
import type { TemplateSummary } from "@/types/api";
import { ProtocolCreateDialog } from "./protocol-create-dialog";

function tpl(id: string, name: string, patterns = true): TemplateSummary {
  return {
    id, name, version: 1, status: "active",
    protocol_number_pattern: patterns ? "[yyyy]/[n]" : null,
    title_pattern: patterns ? "[n]. {name} vom [dd.mm.yyyy]" : null,
  } as TemplateSummary;
}

type Answers = { suggestion?: unknown; preview?: unknown; create?: () => unknown };

function answer({ suggestion, preview, create }: Answers = {}) {
  fetchMock.mockImplementation((path: string) => {
    if (path.startsWith("/api/protocols/create-suggestion")) return Promise.resolve(suggestion ?? { next_session_date: null, source_protocol_date: null });
    if (path.startsWith("/api/protocols/preview")) return Promise.resolve(preview ?? { protocol_number: "2027/1", title: "1. Vorstandssitzung vom 10.01.2027", existing_protocol_id: null });
    if (path === "/api/protocols/from-template") return create ? Promise.resolve().then(create) : Promise.resolve({ id: "new-1" });
    return Promise.resolve(undefined);
  });
}

const three = [tpl("t-1", "Vorstandssitzung"), tpl("t-2", "Leitungssitzung"), tpl("t-3", "Generalversammlung")];

describe("ProtocolCreateDialog (1.17)", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    showToastMock.mockReset();
  });

  it("zeigt bis 4 Vorlagen als Karten und wechselt per Pfeiltaste", async () => {
    answer();
    render(<ProtocolCreateDialog templates={three} preferredTemplateId="t-1" onClose={() => undefined} onCreated={() => undefined} />);
    const first = screen.getByRole("radio", { name: /Vorstandssitzung/ });
    expect(first.getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("zuletzt verwendet")).toBeTruthy();
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowDown" });
    expect(screen.getByRole("radio", { name: /Leitungssitzung/ }).getAttribute("aria-checked")).toBe("true");
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/protocols/template-preference", expect.objectContaining({ method: "PUT" })));
  });

  it("zeigt ab 5 Vorlagen eine Liste mit Suche", () => {
    answer();
    const many = [...three, tpl("t-4", "Sitzung Lagerteam"), tpl("t-5", "Elternabend")];
    render(<ProtocolCreateDialog templates={many} preferredTemplateId="t-1" onClose={() => undefined} onCreated={() => undefined} />);
    expect(screen.getByText("Zuletzt verwendet")).toBeTruthy();
    expect(screen.getByText("Alle Vorlagen · 5")).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText("Vorlage suchen"), { target: { value: "sitz" } });
    expect(screen.getByText("3 Treffer")).toBeTruthy();
    expect(screen.queryByRole("radio", { name: /Elternabend/ })).toBeNull();
  });

  it("schlägt die nächste Sitzung aus der Vorlage vor und zeigt die Vorschau", async () => {
    answer({ suggestion: { next_session_date: "2027-01-10", source_protocol_date: "2026-11-01" } });
    render(<ProtocolCreateDialog templates={three} preferredTemplateId="t-1" onClose={() => undefined} onCreated={() => undefined} />);
    expect(await screen.findByDisplayValue("10.01.2027")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Nächste Sitzung/ }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("Eingetragen im Protokoll vom 01.11.2026 unter «Nächste Sitzung».")).toBeTruthy();
    expect(await screen.findByText("Nr. 2027/1")).toBeTruthy();
    expect(screen.getByText("1. Vorstandssitzung vom 10.01.2027")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Heute" }));
    expect(screen.getByDisplayValue(localIsoDate().split("-").reverse().join("."))).toBeTruthy();
    expect(screen.queryByText(/Eingetragen im Protokoll/)).toBeNull();
  });

  it("warnt bei einem Protokoll am selben Datum und sperrt das Erstellen", async () => {
    answer({ preview: { protocol_number: "2027/1", title: "x", existing_protocol_id: "p-9" } });
    render(<ProtocolCreateDialog templates={three} preferredTemplateId="t-1" onClose={() => undefined} onCreated={() => undefined} />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("gibt es schon ein Protokoll dieser Vorlage");
    expect(screen.getByRole("link", { name: "Öffnen" }).getAttribute("href")).toBe("/protocols/p-9");
    expect((screen.getByRole("button", { name: "Protokoll erstellen" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("Vorlage ohne Muster: Hinweis, Felder und vergebene Nummer am Feld", async () => {
    const created = vi.fn();
    answer({ create: () => { throw new ApiError("Protocol number already exists", "http", 400); } });
    render(<ProtocolCreateDialog templates={[tpl("t-9", "Ohne Muster", false)]} onClose={() => undefined} onCreated={created} />);
    expect(screen.getByText("Diese Vorlage vergibt Nummer und Titel nicht automatisch – trage sie unten ein.")).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText("Protokollnummer"), { target: { value: "P-1" } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/api/protocols/preview"), expect.anything()));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Protokoll erstellen" }));
    });
    expect(await screen.findByText("Diese Nummer ist schon vergeben. Wähle eine andere.")).toBeTruthy();
    expect(screen.getByPlaceholderText("Protokollnummer").getAttribute("aria-invalid")).toBe("true");
    expect(created).not.toHaveBeenCalled();
    const body = JSON.parse(fetchMock.mock.calls.find(([path]) => path === "/api/protocols/from-template")![1].body);
    expect(body).toMatchObject({ template_id: "t-9", protocol_number: "P-1", event_id: null });
  });

  it("legt das Protokoll an und meldet die ID", async () => {
    const created = vi.fn();
    answer();
    render(<ProtocolCreateDialog templates={three} preferredTemplateId="t-1" onClose={() => undefined} onCreated={created} />);
    await screen.findByText("Nr. 2027/1");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Protokoll erstellen" }));
    });
    await waitFor(() => expect(created).toHaveBeenCalledWith("new-1"));
  });
});
