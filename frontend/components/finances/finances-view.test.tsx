import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FinancesView } from "./finances-view";
import type { FinanceAccount, FinanceTransaction } from "@/types/api";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  LONG_RUNNING_TIMEOUT_MS: 1000,
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

const account: FinanceAccount = { id: "account-1", name: "Vereinskasse", currency_label: "CHF", description: null, balance: 8240.5, provisional_balance: 1850, transaction_count: 1, created_at: "2026-10-04" };
const expense: FinanceTransaction = { id: "tx-1", account_id: account.id, amount: -30, description: "Raummiete", transaction_date: "2026-09-30", protocol_id: null, created_at: "2026-09-30", running_balance: 8240.5 };

async function openForm(transactions: FinanceTransaction[] = []) {
  fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/api/finance/accounts" ? [account] : transactions));
  render(<FinancesView initialAccounts={[account]} canWrite />);
  fireEvent.click(screen.getByRole("button", { name: /Vereinskasse/ }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  fireEvent.click(screen.getByRole("button", { name: "+ Buchung" }));
}

beforeEach(() => { fetchMock.mockReset(); toastMock.mockReset(); });

describe("Transaktionsformular", () => {
  it.each([["Einnahme", 50.5], ["Ausgabe", -50.5]])("bucht %s mit dem passenden Vorzeichen", async (direction, expected) => {
    await openForm();
    fireEvent.click(screen.getByRole("tab", { name: direction }));
    fireEvent.change(screen.getByRole("textbox", { name: "Betrag (CHF)" }), { target: { value: "50,50" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Beschreibung" }), { target: { value: "Raummiete" } });
    fireEvent.click(screen.getByRole("button", { name: "Hinzufügen" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(`/api/finance/accounts/${account.id}/transactions`, expect.objectContaining({ method: "POST", body: expect.any(String) })));
    const call = fetchMock.mock.calls.find(([, options]) => options?.method === "POST");
    expect(JSON.parse(call![1].body).amount).toBe(expected);
  });

  it("übernimmt beim Bearbeiten einer Ausgabe Auswahl und positiven Betrag", async () => {
    await openForm([expense]);
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    await screen.findByText("Raummiete");
    fireEvent.click(screen.getAllByRole("button", { name: "Bearbeiten" }).at(-1)!);
    expect(screen.getByRole("tab", { name: "Ausgabe" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("textbox", { name: "Betrag (CHF)" })).toHaveValue("30");
    fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/transactions/tx-1", expect.objectContaining({ method: "PATCH" })));
    const call = fetchMock.mock.calls.find(([, options]) => options?.method === "PATCH");
    expect(JSON.parse(call![1].body).amount).toBe(-30);
  });

  it("verhindert ungültige Beträge und setzt das Datum über Heute zurück", async () => {
    await openForm();
    fireEvent.change(screen.getByRole("textbox", { name: "Beschreibung" }), { target: { value: "Raummiete" } });
    const amount = screen.getByRole("textbox", { name: "Betrag (CHF)" });
    for (const value of ["0", "-30", "abc", "50abc", "Infinity"]) {
      fireEvent.change(amount, { target: { value } });
      expect(screen.getByRole("button", { name: "Hinzufügen" })).toBeDisabled();
    }
    const date = screen.getByRole("textbox", { name: "Datum" });
    const original = (date as HTMLInputElement).value;
    fireEvent.change(date, { target: { value: "30.09.2026" } });
    fireEvent.click(screen.getByRole("button", { name: "Heute" }));
    expect(date).toHaveValue(original);
  });
});

describe("Konflikte aus dem Backend", () => {
  it("zeigt fuer eine gesperrte Buchung (409) eine uebersetzte Meldung statt des Rohtexts", async () => {
    await openForm([expense]);
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    await screen.findByText("Raummiete");
    fetchMock.mockImplementation((url: string, options?: { method?: string }) => {
      if (options?.method === "PATCH") return Promise.reject(Object.assign(new Error("raw backend detail"), { status: 409, detail: { code: "fine_transaction", message: "raw backend detail" } }));
      return Promise.resolve(url === "/api/finance/accounts" ? [account] : [expense]);
    });
    fireEvent.click(screen.getAllByRole("button", { name: "Bearbeiten" }).at(-1)!);
    fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" }));
    await waitFor(() => expect(toastMock).toHaveBeenCalledWith(expect.stringContaining("einkassierten Busse"), "error"));
    expect(toastMock).not.toHaveBeenCalledWith("raw backend detail", "error");
  });
});

describe("Gesperrte Buchungen und Jahressicht", () => {
  it("zeigt bei einer Pendenzen-Bussen-Buchung ein Schloss statt Bearbeiten/Löschen", async () => {
    const locked: FinanceTransaction = { ...expense, id: "tx-2", description: "Busse Pendenz", locked_reason: "todo_fine_transaction", locked_detail: "Max Muster" };
    await openForm([locked]);
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    await screen.findByText("Busse Pendenz");
    expect(screen.queryAllByRole("button", { name: "Bearbeiten" })).toHaveLength(1); // nur das Konto
    const lock = screen.getByRole("button", { name: /Gesperrte Buchung: .*Max Muster/ });
    fireEvent.click(lock);
    expect(toastMock).toHaveBeenCalledWith(expect.stringContaining("Pendenzen-Busse von Max Muster"), "info");
  });

  it("lädt die Jahressicht mit Jahresfilter", async () => {
    const summary = { year: null, income: 100, expenses: -30, net: 70, opening_balance: 0, closing_balance: 70, transaction_count: 2, years: [2026, 2025] };
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/api/finance/accounts" ? [account] : url.includes("/summary") ? summary : [expense]));
    render(<FinancesView initialAccounts={[account]} canWrite={false} readOnly />);
    expect(screen.getByText(/nur noch lesbar/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Vereinskasse/ }));
    await screen.findByText("Raummiete");
    expect(fetchMock).toHaveBeenCalledWith(`/api/finance/accounts/${account.id}/summary`);
    expect(screen.getByText("Einnahmen")).toBeInTheDocument();
    // Jahres-Chips statt Auswahlliste (Design «Kasse und Bussen v2»)
    fireEvent.click(await screen.findByRole("tab", { name: "2025" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(`/api/finance/accounts/${account.id}/transactions?limit=50&year=2025`));
  });

  it("stellt die Buchungen als Tabelle mit Spaltenköpfen dar (Screenreader)", async () => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/api/finance/accounts" ? [account] : url.includes("/summary") ? null : [expense]));
    render(<FinancesView initialAccounts={[account]} canWrite />);
    await screen.findByText("Raummiete");
    const table = screen.getByRole("table", { name: "Buchungen: Vereinskasse" });
    const headers = within(table).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers.slice(0, 4)).toEqual(["Datum", "Beschreibung", "Betrag", "Saldo"]);
    expect(within(table).getAllByRole("columnheader")[4]).toHaveAccessibleName("Aktionen");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(2);
    const cells = within(rows[1]).getAllByRole("cell");
    expect(cells).toHaveLength(5);
    expect(cells[1]).toHaveTextContent("Raummiete");
  });
});


describe("Storno nach dem Abschluss (1.13)", () => {
  it("storniert eine Buchung im abgeschlossenen Geschäftsjahr mit Begründung", async () => {
    const closedTx: FinanceTransaction = { ...expense, locked_reason: "fiscal_year_closed", locked_detail: "2025", fiscal_year_closed: true };
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/api/finance/accounts" ? [account] : url === "/api/finance/categories" ? [] : [closedTx]));
    render(<FinancesView initialAccounts={[account]} canWrite currency="CHF" />);
    const row = (await screen.findByText("Raummiete")).closest("[role=row]") as HTMLElement;
    expect(within(row).queryByRole("button", { name: "Bearbeiten" })).not.toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: "Buchung «Raummiete» stornieren" }));
    const field = await screen.findByRole("textbox", { name: /^Begründung/ });
    fireEvent.change(field, { target: { value: "Doppelt erfasst" } });
    fireEvent.click(screen.getByRole("button", { name: "Stornieren" }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/api/finance/transactions/tx-1/reverse", { method: "POST", body: JSON.stringify({ reason: "Doppelt erfasst" }) })
    );
  });

  it("sendet die gewählte Kategorie mit", async () => {
    const categories = [{ id: "cat-material", kind: "expense", number: "310", name: null, template_key: "material", is_system: false, is_archived: false, usage_count: 0 }];
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/api/finance/accounts" ? [account] : url === "/api/finance/categories" ? categories : []));
    render(<FinancesView initialAccounts={[account]} canWrite currency="CHF" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/categories"));
    fireEvent.click(screen.getByRole("button", { name: "+ Buchung" }));
    fireEvent.click(screen.getByRole("tab", { name: "Ausgabe" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Betrag (CHF)" }), { target: { value: "12.50" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Beschreibung" }), { target: { value: "Seile" } });
    fireEvent.click(await screen.findByRole("button", { name: "Kategorie" }));
    fireEvent.click(await screen.findByRole("option", { name: "Material" }));
    fireEvent.click(screen.getByRole("button", { name: "Hinzufügen" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(`/api/finance/accounts/${account.id}/transactions`, expect.objectContaining({ method: "POST" })));
    const call = fetchMock.mock.calls.find(([, options]) => options?.method === "POST");
    expect(JSON.parse(call![1].body)).toMatchObject({ amount: -12.5, category_id: "cat-material" });
  });
});

describe("Termin an der Buchung (1.16)", () => {
  const camp = { ...expense, id: "tx-2", description: "Lagerhaus", event_id: "ev-1", event_title: "Sommerlager", event_date: "2026-07-08" };
  const hidden = { ...expense, id: "tx-3", description: "Geheim", event_id: "ev-2", event_title: null, event_date: null };

  it("zeigt den Termin als Link zur Abrechnung, einen nicht sichtbaren nur als Hinweis", async () => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/api/finance/accounts" ? [account] : url.includes("/transactions") ? [camp, hidden] : null));
    render(<FinancesView initialAccounts={[account]} currency="CHF" canWrite />);
    const link = await screen.findByRole("link", { name: /Sommerlager/ });
    expect(link).toHaveAttribute("href", "/finances/events/ev-1");
    expect(screen.getByText("Termin nicht sichtbar")).toBeInTheDocument();
  });

  it("sendet den Termin beim Bearbeiten nur, wenn er geändert wurde", async () => {
    await openForm([camp]);
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    await screen.findByText("Lagerhaus");
    fireEvent.click(screen.getAllByRole("button", { name: "Bearbeiten" }).at(-1)!);
    fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/transactions/tx-2", expect.objectContaining({ method: "PATCH" })));
    const call = fetchMock.mock.calls.find(([, options]) => options?.method === "PATCH");
    expect(JSON.parse(call![1].body)).not.toHaveProperty("event_id");
  });
});

describe("Belege (1.16)", () => {
  it("erfasst eine Buchung aus einem Beleg und lädt ihn nach dem Speichern hoch", async () => {
    fetchMock.mockImplementation((url: string, options?: { method?: string }) => {
      if (url === "/api/finance/accounts") return Promise.resolve([account]);
      if (options?.method === "POST" && url.endsWith("/receipts")) return Promise.resolve({ created: [], rejected: [] });
      if (options?.method === "POST") return Promise.resolve({ ...expense, id: "tx-new" });
      return Promise.resolve([]);
    });
    const { container } = render(<FinancesView initialAccounts={[account]} canWrite />);
    fireEvent.click(screen.getByRole("button", { name: /Vereinskasse/ }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Aus Beleg erfassen" })).toBeInTheDocument();
    const picker = container.querySelector<HTMLInputElement>(".finance-main-actions input[type=file]")!;
    fireEvent.change(picker, { target: { files: [new File(["%PDF"], "Migros_Einkauf.pdf", { type: "application/pdf" })] } });
    expect(screen.getByRole("textbox", { name: "Beschreibung" })).toHaveValue("Migros Einkauf");
    expect(screen.getByRole("tab", { name: "Ausgabe" })).toHaveAttribute("aria-selected", "true");
    // Belegablage lädt beim Öffnen nach (import())
    expect(await screen.findByText("Migros_Einkauf.pdf")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Betrag (CHF)" }), { target: { value: "12.40" } });
    fireEvent.click(screen.getByRole("button", { name: "Hinzufügen" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/transactions/tx-new/receipts", expect.objectContaining({ method: "POST" })));
  });

  it("zeigt die Anzahl Belege in der Zeile", async () => {
    await openForm([{ ...expense, receipt_count: 2 }]);
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(await screen.findByRole("button", { name: "2 Belege zu «Raummiete»" })).toBeInTheDocument();
  });
});

describe("Innentransfer (1.19 C2)", () => {
  it("zeigt bei einem Umbuchungs-Bein die Gegenseite als Link ins andere Buch", async () => {
    const leg = { ...expense, id: "tx-9", description: "Übertrag", transfer_group: "tg-1", transfer_counterpart_book_id: "book-2",
      transfer_counterpart_book_name: "Lagerkasse", transfer_counterpart_id: "tx-10", locked_reason: "transfer_leg" };
    fetchMock.mockImplementation((url: string) => Promise.resolve(url === "/api/finance/accounts" ? [account] : url.includes("/transactions") ? [leg] : null));
    render(<FinancesView initialAccounts={[account]} currency="CHF" canWrite />);
    const link = await screen.findByRole("link", { name: "Innentransfer ↔ Lagerkasse" });
    expect(link).toHaveAttribute("href", "/finances?book=book-2");
  });
});
