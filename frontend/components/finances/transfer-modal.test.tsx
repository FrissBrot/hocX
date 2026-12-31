import { act, fireEvent, render, screen } from "@testing-library/react";
import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { FinanceAccount, FinanceBook } from "@/types/api";

// Stabile Übersetzer je Namespace (wie next-intl selbst); siehe fine-create-modal.test.tsx.
vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const path = await import("node:path");
  const messages = loadCatalog(path.join(process.cwd(), "messages"), "de");
  const cache = new Map<string, ReturnType<typeof actual.createTranslator>>();
  return {
    ...actual,
    useLocale: () => "de",
    useTranslations: (namespace?: string) => {
      const key = namespace ?? "";
      if (!cache.has(key)) cache.set(key, actual.createTranslator({ locale: "de", messages, namespace }));
      return cache.get(key);
    },
  };
});

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
  // ApiError wird im Modal für die Fehlercode-Erkennung importiert.
  ApiError: class ApiError extends Error { detail?: unknown; constructor(m: string, detail?: unknown) { super(m); this.detail = detail; } },
}));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

// Auswahl vereinfacht auf ein natives <select>, damit das umschliessende <label> den Namen trägt
// ("Von Buch", "Von Konto", …). Der echte SearchableSelect ist hier nicht Gegenstand.
vi.mock("@/components/ui/searchable-select", () => ({
  SearchableSelect: <T,>({ options, getId, getLabel, value, onChange }: {
    options: T[]; getId: (o: T) => string; getLabel: (o: T) => string; value: string | null; onChange: (o: T | null) => void;
  }) => (
    <select
      value={value ?? ""}
      onChange={(event) => onChange(options.find((option) => getId(option) === event.target.value) ?? null)}
    >
      <option value="">—</option>
      {options.map((option) => <option key={getId(option)} value={getId(option)}>{getLabel(option)}</option>)}
    </select>
  ),
}));

import { TransferModal } from "./transfer-modal";

function book(id: string, name: string, is_default = false): FinanceBook {
  return { id, name, method: "double", chart: "jugendverein", currency: "CHF", is_default, is_archived: false, created_at: "2026-01-01" };
}
function account(id: string, name: string): FinanceAccount {
  return { id, name, currency_label: "CHF" } as unknown as FinanceAccount;
}

const BOOK_A = book("book-a", "Hauptbuch", true);
const BOOK_B = book("book-b", "Lagerkasse");
const BOOK_C = book("book-c", "Campkasse");
const ACC_A = account("acc-a", "Hauptkasse");
const ACC_B = account("acc-b", "Lagerkonto");
const ACC_C = account("acc-c", "Campkonto");

/** Standard-Kontoantwort je Buch; `cResponse` steuert das Laden von Buch C (lädt/scheitert). */
function installFetch(cResponse: () => Promise<unknown>, onPost?: (body: Record<string, unknown>) => void) {
  fetchMock.mockImplementation((path: string, init?: RequestInit) => {
    if (path.startsWith("/api/finance/accounts")) {
      if (path.includes("book-a")) return Promise.resolve([ACC_A]);
      if (path.includes("book-b")) return Promise.resolve([ACC_B]);
      if (path.includes("book-c")) return cResponse();
      return Promise.resolve([]);
    }
    if (path === "/api/finance/transfers" && init?.method === "POST") {
      onPost?.(JSON.parse(String(init.body)));
      return Promise.resolve({ transfer_group: "tg-1" });
    }
    return Promise.resolve([]);
  });
}

beforeEach(() => {
  fetchMock.mockReset();
  toastMock.mockReset();
});

