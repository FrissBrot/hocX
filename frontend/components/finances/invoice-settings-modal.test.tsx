import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { InvoiceSettings } from "@/types/api";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...a: unknown[]) => fetchMock(...a) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { InvoiceSettingsModal } from "./invoice-settings-modal";

function settings(settled: string | null): InvoiceSettings {
  return {
    qr_iban: "CH4431999123000889012", qr_iban_type: "qr_iban", invoice_prefix: null, payment_terms_days: 30, reminder_after_days: [],
    vat: {
      enabled: true, vat_number: "CHE-116.281.710 MWST", vat_account_id: null, rounding_rappen: 1,
      rates: [{ code: "normal", label: "Normalsatz", rate_bp: 810, valid_from: "2024-01-01" }],
      current_rates: [], suggestions: [], settled_until: settled,
    },
  };
}

function renderModal(settled: string | null) {
  fetchMock.mockImplementation(async (url: unknown, init?: { method?: string; body?: string }) => {
    if (String(url).includes("ledger-accounts")) return { accounts: [] };
    if (init?.method === "PUT") return settings(JSON.parse(init.body ?? "{}").vat.settled_until);
    return settings(settled);
  });
  render(<InvoiceSettingsModal bk={(p) => p} open canWrite onClose={vi.fn()} />);
}

function putBody() {
  const call = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT");
  return JSON.parse(call?.[1]?.body ?? "{}");
}

beforeEach(() => fetchMock.mockReset());

describe("InvoiceSettingsModal – MWST abgerechnet bis (1.19, 2230)", () => {
  it("zeigt das Datum und sendet es unverändert mit", async () => {
    renderModal("2026-03-31");
    const field = await screen.findByLabelText("MWST abgerechnet bis");
    expect(field).toHaveValue("31.03.2026");
    expect(screen.queryByText(/Du lockerst die Sperre/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(putBody().vat.settled_until).toBe("2026-03-31"));
  });

  it("nennt beim Lockern auf ein früheres Datum den wieder offenen Zeitraum (Design Nr. 126)", async () => {
    renderModal("2026-12-31");
    const field = await screen.findByLabelText("MWST abgerechnet bis");
    fireEvent.change(field, { target: { value: "30.09.2026" } });
    fireEvent.blur(field);
    expect(await screen.findByText("Du lockerst die Sperre")).toBeInTheDocument();
    expect(screen.getByText(/Belege vom 01\.10\.2026 bis 31\.12\.2026 lassen sich dann wieder ändern/)).toBeInTheDocument();
  });

  it("warnt beim Lockern (Feld leeren) und sendet null", async () => {
    renderModal("2026-03-31");
    const field = await screen.findByLabelText("MWST abgerechnet bis");
    fireEvent.change(field, { target: { value: "" } });
    fireEvent.blur(field);
    expect(await screen.findByText(/Du lockerst die Sperre/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(putBody().vat.settled_until).toBeNull());
  });

  it("sperrt Speichern bei einem Datum in der Zukunft", async () => {
    renderModal(null);
    const field = await screen.findByLabelText("MWST abgerechnet bis");
    fireEvent.change(field, { target: { value: "31.12.2999" } });
    fireEvent.blur(field);
    expect(await screen.findByText("Das Datum darf nicht in der Zukunft liegen.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();
  });
});
