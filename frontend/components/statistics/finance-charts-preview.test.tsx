import { fireEvent, render, screen } from "@testing-library/react";
import { useTranslations } from "next-intl";
import { expect, it } from "vitest";
import type { FinanceCharts } from "@/types/api";

import { FinanceChartsPreview } from "./finance-charts-preview";

// Finanz-Diagramme (FD-Feinschliff 1.18, Mockup Nr. 50): aufklappbare Wertetabelle und die
// «Auffälligkeiten»-Markierung. Nur Darstellung auf den vorhandenen Aggregat-Daten.
function Harness({ data }: { data: FinanceCharts }) {
  const t = useTranslations("statistics");
  return <FinanceChartsPreview data={data} t={t} locale="de" />;
}

// Nur der Jahresvergleich trägt Werte, damit genau eine Wertetabelle erscheint.
const data: FinanceCharts = {
  currency: "CHF",
  consolidated: false,
  book_id: null,
  book_name: null,
  books: [],
  group_year: {
    current_label: "2026",
    prior_label: "2025",
    income: [],
    expense: [
      { name: "Material", number: null, current_rappen: 142000, prior_rappen: 125000 }, // +13.6 % – ruhig
      { name: "Übrige", number: null, current_rappen: 21000, prior_rappen: 9500 }, // +121 % – auffällig
    ],
  },
  month_trend: [],
  projection: null,
  open_items: [],
  account_balances: [],
  groups: [],
  group_id: null,
  period: "full",
};

it("zeigt die Werte erst nach dem Aufklappen der Tabelle", () => {
  render(<Harness data={data} />);
  expect(screen.queryByText("Übrige")).toBeNull();

  const toggle = screen.getByRole("button", { name: /Werte als Tabelle/ });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(toggle);

  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("Material")).toBeInTheDocument();
  expect(screen.getByText("Übrige")).toBeInTheDocument();
});

it("markiert nur eine deutliche Veränderung als auffällig", () => {
  render(<Harness data={data} />);
  fireEvent.click(screen.getByRole("button", { name: /Werte als Tabelle/ }));

  // +121 % wird markiert, +13.6 % nicht
  expect(screen.getAllByText("▲ deutlich gestiegen")).toHaveLength(1);
  expect(screen.queryByText("▼ deutlich gesunken")).toBeNull();
});