describe("TransferModal", () => {
  it("sendet das gewählte Buch je Seite mit (from_book_id/to_book_id passend zum Konto)", async () => {
    const posted: Record<string, unknown>[] = [];
    installFetch(() => Promise.resolve([ACC_C]), (body) => posted.push(body));
    render(<TransferModal books={[BOOK_A, BOOK_B, BOOK_C]} onClose={vi.fn()} onDone={vi.fn()} />);
    await act(async () => {});

    fireEvent.change(screen.getByLabelText("Betrag (CHF)"), { target: { value: "20.00" } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Übertrag" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Umbuchen" })); });

    expect(posted).toHaveLength(1);
    expect(posted[0]).toMatchObject({
      from_account_id: "acc-a", to_account_id: "acc-b", from_book_id: "book-a", to_book_id: "book-b",
    });
  });

  it("leert bei Buchwechsel das Konto und sperrt Absenden, solange die neue Kontoliste lädt", async () => {
    installFetch(() => new Promise(() => {})); // Buch C lädt nie fertig
    render(<TransferModal books={[BOOK_A, BOOK_B, BOOK_C]} onClose={vi.fn()} onDone={vi.fn()} />);
    await act(async () => {});
    // Betrag/Text sind gültig; nur der laufende Kontowechsel darf das Absenden sperren.
    fireEvent.change(screen.getByLabelText("Betrag (CHF)"), { target: { value: "20.00" } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Übertrag" } });
    expect(screen.getByRole("button", { name: "Umbuchen" })).not.toBeDisabled();

    // Von-Buch auf C wechseln -> altes Konto (acc-a) muss sofort weg sein, Absenden gesperrt.
    await act(async () => { fireEvent.change(screen.getByLabelText("Von Buch"), { target: { value: "book-c" } }); });
    expect((screen.getByLabelText("Von Geldkonto") as HTMLSelectElement).value).toBe("");
    expect(screen.getByRole("button", { name: "Umbuchen" })).toBeDisabled();
    // Kein Absenden mit dem alten Konto.
    expect(fetchMock).not.toHaveBeenCalledWith("/api/finance/transfers", expect.objectContaining({ method: "POST" }));
  });

  it("sperrt Absenden und zeigt eine Meldung, wenn die Kontoliste nicht geladen werden kann", async () => {
    installFetch(() => Promise.reject(new Error("boom")));
    render(<TransferModal books={[BOOK_A, BOOK_B, BOOK_C]} onClose={vi.fn()} onDone={vi.fn()} />);
    await act(async () => {});
    fireEvent.change(screen.getByLabelText("Betrag (CHF)"), { target: { value: "20.00" } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Übertrag" } });

    await act(async () => { fireEvent.change(screen.getByLabelText("Von Buch"), { target: { value: "book-c" } }); });
    expect((screen.getByLabelText("Von Geldkonto") as HTMLSelectElement).value).toBe("");
    expect(screen.getByRole("button", { name: "Umbuchen" })).toBeDisabled();
    expect(screen.getByText(/Konten konnten nicht geladen werden/)).toBeInTheDocument();
  });

  it("sendet nach einem Buchwechsel das neue Konto und Buch, nie das alte", async () => {
    const posted: Record<string, unknown>[] = [];
    installFetch(() => Promise.resolve([ACC_C]), (body) => posted.push(body));
    render(<TransferModal books={[BOOK_A, BOOK_B, BOOK_C]} onClose={vi.fn()} onDone={vi.fn()} />);
    await act(async () => {});

    fireEvent.change(screen.getByLabelText("Betrag (CHF)"), { target: { value: "20.00" } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Übertrag" } });
    // Von-Buch A -> C: Kontoliste lädt neu (acc-c) und wird gewählt.
    await act(async () => { fireEvent.change(screen.getByLabelText("Von Buch"), { target: { value: "book-c" } }); });
    expect((screen.getByLabelText("Von Geldkonto") as HTMLSelectElement).value).toBe("acc-c");

    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Umbuchen" })); });
    expect(posted).toHaveLength(1);
    expect(posted[0]).toMatchObject({ from_account_id: "acc-c", from_book_id: "book-c", to_account_id: "acc-b", to_book_id: "book-b" });
  });

  it("fasst Richtung und Betrag im Kopf zusammen und meldet «CHF … umgebucht» (Design 1.19 Nr. 90)", async () => {
    installFetch(() => Promise.resolve([ACC_C]));
    const onDone = vi.fn();
    render(<TransferModal books={[BOOK_A, BOOK_B, BOOK_C]} onClose={vi.fn()} onDone={onDone} />);
    await act(async () => {});
    fireEvent.change(screen.getByLabelText("Betrag (CHF)"), { target: { value: "500" } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Vorschuss" } });
    expect(screen.getByText(/Hauptbuch → Lagerkasse · CHF\s500\.00/)).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Umbuchen" })); });
    expect(toastMock).toHaveBeenCalledWith(expect.stringMatching(/^CHF\s500\.00 umgebucht$/), "success");
    expect(onDone).toHaveBeenCalled();
  });

  it("zeigt beim gleichen Buch den Fehler am Nach-Buch und sperrt Absenden", async () => {
    installFetch(() => Promise.resolve([ACC_C]));
    render(<TransferModal books={[BOOK_A, BOOK_B, BOOK_C]} onClose={vi.fn()} onDone={vi.fn()} />);
    await act(async () => {});
    fireEvent.change(screen.getByLabelText("Betrag (CHF)"), { target: { value: "20.00" } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Übertrag" } });
    await act(async () => { fireEvent.change(screen.getByLabelText("Nach Buch"), { target: { value: "book-a" } }); });
    expect(screen.getByRole("alert")).toHaveTextContent("Wähle ein anderes Buch.");
    expect(screen.getByRole("button", { name: "Umbuchen" })).toBeDisabled();
  });

  it("zeigt bei abgeschlossenem Geschäftsjahr ein Banner statt der Fusszeile", async () => {
    const { ApiError } = await import("@/lib/api/client");
    fetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path.startsWith("/api/finance/accounts")) return Promise.resolve(path.includes("book-a") ? [ACC_A] : [ACC_B]);
      if (path === "/api/finance/transfers" && init?.method === "POST") {
        return Promise.reject(new (ApiError as unknown as new (m: string, d: unknown) => Error)("closed", { code: "fiscal_year_closed" }));
      }
      return Promise.resolve([]);
    });
    render(<TransferModal books={[BOOK_A, BOOK_B]} onClose={vi.fn()} onDone={vi.fn()} />);
    await act(async () => {});
    fireEvent.change(screen.getByLabelText("Betrag (CHF)"), { target: { value: "20.00" } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Übertrag" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Umbuchen" })); });
    expect(screen.getByText("Das Geschäftsjahr ist abgeschlossen")).toBeInTheDocument();
    expect(screen.getByText(/Wähle ein Datum in einem offenen Geschäftsjahr/)).toBeInTheDocument();
  });

  it("übernimmt die Vorbelegung aus dem Vorschlag (Nach-Buch, Betrag in Rappen, Text)", async () => {
    const posted: Record<string, unknown>[] = [];
    installFetch(() => Promise.resolve([ACC_C]), (body) => posted.push(body));
    render(<TransferModal books={[BOOK_A, BOOK_B, BOOK_C]} initial={{ fromBookId: "book-a", toBookId: "book-c", amountRappen: 50005, date: "2026-03-24", description: "An Campkasse" }} onClose={vi.fn()} onDone={vi.fn()} />);
    await act(async () => {});
    expect((screen.getByLabelText("Betrag (CHF)") as HTMLInputElement).value).toBe("500.05");
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Umbuchen" })); });
    expect(posted[0]).toMatchObject({ from_book_id: "book-a", to_book_id: "book-c", amount: "500.05", transaction_date: "2026-03-24", description: "An Campkasse" });
  });
});
