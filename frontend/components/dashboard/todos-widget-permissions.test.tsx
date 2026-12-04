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
  it("sagt ohne meetings.read, dass das Recht fehlt, statt «Gut gemacht»", () => {
    render(<TodosWidgetBody widget={widget({ restricted: true })} />);
    expect(screen.getByText("Pendenzen sieht nur, wer das Recht «Sitzungen ansehen» hat.")).toBeTruthy();
    expect(screen.queryByText(/Gut gemacht/)).toBeNull();
  });

  it("erklärt ohne «Entwürfe ansehen», dass Pendenzen nach dem Abschluss erscheinen", () => {
    render(<TodosWidgetBody widget={widget({ drafts_hidden: true })} />);
    expect(screen.getByText(/erscheinen, sobald das Protokoll abgeschlossen ist/)).toBeTruthy();
  });

  it("bleibt mit allen Rechten beim bisherigen Leerzustand", () => {
    render(<TodosWidgetBody widget={widget({ drafts_hidden: false })} />);
    expect(screen.getByText("Keine offenen Pendenzen. Gut gemacht.")).toBeTruthy();
  });
});
