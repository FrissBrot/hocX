import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";
import type { CloseCheckFinding, CloseCheckResult } from "@/lib/close-check/api";
import { CloseCheckDialogSection } from "./close-check-section";

const api = vi.hoisted(() => ({ browserApiFetch: vi.fn(), toast: vi.fn(), prefs: { rules: [] as string[] } }));
vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()), browserApiFetch: api.browserApiFetch }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => api.toast }));
vi.mock("@/lib/ui-preferences", () => ({
  loadUiPreference: async () => ({ rules: api.prefs.rules }),
  saveUiPreference: async (_key: string, value: { rules: string[] }) => { api.prefs.rules = value.rules; },
}));

function finding(rule: string, extra: Partial<CloseCheckFinding> = {}): CloseCheckFinding {
  return {
    key: `${rule}:x1`, rule, group: "incomplete", level: "notice", presentation: "normal", block_id: "b1", element_id: "e1", object_ref: null,
    excerpt: "Lieferantenofferten einholen", reason: { code: rule, params: {} }, action: { type: "open_todo", prefill: {} }, confidence: 0.98,
    source: "local", content_hash: "a".repeat(32), ...extra,
  };
}

function result(findings: CloseCheckFinding[], extra: Partial<CloseCheckResult> = {}): CloseCheckResult {
  return {
    protocol_id: "p1", checked_at: "2026-12-15T16:42:00+01:00", findings, decided: [], ignored_count: 0,
    counts: {
      incomplete: findings.filter((item) => item.group === "incomplete").length,
      suggestion: findings.filter((item) => item.group === "suggestion").length,
    },
    ...extra,
  };
}

const todoNoDue = finding("todo_no_due");
const attendance = finding("attendance_missing", { key: "attendance_missing:b2", block_id: "b2", element_id: "e2", excerpt: "Anwesenheit" });
const textEvent = finding("text_event", {
  key: "text_event:b3", group: "suggestion", block_id: "b3", element_id: "e3", excerpt: "… Helferessen am 23.01.2027 um 18:30 …",
  action: { type: "create_event", prefill: { event_date: "2027-01-23", start_time: "18:30", title: "Helferessen" } },
});
const textTodo = finding("text_todo", {
  key: "text_todo:b4", group: "suggestion", block_id: "b4", element_id: "e3", excerpt: "Sarah klärt bis Ende Januar die Turnhalle",
  action: { type: "create_todo", prefill: { task: "Turnhalle klären", assignee_id: "person-1", assignee_name: "Sarah Meier", due_date: "2027-01-31" } },
});

function mockApi(first: CloseCheckResult | ApiError, extra: (path: string, init?: RequestInit) => unknown = () => undefined) {
  let current = first;
  api.browserApiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
    const handled = extra(path, init);
    if (handled !== undefined) return handled;
    if (path.endsWith("/close-check") && init?.method === "POST") {
      if (current instanceof Error) throw current;
      return current;
    }
    if (path.endsWith("/decisions") && init?.method === "POST") return { key: "k", decision: "ok" };
    return undefined;
  });
  return { set: (value: CloseCheckResult) => { current = value; } };
}

function setup(host: Partial<Parameters<typeof CloseCheckDialogSection>[0]["host"]> = {}) {
  const props = { onJump: vi.fn(), onChanged: vi.fn(), ...host };
  render(<CloseCheckDialogSection protocolId="p1" active host={props} />);
  return props;
}

beforeEach(() => {
  api.browserApiFetch.mockReset();
  api.toast.mockReset();
  api.prefs.rules = [];
});

