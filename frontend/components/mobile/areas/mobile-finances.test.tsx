import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { AttendanceFineListItem, FinanceAccount, FinanceTransaction } from "@/types/api";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: apiFetch, browserApiBaseUrl: "", LONG_RUNNING_TIMEOUT_MS: 1000 }));
vi.mock("@/components/mobile/mobile-shell", () => ({ useOpenMore: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { MobileFinances, MobileFines } from "./mobile-finances";
import { dateParts } from "@/components/mobile/mobile-utils";

function account(id: string, name: string): FinanceAccount {
  return { id, name, balance: 0, provisional_balance: 0, transaction_count: 1, currency_label: "CHF" } as unknown as FinanceAccount;
}
function tx(id: string, description: string): FinanceTransaction {
  return { id, description, amount: 10, transaction_date: "2026-10-01" } as unknown as FinanceTransaction;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
}

describe("MobileFinances", () => {
  it("zeigt nach schnellem Kontowechsel nie die verspaetete Antwort des vorigen Kontos (Audit MAIN-FE-005)", async () => {
    const slowA = deferred<FinanceTransaction[]>();
    const fastB = deferred<FinanceTransaction[]>();
    apiFetch.mockImplementation((path: string) => {
      if (path.includes("/accounts/a/")) return slowA.promise;
      if (path.includes("/accounts/b/")) return fastB.promise;
      return Promise.resolve([]);
    });

    render(<MobileFinances initialAccounts={[account("a", "Kasse A"), account("b", "Kasse B")]} canWrite={false} />);
    fireEvent.click(screen.getByText("Kasse B"));

    // Konto B antwortet zuerst, die langsamere Antwort von Konto A kommt danach.
    await act(async () => { fastB.resolve([tx("tb", "Buchung B")]); });
    await act(async () => { slowA.resolve([tx("ta", "Buchung A")]); });

    expect(screen.getByText("Buchung B")).toBeInTheDocument();
    expect(screen.queryByText("Buchung A")).not.toBeInTheDocument();
  });

  it("zeigt das Kassierdatum als Schweizer Kalendertag (UTC-Zeitstempel kurz nach Mitternacht)", async () => {
    // 07.11. 23:30 UTC = 08.11. 00:30 in Zürich
    const fine = {
      id: "f-1", protocol_id: "p-1", participant_id: "pa-1", participant_name_snapshot: "Nina Nacht", fine_type: "late", amount: 10,
      account_id: "a", status: "collected", collected_at: "2026-11-07T23:30:00+00:00", can_reopen: false, protocol_number: "2026.1",
      protocol_date: "2026-11-01", currency_label: "CHF", delete_requires_reason: false,
    } as unknown as AttendanceFineListItem;
    apiFetch.mockImplementation((path: string) => Promise.resolve(path.startsWith("/api/fines") ? [fine] : []));
    render(<MobileFines initialFines={[fine]} accounts={[]} canWrite={false} ownOnly={false} />);
    await act(async () => {});
    fireEvent.click(screen.getByRole("button", { name: /Kassiert/ }));
    fireEvent.click(screen.getByText("Nina Nacht"));
    expect(screen.getByText(`Kassiert · ${dateParts.dayMonth("2026-11-08", "de")}`)).toBeInTheDocument();
  });

  it("Filter ohne Treffer: eigener Leerzustand statt «Noch keine Buchungen» (Konto hat Buchungen)", async () => {
    apiFetch.mockResolvedValue([tx("t1", "Mitgliederbeitrag")]);
    render(<MobileFinances initialAccounts={[account("a", "Kasse A")]} currency="CHF" canWrite />);
    await act(async () => {});
    expect(screen.getByText("Mitgliederbeitrag")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ausgabe" }));
    expect(screen.queryByText("Noch keine Buchungen. Füge die erste Buchung hinzu.")).not.toBeInTheDocument();
    expect(screen.getByText("Keine Buchungen für diesen Filter.")).toBeInTheDocument();
  });

  it("Busse zurückerstatten mobil: nur mit Finanz-Recht, mit Begründung", async () => {
    const fine = {
      id: "f-9", protocol_id: "p-1", participant_id: "pa-1", participant_name_snapshot: "Rita Rück", fine_type: "late", amount: 10,
      account_id: "a", status: "collected", collected_at: "2026-11-07T10:00:00+00:00", can_reopen: false, can_refund: true,
      protocol_number: "2026.1", protocol_date: "2026-11-01", currency_label: "CHF", delete_requires_reason: false,
    } as unknown as AttendanceFineListItem;
    apiFetch.mockReset();
    apiFetch.mockImplementation((path: string) =>
      Promise.resolve(path.endsWith("/refund") ? { ...fine, status: "refunded", can_refund: false } : path.startsWith("/api/fines") ? [fine] : [])
    );
    render(<MobileFines initialFines={[fine]} accounts={[]} canWrite canRefund ownOnly={false} />);
    await act(async () => {});
    fireEvent.click(screen.getByRole("button", { name: /Kassiert/ }));
    fireEvent.click(screen.getByText("Rita Rück"));
    fireEvent.click(screen.getByRole("button", { name: "Zurückerstatten" }));
    const field = await screen.findByRole("textbox", { name: /^Begründung/ });
    fireEvent.change(field, { target: { value: "Irrtum" } });
    const buttons = screen.getAllByRole("button", { name: "Zurückerstatten" });
    await act(async () => { fireEvent.click(buttons[buttons.length - 1]); });
    expect(apiFetch).toHaveBeenCalledWith("/api/fines/f-9/refund", { method: "POST", body: JSON.stringify({ reason: "Irrtum" }) });
  });

  it("«Dieses Jahr» folgt dem laufenden Geschäftsjahr", async () => {
    apiFetch.mockReset();
    apiFetch.mockImplementation((path: string) => {
      if (path === "/api/finance/fiscal-years") {
        return Promise.resolve([{ id: "fy", label: "2026/2027", start_date: "2026-08-01", end_date: "2027-07-31", status: "open", is_current: true }]);
      }
      if (path.includes("/transactions")) {
        return Promise.resolve([
          { id: "t1", description: "Im Geschäftsjahr", amount: 5, transaction_date: "2026-09-01" },
          { id: "t2", description: "Vor dem Stichtag", amount: 5, transaction_date: "2026-07-15" },
        ]);
      }
      return Promise.resolve([]);
    });
    render(<MobileFinances initialAccounts={[account("a", "Kasse A")]} canWrite={false} />);
    await act(async () => {});
    fireEvent.click(screen.getByRole("button", { name: "Dieses Jahr" }));
    expect(screen.getByText("Im Geschäftsjahr")).toBeInTheDocument();
    expect(screen.queryByText("Vor dem Stichtag")).not.toBeInTheDocument();
  });

  it("bearbeitet eine Buchung, ohne den Termin mitzusenden, wenn er gleich bleibt (1.16)", async () => {
    const linked = { ...tx("t1", "Lagerhaus"), lock_version: 1, event_id: "ev-1", event_title: "Sommerlager", event_date: "2026-07-08" } as FinanceTransaction;
    apiFetch.mockImplementation((path: string) => Promise.resolve(path.includes("/transactions") ? [linked] : []));
    render(<MobileFinances initialAccounts={[account("a", "Kasse A")]} canWrite />);
    fireEvent.click(await screen.findByText("Lagerhaus"));
    expect(screen.getByRole("button", { name: "Termin" })).toHaveTextContent("Sommerlager");
    fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" }));
    await vi.waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/finance/transactions/t1", expect.objectContaining({ method: "PATCH" })));
    const call = apiFetch.mock.calls.find(([, options]) => options?.method === "PATCH");
    expect(JSON.parse(call![1].body)).not.toHaveProperty("event_id");
  });

  it("fotografiert Belege zu einer neuen Buchung und lädt sie nach dem Speichern hoch (1.16)", async () => {
    apiFetch.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === "POST" && path.endsWith("/receipts")) return Promise.resolve({ created: [], rejected: [] });
      if (options?.method === "POST") return Promise.resolve({ ...tx("t-new", "Einkauf"), id: "t-new" });
      return Promise.resolve([]);
    });
    const { baseElement } = render(<MobileFinances initialAccounts={[account("a", "Kasse A")]} canWrite />);
    fireEvent.click(await screen.findByRole("button", { name: "Transaktion" }));
    expect(await screen.findByRole("button", { name: /Foto aufnehmen/ })).toBeInTheDocument();
    const camera = baseElement.querySelector<HTMLInputElement>("input[type=file][capture=environment]")!;
    fireEvent.change(camera, { target: { files: [new File(["jpeg"], "quittung.jpg", { type: "image/jpeg" })] } });
    expect(screen.getByText("quittung.jpg")).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("0.00"), { target: { value: "12" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Beschreibung" }), { target: { value: "Einkauf" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Hinzufügen" })); });
    await vi.waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/finance/transactions/t-new/receipts", expect.objectContaining({ method: "POST" })));
  });
});
