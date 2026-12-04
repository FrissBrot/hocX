import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { PERMISSION_KEYS } from "@/lib/permissions.generated";
import type { ProtocolSummary } from "@/types/api";

import { DashboardBoard } from "./dashboard-board";
import type { DashboardData } from "./dashboard-types";

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
const push = vi.hoisted(() => vi.fn());
const confirm = vi.hoisted(() => vi.fn());
const seen = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("@/lib/inbox/inbox-store", () => ({ markInboxSubjectSeen: seen, notifyInboxChanged: vi.fn() }));
// Einrichtungskarte (1.11) hat eigene Tests (components/setup/setup-card.test.tsx)
vi.mock("@/components/setup/setup-card", () => ({ SetupCard: () => <div data-testid="setup-card" /> }));

function kassier(): DashboardData {
  return {
    layout_version: 1,
    focus: "cash",
    foci: ["cash", "meet"],
    customized: false,
    setup_open: false,
    layout: [
      { id: "cash", size: "L" },
      { id: "fines", size: "S" },
      { id: "todos", size: "M" },
      { id: "session", size: "L" },
    ],
    available: [
      { id: "session", sizes: ["M", "L", "XL"], default_size: "L" },
      { id: "todos", sizes: ["S", "M", "L", "XL"], default_size: "M" },
      { id: "cash", sizes: ["M", "L", "XL"], default_size: "L" },
      { id: "fines", sizes: ["S", "M", "L", "XL"], default_size: "M" },
      { id: "tx", sizes: ["S", "M", "L", "XL"], default_size: "M" },
    ],
    quick_actions: ["new_transaction", "new_fine"],
    widgets: {
      cash: {
        state: "normal",
        actions: ["create_transaction"],
        data: { accounts: [{ id: "acc-1", name: "Kasse", currency_label: "CHF", description: "Bargeld", balance: 120.5, provisional_balance: 0, transaction_count: 3, created_at: "2026-01-01T00:00:00Z" }] },
      },
      fines: {
        state: "normal",
        actions: ["collect"],
        data: {
          items: [{ id: "fine-1", participant_name_snapshot: "Sara Keller", fine_type: "late", amount: 10, currency_label: "CHF", protocol_number: "LS-1", protocol_id: "p1", status: "pending" }],
          summary: { totals: [{ currency_label: "CHF", amount: 10, count: 1 }], count: 1, people: 1, own_only: false },
        },
      },
      todos: {
        state: "normal",
        actions: ["complete"],
        data: { items: [{ id: "todo-1", task: "Materialliste", todo_status_code: "open", todo_status_id: 1, resolved_due_date: "2000-01-01", protocol_number: "LS-1", protocol_id: "p1" }], open: 1, overdue: 1 },
      },
      session: {
        state: "normal",
        actions: [],
        data: { sessions: [{ protocol: { id: "p2", title: "Leitersitzung", protocol_number: "LS-2", protocol_date: "2099-12-04", status: "geplant" } as ProtocolSummary, attendance_block_id: null, entries: [{ participant_id: "x", participant_name: "Alex", status: "absent" }] }] },
      },
    },
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  api.mockImplementation((path: string) => Promise.resolve(path === "/api/dashboard" ? kassier() : {}));
  confirm.mockResolvedValue(true);
});