describe("Abschluss-Check im Dialog «Protokoll abschliessen»", () => {
  it("zeigt zuerst eine ruhige, zugeklappte Zeile und öffnet die Karten erst auf Wunsch", async () => {
    mockApi(result([todoNoDue, attendance, textEvent]));
    setup();
    const row = await screen.findByRole("button", { name: /3 Hinweise/ });
    expect(row.getAttribute("aria-expanded")).toBe("false");
    expect(row.textContent).toContain("2 unvollständig · 1 Vorschlag");
    expect(screen.queryByText("Pendenz ohne Frist")).toBeNull();

    fireEvent.click(row);
    expect(row.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Nur Empfehlungen – das Abschliessen geht trotzdem.")).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Unvollständig/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Vorschläge/ })).toBeTruthy();
    expect(screen.getByText("Ohne Frist erinnert hocX niemanden daran.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Als Termin anlegen" })).toBeTruthy();
  });

  it("zeigt höchstens fünf Karten und den Rest hinter «weitere anzeigen»", async () => {
    const many = Array.from({ length: 7 }, (_, index) => finding("agenda_empty", { key: `agenda_empty:e${index}`, excerpt: `Punkt ${index}` }));
    mockApi(result(many));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /7 Hinweise/ }));
    expect(screen.getAllByRole("button", { name: "Ignorieren" })).toHaveLength(5);
    fireEvent.click(screen.getByRole("button", { name: "weitere 2 anzeigen" }));
    expect(screen.getAllByRole("button", { name: "Ignorieren" })).toHaveLength(7);
  });

  it("ignoriert mit Rückgängig: Zeile «n ignoriert» mit Rückgängig, danach kommt der Hinweis zurück", async () => {
    const mock = mockApi(result([todoNoDue, attendance]));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /2 Hinweise/ }));
    const card = screen.getByText("Pendenz ohne Frist").closest("li") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "Ignorieren" }));

    await screen.findByRole("button", { name: /1 ignoriert/ });
    const body = JSON.parse(api.browserApiFetch.mock.calls.find(([path, init]) => String(path).endsWith("/decisions") && init?.method === "POST")?.[1].body);
    expect(body).toEqual({ key: todoNoDue.key, content_hash: todoNoDue.content_hash, decision: "ignored" });
    expect(screen.queryByText("Pendenz ohne Frist")).toBeNull();
    // Toast bietet Rückgängig an
    expect(api.toast).toHaveBeenCalledWith("Hinweis ignoriert.", "info", expect.objectContaining({ action: expect.objectContaining({ label: "Rückgängig" }) }));

    mock.set(result([todoNoDue, attendance]));
    fireEvent.click(screen.getByRole("button", { name: /1 ignoriert/ }));
    expect(screen.getByText("Ein ignorierter Hinweis kommt nur wieder, wenn sich die Stelle deutlich ändert.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Rückgängig" }));
    await waitFor(() => expect(screen.getByText("Pendenz ohne Frist")).toBeTruthy());
    expect(api.browserApiFetch.mock.calls.some(([path, init]) => String(path).includes("/decisions/") && init?.method === "DELETE")).toBe(true);
  });

  it("legt eine Pendenz direkt aus der Karte an (ohne zweiten Dialog) und vermerkt sie als übernommen", async () => {
    const calls: string[] = [];
    mockApi(result([textTodo]), (path, init) => {
      calls.push(`${init?.method ?? "GET"} ${path}`);
      if (path.endsWith("/quick-todos")) return { todo_id: "t1", block_id: "b9", element_id: "e3" };
      if (path === "/api/protocol-todos/t1") return {};
      return undefined;
    });
    const host = setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    expect(screen.getByText("Sarah Meier")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Als Pendenz anlegen" }));

    await waitFor(() => expect(host.onChanged).toHaveBeenCalled());
    expect(calls).toEqual([
      "POST /api/protocols/p1/close-check",
      "POST /api/protocols/p1/close-check/decisions",
      "POST /api/protocols/p1/quick-todos",
      "PATCH /api/protocol-todos/t1",
    ]);
    const decision = JSON.parse(api.browserApiFetch.mock.calls.find(([path]) => String(path).endsWith("/decisions"))?.[1].body);
    expect(decision.decision).toBe("accepted");
    const patch = JSON.parse(api.browserApiFetch.mock.calls.find(([path]) => path === "/api/protocol-todos/t1")?.[1].body);
    expect(patch).toEqual({ assigned_participant_ids: ["person-1"], due_date: "2027-01-31" });
    expect(api.toast).toHaveBeenCalledWith("Pendenz angelegt.", "success");
    expect(screen.queryByText("Pendenz im Text")).toBeNull();
  });

  it("legt einen Termin im selben Traktandum an und bietet Rückgängig an; scheitert das Anlegen, wird der Vermerk zurückgenommen", async () => {
    let fail = false;
    mockApi(result([textEvent]), (path, init) => {
      if (path === "/api/protocol-elements/e3/blocks") {
        if (fail) throw new Error("boom");
        return { id: "blk1", created_event: { id: "ev1" } };
      }
      if (init?.method === "DELETE") return null;
      return undefined;
    });
    const host = setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    fail = true;
    fireEvent.click(screen.getByRole("button", { name: "Als Termin anlegen" }));
    await waitFor(() => expect(api.toast).toHaveBeenCalledWith("boom", "error"));
    expect(api.browserApiFetch.mock.calls.some(([path, init]) => String(path).includes("/decisions/") && init?.method === "DELETE")).toBe(true);
    expect(screen.getByText("Termin im Text")).toBeTruthy();

    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Als Termin anlegen" }));
    await waitFor(() => expect(host.onChanged).toHaveBeenCalled());
    const create = api.browserApiFetch.mock.calls.find(([path]) => path === "/api/protocol-elements/e3/blocks");
    expect(JSON.parse(create?.[1].body)).toEqual({ element_type: "event_link", new_event: { title: "Helferessen", event_date: "2027-01-23", start_time: "18:30" } });
    expect(api.toast).toHaveBeenCalledWith("Termin «Helferessen» am 23.01.2027 angelegt.", "success", expect.objectContaining({ action: expect.objectContaining({ label: "Rückgängig" }) }));
  });

  it("springt zur Stelle", async () => {
    mockApi(result([attendance]));
    const host = setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    fireEvent.click(screen.getByRole("button", { name: "Zur Stelle springen" }));
    expect(host.onJump).toHaveBeenCalledWith(expect.objectContaining({ key: attendance.key }));
  });

  it("schaltet eine Art nur für die Person aus und bietet «Wieder einschalten» an", async () => {
    mockApi(result([todoNoDue]));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    fireEvent.click(screen.getByRole("button", { name: /Weitere Aktionen zu «Pendenz ohne Frist»/ }));
    expect(screen.getByText("Gilt nur für dich, in allen Protokollen.")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByRole("menuitem", { name: "Diese Art nicht mehr vorschlagen" })); });
    await waitFor(() => expect(api.prefs.rules).toEqual(["todo_no_due"]));
  });

  it("zeigt «Nichts aufgefallen», ohne Recht nichts und bei Fehler eine stille Zeile ohne Sperre", async () => {
    mockApi(result([]));
    const { unmount } = render(<CloseCheckDialogSection protocolId="p1" active host={{}} />);
    expect(await screen.findByText("Nichts aufgefallen")).toBeTruthy();
    unmount();

    mockApi(new ApiError("forbidden", "auth", 403));
    const second = render(<CloseCheckDialogSection protocolId="p1" active host={{}} />);
    await waitFor(() => expect(api.browserApiFetch).toHaveBeenCalled());
    await waitFor(() => expect(second.container.textContent).toBe(""));
    second.unmount();

    mockApi(new ApiError("down", "backend", 500));
    render(<CloseCheckDialogSection protocolId="p1" active host={{}} />);
    expect(await screen.findByText("Die Prüfung ist gerade nicht möglich.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Nochmals prüfen" })).toBeTruthy();
  });

  it("zeigt leise Hinweise ohne Markierung und lässt «Kontaktdaten» unter «Unvollständig»", async () => {
    const contacts = finding("contacts_in_text", {
      key: "contacts_in_text:b5", group: "incomplete", action: { type: "raise_classification", prefill: { classification: 2, kinds: ["phone"] } },
      reason: { code: "contacts_in_text", params: { kinds: ["phone"] } },
    });
    mockApi(result([contacts]));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    expect(screen.getByRole("heading", { name: /Unvollständig/ })).toBeTruthy();
    expect(screen.getByText(/Kontaktdaten \(Telefonnummer\)/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Protokoll vertraulich machen" })).toBeTruthy();
  });

  it("zeigt KI-Marken nur, wenn die Antwort sie liefert (D3), nie einen toten Knopf", async () => {
    mockApi(result([todoNoDue]));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    expect(screen.queryByText(/KI/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Genauer prüfen/ })).toBeNull();
    // Ohne KI-Stufe (kein ai-Feld) erscheint auch die Bestätigung «Vertrauliche Blöcke mitprüfen?» nicht.
    expect(screen.queryByRole("region", { name: "Auch vertrauliche Blöcke prüfen?" })).toBeNull();
  });

  it("fragt «Auch vertrauliche Blöcke prüfen?» und prüft auf Wunsch anonymisiert mit (Nr. 23)", async () => {
    const mock = mockApi(result([todoNoDue], { ai: { confidential_blocks: 2, can_include_confidential: true } }));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    const card = screen.getByRole("region", { name: "Auch vertrauliche Blöcke prüfen?" });
    expect(within(card).getByText(/2 Blöcke sind vertraulich und wurden nicht an die KI geschickt/)).toBeTruthy();
    expect(within(card).getByText(/zählt wie 2 Fragen/)).toBeTruthy();

    // Bestätigt je Prüfung: erst nach dem Klick geht der Lauf mit include_confidential hinaus.
    mock.set(result([todoNoDue], { ai: { confidential_blocks: 2, confidential_included: true } }));
    fireEvent.click(within(card).getByRole("button", { name: "Mit vertraulichen Blöcken prüfen" }));
    await screen.findByText("Geprüft inkl. 2 vertraulicher Blöcke");
    expect(screen.queryByRole("region", { name: "Auch vertrauliche Blöcke prüfen?" })).toBeNull();
    const withConfidential = api.browserApiFetch.mock.calls.find(
      ([path, init]) => String(path).endsWith("/close-check") && init?.method === "POST" && init?.body,
    );
    expect(JSON.parse(withConfidential?.[1].body)).toEqual({ include_confidential: true });
  });

  it("blendet die Bestätigung auf «Nicht prüfen» aus und zeigt sie ohne Recht nie (Nr. 23)", async () => {
    mockApi(result([todoNoDue], { ai: { confidential_blocks: 3, can_include_confidential: true } }));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    fireEvent.click(screen.getByRole("button", { name: "Nicht prüfen" }));
    expect(screen.queryByRole("region", { name: "Auch vertrauliche Blöcke prüfen?" })).toBeNull();

    mockApi(result([todoNoDue], { ai: { confidential_blocks: 3, can_include_confidential: false } }));
    const noRight = render(<CloseCheckDialogSection protocolId="p2" active host={{}} />);
    fireEvent.click(await noRight.findByRole("button", { name: /1 Hinweis/ }));
    expect(noRight.queryByRole("region", { name: "Auch vertrauliche Blöcke prüfen?" })).toBeNull();
  });

  it("verlangt die Bestätigung bei einer neuen Prüfung wieder (je Prüfung, nie dauerhaft) (Nr. 23)", async () => {
    const mock = mockApi(result([todoNoDue], { ai: { confidential_blocks: 2, can_include_confidential: true } }));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /1 Hinweis/ }));
    const regionName = { name: "Auch vertrauliche Blöcke prüfen?" };
    fireEvent.click(screen.getByRole("button", { name: "Nicht prüfen" }));
    expect(screen.queryByRole("region", regionName)).toBeNull();

    // Ignorieren + Rückgängig löst eine neue Prüfung aus (refresh); danach fragt die Karte wieder nach.
    const card = screen.getByText("Pendenz ohne Frist").closest("li") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "Ignorieren" }));
    mock.set(result([todoNoDue], { ai: { confidential_blocks: 2, can_include_confidential: true } }));
    fireEvent.click(await screen.findByRole("button", { name: /1 ignoriert/ }));
    fireEvent.click(screen.getByRole("button", { name: "Rückgängig" }));
    await waitFor(() => expect(screen.getByRole("region", regionName)).toBeTruthy());
  });
});
