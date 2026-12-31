import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { EventSummary } from "@/types/api";

const apiFetch = vi.fn();
const showToast = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiBaseUrl: "", browserApiFetch: (...args: unknown[]) => apiFetch(...args) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import { useMobileEventUpdate } from "./mobile-event-row";

const base = { id: "e1", title: "Probe", event_date: "2027-01-10", location: "Saal" } as unknown as EventSummary;

describe("useMobileEventUpdate", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    showToast.mockReset();
  });

  it("nimmt die lokale Änderung zurück, wenn das Speichern fehlschlägt (wie die Desktop-Liste)", async () => {
    apiFetch.mockRejectedValue(new Error("Nicht gespeichert"));
    let list = [base];
    const setEvents = (update: (current: EventSummary[]) => EventSummary[]) => {
      list = update(list);
    };
    const { result } = renderHook(() => useMobileEventUpdate(setEvents));
    let ok = true;
    await act(async () => {
      ok = await result.current("e1", { event_date: "2027-02-01" });
    });
    expect(ok).toBe(false);
    expect(showToast).toHaveBeenCalled();
    expect(list[0].event_date).toBe("2027-01-10");
  });
});
