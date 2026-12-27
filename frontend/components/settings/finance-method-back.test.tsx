import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MethodBackModal } from "./finance-method-back";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

const book = { id: "b1", name: "Vereinskasse", method: "double" as const, chart: "verein" as const, currency: "CHF", is_default: true,
  is_archived: false, created_at: "2026-01-01T00:00:00Z" };
const base = { book_id: "b1", effective_from: "2028-01-01", effective_label: "2028", immediate: false,
  closed_years: 2, open_years_before: 0 };

describe("Doppelt → Kassenbuch (1.19)", () => {
  it("sperrt bei Hindernissen und zeigt die Prüfliste", async () => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValueOnce({ ...base, allowed: false,
      blockers: [{ code: "year_started", count: 4, amount_rappen: 0, details: [] },
        { code: "receivables", count: 3, amount_rappen: 124000, details: ["R-1", "R-2", "R-3"] }] });
    render(<MethodBackModal book={book} onClose={vi.fn()} onDone={vi.fn()} />);
    expect(await screen.findByText(/3 offene Kundenrechnungen/)).toBeInTheDocument();
    expect(screen.getByText(/späteres Geschäftsjahr/)).toBeInTheDocument();
    expect(screen.getByText(/4 Buchungen der doppelten Buchhaltung/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Ich habe verstanden" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Umstellen" })).toBeDisabled();
  });

  it("verlangt «Ich habe verstanden» und stellt sofort um", async () => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValueOnce({ ...base, immediate: true, effective_from: "2027-01-01", allowed: true, blockers: [] })
      .mockResolvedValueOnce({ ...base, immediate: true, allowed: true, blockers: [] });
    const onDone = vi.fn();
    render(<MethodBackModal book={book} onClose={vi.fn()} onDone={onDone} />);
    const submit = await screen.findByRole("button", { name: "Umstellen" });
    expect(screen.getByText(/Nichts steht entgegen/)).toBeInTheDocument();
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Ich habe verstanden" }));
    expect(submit).not.toBeDisabled();
    fireEvent.click(submit);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(fetchMock).toHaveBeenLastCalledWith("/api/finance/books/b1/method-back", expect.objectContaining({
      method: "POST", body: JSON.stringify({ understood: true }) }));
  });
});
