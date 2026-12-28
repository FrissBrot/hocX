import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const fetchEntries = vi.fn();
vi.mock("@/lib/time/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/time/api")>()),
  fetchEntries: (...args: unknown[]) => fetchEntries(...args),
}));
vi.mock("@/components/mobile/mobile-ui", () => ({ MobileFab: () => null }));

import { useWeekEntries } from "./my-time-view";

describe("Wochenblatt «Meine Zeit»", () => {
  it("Neuladen nach dem Speichern zeigt keine Ladeanzeige (das Blatt samt übernommener Zeilen bleibt stehen)", async () => {
    fetchEntries.mockResolvedValue({ items: [], total: 0 });
    const { result } = renderHook(() => useWeekEntries("2026-12-21", null, "me"));
    await waitFor(() => expect(result.current.loading).toBe(false));
    const calls = fetchEntries.mock.calls.length;
    act(() => result.current.reload());
    expect(result.current.loading).toBe(false);
    await waitFor(() => expect(fetchEntries.mock.calls.length).toBeGreaterThan(calls));
    expect(result.current.loading).toBe(false);
  });

  it("Wochenwechsel zeigt weiterhin die Ladeanzeige", async () => {
    fetchEntries.mockResolvedValue({ items: [], total: 0 });
    const { result, rerender } = renderHook(({ monday }) => useWeekEntries(monday, null, "me"), { initialProps: { monday: "2026-12-21" } });
    await waitFor(() => expect(result.current.loading).toBe(false));
    rerender({ monday: "2026-12-28" });
    expect(result.current.loading).toBe(true);
    await waitFor(() => expect(result.current.loading).toBe(false));
  });
});