it("zeigt Widgets, Schwerpunkt und Schnellaktionen ohne Berechtigungsschlüssel", () => {
  const { container } = render(<DashboardBoard initialData={kassier()} userName="Anna" />);
  expect(screen.getByRole("heading", { level: 1, name: "Hallo Anna" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Kasse" })).toBeInTheDocument();
  expect(screen.getByRole("tablist", { name: "Schwerpunkt" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Buchung erfassen/ })).toBeInTheDocument();
  // Keine Technik in der Oberfläche (Doc «Keine Technik in der Oberfläche»)
  const text = container.textContent ?? "";
  for (const key of PERMISSION_KEYS) expect(text).not.toContain(key);
  // Ohne Entschuldigen-Recht keine Chips
  expect(screen.queryByRole("button", { name: /Alex/ })).not.toBeInTheDocument();
});

it("erfasst eine Buchung im Widget «Kasse» und lädt die Übersicht neu", async () => {
  render(<DashboardBoard initialData={kassier()} />);
  const form = screen.getByRole("form", { name: "Buchung erfassen" });
  fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
  expect(await within(form).findByRole("alert")).toHaveTextContent("Betrag über 0");
  fireEvent.change(within(form).getByLabelText("Betrag"), { target: { value: "86.40" } });
  fireEvent.change(within(form).getByLabelText("Beschreibung"), { target: { value: "Material" } });
  fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
  await waitFor(() =>
    expect(api).toHaveBeenCalledWith("/api/finance/accounts/acc-1/transactions", expect.objectContaining({ method: "POST", body: expect.stringContaining('"amount":-86.4') })),
  );
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/dashboard"));
});

it("Abhaken und Einkassieren melden die passenden Benachrichtigungen als gelesen", async () => {
  render(<DashboardBoard initialData={kassier()} />);
  fireEvent.click(screen.getByRole("checkbox", { name: "Materialliste erledigt" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/protocol-todos/todo-1", expect.objectContaining({ method: "PATCH" })));
  await waitFor(() => expect(seen).toHaveBeenCalledWith("todo", "todo-1"));
  fireEvent.click(screen.getByRole("button", { name: "Busse von Sara Keller einkassieren" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/fines/fine-1/collect", expect.objectContaining({ method: "POST" })));
  await waitFor(() => expect(seen).toHaveBeenCalledWith("fine", "fine-1"));
});

it("Anpassen per Tastatur: verschieben, ausblenden, hinzufügen und speichern", async () => {
  render(<DashboardBoard initialData={kassier()} />);
  const toggle = screen.getByRole("button", { name: "Anpassen" });
  fireEvent.click(toggle);
  expect(screen.getByRole("button", { name: "Fertig" })).toHaveAttribute("aria-pressed", "true");
  // Nach oben verschieben über den Knopf (Tastatur-Alternative zum Ziehen)
  fireEvent.click(screen.getAllByRole("button", { name: /Meine Pendenzen.*(oben|vorne)/i })[0]);
  fireEvent.click(screen.getByRole("button", { name: "Nächste Sitzung ausblenden" }));
  fireEvent.click(screen.getByRole("button", { name: "Letzte Buchungen hinzufügen" }));
  fireEvent.click(screen.getByRole("button", { name: "Fertig" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/users/me/dashboard", expect.objectContaining({ method: "PUT" })));
  const body = JSON.parse(api.mock.calls.find(([path]) => path === "/api/users/me/dashboard")![1].body);
  expect(body).toEqual({
    focus: "cash",
    reset: false,
    version: 1,
    widgets: [
      { id: "cash", size: "L" },
      { id: "todos", size: "M" },
      { id: "fines", size: "S" },
      { id: "tx", size: "M" },
    ],
  });
});

it("Schwerpunkt wechseln speichert nur den Schwerpunkt", async () => {
  render(<DashboardBoard initialData={kassier()} />);
  fireEvent.click(screen.getByRole("tab", { name: "Sitzungen" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/users/me/dashboard", expect.anything()));
  const body = JSON.parse(api.mock.calls.find(([path]) => path === "/api/users/me/dashboard")![1].body);
  expect(body).toMatchObject({ focus: "meet", widgets: null, reset: false });
});

it("zeigt Fehler und zweiten Faktor je Widget, ohne die anderen zu stören", () => {
  const data = kassier();
  data.widgets.fines = { state: "error", actions: [], data: null };
  data.widgets.cash = { state: "step_up", actions: [], data: null };
  render(<DashboardBoard initialData={data} />);
  expect(screen.getByRole("button", { name: "Erneut laden" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Zweiten Faktor einrichten" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Meine Pendenzen" })).toBeInTheDocument();
});

it("Einrichtungskarte nur, solange das Widget «Organisation» nicht sichtbar ist", () => {
  const { unmount } = render(<DashboardBoard initialData={kassier()} />);
  expect(screen.getByTestId("setup-card")).toBeInTheDocument();
  unmount();

  const data = kassier();
  data.layout = [{ id: "org", size: "M" }, ...data.layout];
  data.widgets.org = { state: "normal", actions: [], data: { setup: { open: true, done: 3, total: 9, mode: "card" }, storage: null, dpa_pending: false } };
  render(<DashboardBoard initialData={data} />);
  expect(screen.queryByTestId("setup-card")).not.toBeInTheDocument();
  // Kartenmodus: Weiter in Einstellungen › Einrichtung, nicht in den Assistenten
  expect(screen.getByRole("link", { name: "Einrichtung fortsetzen" })).toHaveAttribute("href", "/tenant-settings/setup");
});

it("«Einnahmen und Ausgaben» nennt das Geschäftsjahr oder die letzten 12 Monate", () => {
  const months = Array.from({ length: 12 }, (_, index) => ({ month: `2026-${String(index + 1).padStart(2, "0")}`, income: index === 7 ? 100 : 0, expense: 0 }));
  const data = kassier();
  data.layout = [{ id: "chart", size: "L" }];
  data.widgets = {
    chart: { state: "normal", actions: [], data: { currency_label: "CHF", months, basis: "cycle", period_start: "2026-01-01", period_end: "2026-12-31", cycle_name: "Geschäftsjahr", empty: false } },
  };
  const { container, unmount } = render(<DashboardBoard initialData={data} />);
  expect(container.querySelector(".dash-chart-period")?.textContent).toMatch(/^Geschäftsjahr 1\.1\.2026 – 31\.12\.2026$/);
  expect(container.querySelectorAll(".dash-chart-bar-income")).toHaveLength(12);
  unmount();

  data.widgets.chart.data = { currency_label: "CHF", months, basis: "rolling", period_start: "2026-01-01", period_end: "2026-12-03", cycle_name: null, empty: false };
  const second = render(<DashboardBoard initialData={data} />);
  expect(second.container.querySelector(".dash-chart-period")?.textContent).toBe("Letzte 12 Monate");
});

// 1.12.2: fehlte die serverseitig geladene Übersicht, blieb die Seite für immer auf «Wird geladen …»
it("lädt die Übersicht im Browser nach, wenn sie beim Seitenaufbau fehlte", async () => {
  render(<DashboardBoard initialData={null} userName="Anna" />);
  expect(screen.getByText("Wird geladen …")).toBeInTheDocument();
  expect(await screen.findByRole("heading", { name: "Kasse" })).toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/dashboard");
});

it("wiederholt das Nachladen einmal und bietet danach «Erneut laden» an", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    api.mockImplementation(() => Promise.reject(new Error("503")));
    render(<DashboardBoard initialData={null} />);
    await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(2500);
    await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Die Übersicht konnte nicht geladen werden.")).toBeInTheDocument();
    api.mockImplementation((path: string) => Promise.resolve(path === "/api/dashboard" ? kassier() : {}));
    const retry = screen.getByRole("button", { name: "Erneut laden" });
    retry.focus();
    expect(retry).toHaveFocus();
    fireEvent.click(retry);
    expect(await screen.findByRole("heading", { name: "Kasse" })).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

it("Widget «Anwesenheit»: Fehler der Kennzahl zeigt «Erneut laden» statt endlos «Wird geladen …»", async () => {
  const data = kassier();
  data.layout = [{ id: "attend", size: "S" }];
  data.widgets = { attend: { state: "normal", actions: [], data: { year: 2026 } } };
  let calls = 0;
  api.mockImplementation((path: string) => {
    if (path.startsWith("/api/statistics/overview")) {
      calls += 1;
      return calls === 1 ? Promise.reject(new Error("403")) : Promise.resolve({ protocols_total: 0, attendance_over_time: [] });
    }
    return Promise.resolve({});
  });
  const { container } = render(<DashboardBoard initialData={data} />);
  const widget = container.querySelector<HTMLElement>("[data-widget=attend]")!;
  fireEvent.click(await within(widget).findByRole("button", { name: "Erneut laden" }));
  await waitFor(() => expect(calls).toBe(2));
  await waitFor(() => expect(within(widget).queryByText("Wird geladen …")).not.toBeInTheDocument());
});

it("Widget «Anwesenheit» im Zustand «leer» fragt die Statistik nicht ab", () => {
  const data = kassier();
  data.layout = [{ id: "attend", size: "S" }];
  data.widgets = { attend: { state: "empty", actions: [], data: { year: 2026 } } };
  render(<DashboardBoard initialData={data} />);
  expect(api).not.toHaveBeenCalledWith(expect.stringContaining("/api/statistics/overview"));
});
