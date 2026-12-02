import { render, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import type { TodoFineEvaluation, TodoFinePreview } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: unknown) => api(url, init) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { TodoFinePreviewCard } from "./todo-fine-preview-card";
import { TodoFineSection } from "./todo-fine-section";

const rate = { base_amount: 5, interval_amount: 2, interval_days: 2 };
const step = (day: string, days_late: number, amount: number, extra: Partial<TodoFinePreview["steps"][number]> = {}) =>
  ({ day, days_late, amount, past: false, next: false, ...extra });

const upcoming: TodoFinePreview = {
  state: "upcoming", kind: "rule", day: "2027-07-05", days_late: 1, amount: 5, people: 1,
  participant_name: "Noé Gamma", tariff_name: null, rate,
  steps: [step("2027-07-05", 1, 5), step("2027-07-06", 2, 7), step("2027-07-08", 4, 9), step("2027-07-10", 6, 11)],
};

const running: TodoFinePreview = {
  ...upcoming, state: "running", day: "2027-07-09", days_late: 5, amount: 9, tariff_name: "Standardtarif",
  steps: [
    step("2027-07-05", 1, 5, { past: true }), step("2027-07-06", 2, 7, { past: true }), step("2027-07-08", 4, 9, { past: true }),
    step("2027-07-10", 6, 11, { next: true }), step("2027-07-12", 8, 13),
  ],
};

const frozen: TodoFinePreview = { ...upcoming, state: "frozen", day: "2027-07-07", days_late: 3, amount: 7, rate: null, steps: [] };

beforeEach(() => vi.clearAllMocks());

it("shows the first fine, the steps as an ordered list and the rule while not late yet", () => {
  render(<TodoFinePreviewCard preview={upcoming} currency="CHF" />);
  const card = screen.getByRole("region", { name: "Bussen-Vorschau" });
  expect(within(card).getByText("Noch nicht verspätet")).toBeInTheDocument();
  expect(within(card).getByText(/^Erste Busse am .*2027/)).toBeInTheDocument();
  expect(within(card).getByText("Noé Gamma · Standardtarif, falls noch offen")).toBeInTheDocument();
  const list = within(card).getByRole("list", { name: "Busse je Erledigungstag" });
  expect(list.tagName).toBe("OL");
  const items = within(list).getAllByRole("listitem");
  expect(items).toHaveLength(4);
  expect(items[1]).toHaveTextContent(/2 Tage.*CHF 7\.00/);
  expect(card).toHaveTextContent("Regel: CHF 5.00, dann + 2.00 je 2 Tage. Steigt weiter, bis die Pendenz erledigt ist.");
});

it("marks past steps and the next step while running, also for screen readers", () => {
  render(<TodoFinePreviewCard preview={running} currency="CHF" />);
  const card = screen.getByRole("region", { name: "Bussen-Vorschau" });
  expect(within(card).getByText("Läuft · 5 Tage")).toBeInTheDocument();
  expect(within(card).getByText(/^Stand heute, /)).toBeInTheDocument();
  const items = within(card).getAllByRole("listitem");
  expect(items.filter((item) => item.textContent?.includes("erreicht"))).toHaveLength(3);
  const next = items.find((item) => item.getAttribute("aria-current") === "step");
  expect(next).toHaveTextContent(/nächste.*6 Tage.*CHF 11\.00/);
  expect(card).toHaveTextContent("Beim Erledigen wird der Betrag eingefroren.");
});

it("shows the frozen amount without steps", () => {
  render(<TodoFinePreviewCard preview={frozen} currency="CHF" />);
  const card = screen.getByRole("region", { name: "Bussen-Vorschau" });
  expect(within(card).getByText("Eingefroren")).toBeInTheDocument();
  expect(within(card).getByText("Erledigt am 07.07.2027, 3 Tage zu spät")).toBeInTheDocument();
  expect(within(card).getByText("CHF 7.00")).toBeInTheDocument();
  expect(within(card).queryByRole("list")).toBeNull();
  expect(card).toHaveTextContent("Bleibt bestehen, auch beim Wiedereröffnen oder Verschieben. Ändern kann nur, wer Finanzen verwaltet.");
});

it("keeps a fixed amount simple and counts several people", () => {
  render(<TodoFinePreviewCard preview={{ ...upcoming, kind: "fixed", participant_name: null, people: 2, rate: null, steps: [], amount: 40 }} currency="CHF" />);
  const card = screen.getByRole("region", { name: "Bussen-Vorschau" });
  expect(within(card).getByText("2 Personen, falls noch offen")).toBeInTheDocument();
  expect(within(card).queryByRole("list")).toBeNull();
  expect(card).toHaveTextContent("Fester Betrag, fällt einmal an, wenn die Pendenz zu spät erledigt wird.");
});

it("replaces «Nicht verspätet.» in the todo dialog with the card", async () => {
  const evaluation: TodoFineEvaluation = {
    state: "on_time", fine_mode: "auto", fine_rule_id: null, fine_fixed_amount: null, fine_split_mode: null, rule_id: null, rule_name: null,
    matching_rules: [], due_date: "2027-07-04", days_late: 0, running: false, frozen: false, split_mode: null, lines: [], total: 0,
    can_manage: false, currency: "CHF", fine_preview: upcoming,
  };
  api.mockResolvedValue(evaluation);
  render(<TodoFineSection todoId="todo-1" readOnly />);
  expect(await screen.findByRole("region", { name: "Bussen-Vorschau" })).toBeInTheDocument();
  expect(screen.queryByText("Nicht verspätet.")).toBeNull();
});

it("keeps today's text when there is no preview", async () => {
  api.mockResolvedValue({
    state: "on_time", fine_mode: "auto", fine_rule_id: null, fine_fixed_amount: null, fine_split_mode: null, rule_id: null, rule_name: null,
    matching_rules: [], due_date: "2027-07-04", days_late: 0, running: false, frozen: false, split_mode: null, lines: [], total: 0,
    can_manage: false, currency: "CHF", fine_preview: null,
  } satisfies TodoFineEvaluation);
  render(<TodoFineSection todoId="todo-1" readOnly />);
  expect(await screen.findByText("Nicht verspätet.")).toBeInTheDocument();
  expect(screen.queryByRole("region")).toBeNull();
});
