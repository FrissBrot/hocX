import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { FinanceReceipt } from "@/types/api";

import { PendingReceipts, ReceiptList, uploadReceipts } from "./receipts";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  LONG_RUNNING_TIMEOUT_MS: 1000,
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
const confirmMock = vi.fn();
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

const receipt: FinanceReceipt = {
  id: "r-1", transaction_id: "tx-1", file_name: "quittung.pdf", mime_type: "application/pdf", size_bytes: 2048, scan_status: "clean",
  is_image: false, classification: 1, created_at: "2026-07-09T10:00:00Z", created_by_name: "Kassierin", deletable: true,
};

beforeEach(() => {
  fetchMock.mockReset();
  confirmMock.mockReset();
  toastMock.mockReset();
});

describe("Belege an Buchungen (1.16)", () => {
  it("listet Belege, löscht nach Rückfrage und meldet die neue Anzahl", async () => {
    fetchMock.mockImplementation((url: string, init?: { method?: string }) => {
      if (init?.method === "DELETE") return Promise.resolve(undefined);
      return Promise.resolve(fetchMock.mock.calls.some(([, call]) => call?.method === "DELETE") ? [] : [receipt]);
    });
    confirmMock.mockResolvedValue(true);
    const onCount = vi.fn();
    render(<ReceiptList transactionId="tx-1" canWrite onCountChange={onCount} />);
    expect(await screen.findByRole("link", { name: "quittung.pdf" })).toHaveAttribute("target", "_blank");
    expect(screen.getByRole("link", { name: "quittung.pdf herunterladen" })).toHaveAttribute("href", "/api/finance/receipts/r-1/content?download=true");
    expect(onCount).toHaveBeenLastCalledWith(1);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "quittung.pdf löschen" })); });
    expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/finance/receipts/r-1", { method: "DELETE" }));
    await waitFor(() => expect(onCount).toHaveBeenLastCalledWith(0));
  });

  it("an einer gesperrten Buchung nur ergänzen, nicht löschen", async () => {
    fetchMock.mockResolvedValue([{ ...receipt, deletable: false, scan_status: "pending" }]);
    render(<ReceiptList transactionId="tx-1" canWrite />);
    expect(await screen.findByText("Virenprüfung läuft")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "quittung.pdf löschen" })).not.toBeInTheDocument();
    // Noch in der Virenprüfung: weder Vorschau noch Download
    expect(screen.queryByRole("link", { name: "quittung.pdf" })).not.toBeInTheDocument();
    expect(screen.getByText(/Belege lassen sich ergänzen, aber nicht löschen/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Beleg hinzufügen/ })).toBeInTheDocument();
  });

  it("zeigt die Stufe am Beleg und ändert sie über den Stufen-Dialog", async () => {
    fetchMock.mockImplementation((url: string, init?: { method?: string }) => {
      if (init?.method === "PUT") return Promise.resolve({ ...receipt, classification: 2 });
      return Promise.resolve([receipt]);
    });
    render(<ReceiptList transactionId="tx-1" canWrite />);
    const trigger = await screen.findByRole("button", { name: "Stufe von quittung.pdf ändern" });
    await act(async () => { fireEvent.click(trigger); });
    await act(async () => { fireEvent.click(screen.getByRole("radio", { name: /vertraulich/i })); });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /speichern/i })); });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/finance/receipts/r-1/classification", expect.objectContaining({ method: "PUT", body: JSON.stringify({ classification: 2, reason: null }) }),
    ));
    await waitFor(() => expect(screen.getByRole("button", { name: "Stufe von quittung.pdf ändern" })).toHaveTextContent(/vertraulich/i));
  });

  it("ohne Schreibrecht nur ein Badge für nicht-interne Belege, ohne Auslöser", async () => {
    fetchMock.mockResolvedValue([{ ...receipt, classification: 2 }]);
    render(<ReceiptList transactionId="tx-1" canWrite={false} />);
    expect(await screen.findByText(/vertraulich/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Stufe von/ })).not.toBeInTheDocument();
  });

  it("lädt jede Datei einzeln hoch und sammelt Ablehnungen", async () => {
    fetchMock
      .mockResolvedValueOnce({ created: [receipt], rejected: [] })
      .mockResolvedValueOnce({ created: [], rejected: [{ name: "virus.pdf", code: "unsupported_format", params: {} }] });
    const files = [new File(["%PDF"], "quittung.pdf", { type: "application/pdf" }), new File(["MZ"], "virus.pdf", { type: "application/pdf" })];
    const result = await uploadReceipts("tx-1", files);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/finance/transactions/tx-1/receipts");
    expect(fetchMock.mock.calls[0][1].body).toBeInstanceOf(FormData);
    expect(result.created).toHaveLength(1);
    expect(result.rejected[0].code).toBe("unsupported_format");
  });

  it("merkt Dateien einer neuen Buchung vor und entfernt sie wieder", () => {
    const onChange = vi.fn();
    render(<PendingReceipts files={[new File(["%PDF"], "quittung.pdf")]} onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "quittung.pdf entfernen" }));
    expect(onChange).toHaveBeenCalledWith([]);
  });
});
