import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { AdminTenantSummary } from "@/types/api";
import { TenantSubscriptionFacts } from "./tenant-subscription-facts";

const BASE = {
  id: "t1", name: "Verein X", plan_code: "verein_plus", plan_name: "Verein Plus", billing_cycle: "yearly", discount_percent: 0,
  billing_start_date: "2025-04-01", contract_ends_on: null, assigned_storage_packages: [], identity_verified_at: null, billing_note: null,
} as unknown as AdminTenantSummary;

function fact(label: string): HTMLElement {
  return screen.getByText(label).parentElement as HTMLElement;
}

describe("TenantSubscriptionFacts", () => {
  it("zeigt Plan, Abo-Start und sinnvolle Texte für fehlende Angaben", () => {
    render(<TenantSubscriptionFacts tenant={BASE} />);
    expect(fact("Plan")).toHaveTextContent("Verein Plus · jährlich");
    expect(fact("Abo-Start")).toHaveTextContent("01.04.2025");
    expect(fact("Vertragsende")).toHaveTextContent("unbefristet");
    expect(fact("Zusatzpakete")).toHaveTextContent("keine");
    expect(screen.getByText("Nicht verifiziert")).toHaveClass("badge-neutral");
    // Rabatt und Notiz erscheinen nur, wenn gesetzt.
    expect(screen.queryByText("Rabatt")).not.toBeInTheDocument();
    expect(screen.queryByText("Interne Notiz")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Abo ändern" })).toHaveAttribute("href", "/admin/tenants/t1/subscription");
  });

  it("zeigt Rabatt, Pakete, Vertragsende, Verifizierung und Notiz", () => {
    render(
      <TenantSubscriptionFacts
        tenant={{
          ...BASE,
          discount_percent: 20,
          contract_ends_on: "2026-12-31",
          assigned_storage_packages: [{ package_code: "p25", name: "Speicher +25 GB", bytes: 1, quantity: 2, total_bytes: 2 }],
          identity_verified_at: "2025-05-14T09:00:00Z",
          billing_note: "Rabatt bis 2027",
        }}
      />,
    );
    expect(fact("Rabatt")).toHaveTextContent("20 %");
    expect(fact("Vertragsende")).toHaveTextContent("31.12.2026");
    expect(fact("Zusatzpakete")).toHaveTextContent("Speicher +25 GB × 2");
    expect(screen.getByText("Verifiziert seit 14.05.2025")).toHaveClass("badge-success");
    expect(fact("Interne Notiz")).toHaveTextContent("Rabatt bis 2027");
  });

  it("nennt einen fehlenden Plan beim Namen", () => {
    render(<TenantSubscriptionFacts tenant={{ ...BASE, plan_code: null, plan_name: null, billing_start_date: null }} />);
    expect(fact("Plan")).toHaveTextContent("Kein Plan zugewiesen");
    expect(fact("Abo-Start")).toHaveTextContent("nicht festgelegt");
  });
});
