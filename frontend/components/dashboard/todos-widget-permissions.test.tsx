import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn() }));

import type { DashboardWidget } from "./dashboard-types";
import { TodosWidgetBody } from "./widgets-meetings";

function widget(data: Record<string, unknown>): DashboardWidget {
  return { id: "todos", actions: [], data: { items: [], open: 0, overdue: 0, ...data } } as unknown as DashboardWidget;
}

describe("Widget «Meine Pendenzen» ohne Rechte (1.12.2, A-9)", () => {
  it("sagt ohne meetings.read, dass Protokoll-Pendenzen das Recht brauchen, statt «Gut gemacht»", () => {
    render(<TodosWidgetBody widget={widget({ restricted: true })} />);
    expect(screen.getByText("Pendenzen aus Protokollen siehst du nur mit dem Recht «Sitzungen ansehen».")).toBeTruthy();
    expect(screen.queryByText(/Gut gemacht/)).toBeNull();
  });

  // Nutzerentscheid 1.12.2: eigene Pendenzen ohne Protokoll bleiben sichtbar, der Hinweis steht darüber
  it("zeigt ohne meetings.read die eigenen Pendenzen ohne Protokoll mit Hinweis", () => {
    const todo = { id: "t-1", task: "Eigene Pendenz", todo_status_code: "open", resolved_due_date: null, protocol_id: null, protocol_number: null };
    render(<TodosWidgetBody widget={widget({ restricted: true, items: [todo], open: 1 })} />);
    expect(screen.getByText("Eigene Pendenz")).toBeTruthy();
    expect(screen.getByText(/siehst du nur mit dem Recht «Sitzungen ansehen»/)).toBeTruthy();
  });

  it("erklärt ohne «Entwürfe ansehen», dass Pendenzen nach dem Abschluss erscheinen", () => {
    render(<TodosWidgetBody widget={widget({ drafts_hidden: true })} />);
    expect(screen.getByText(/erscheinen, sobald das Protokoll abgeschlossen ist/)).toBeTruthy();
  });

  it("bleibt mit allen Rechten beim bisherigen Leerzustand", () => {
    render(<TodosWidgetBody widget={widget({ drafts_hidden: false })} />);
    // Leerzustand im Widget-Design 1.13 (Symbol, Titel, Hinweis)
    expect(screen.getByText("Keine offenen Pendenzen")).toBeTruthy();
  });
});
