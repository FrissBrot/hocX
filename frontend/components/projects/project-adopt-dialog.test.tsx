import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProjectAdoptDialog } from "./project-adopt-dialog";
import type { ProjectTypeRead } from "./types";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

const TYPES: ProjectTypeRead[] = [
  { id: "t-camp", system_key: "camp", name: null, term: "event", tabs: [], time_enabled: false, approval_required: false, project_required_for_time: false, default_circle_id: null, sort_index: 0, archived_at: null, lock_version: 1 },
];

const CANDIDATES = [
  { event_id: "e-1", title: "Vorweekend", event_date: "2027-06-01", event_end_date: null, budgets: [], booking_count: 0 },
  { event_id: "e-2", title: "Sommerlager", event_date: "2027-07-10", event_end_date: "2027-07-20", budgets: [], booking_count: 0 },
];

beforeEach(() => {
  fetchMock.mockReset();
});

describe("ProjectAdoptDialog", () => {
  it("legt nach einem Teilfehler beim erneuten Versuch kein zweites Projekt an", async () => {
    let linkCalls = 0;
    fetchMock.mockImplementation((url: string, init?: { method?: string }) => {
      if (url === "/api/projects/adoption-candidates") return Promise.resolve(CANDIDATES);
      if (url === "/api/projects" && init?.method === "POST") return Promise.resolve({ id: "p-new" });
      if (url === "/api/projects/p-new/links") {
        linkCalls += 1;
        // Der zweite Termin scheitert beim ersten Durchgang
        if (linkCalls === 2) return Promise.reject(new Error("boom"));
        return Promise.resolve(null);
      }
      return Promise.resolve(null);
    });
    const onDone = vi.fn();
    render(<ProjectAdoptDialog types={TYPES} onClose={vi.fn()} onDone={onDone} />);
    await screen.findByText("Vorweekend");
    for (const box of screen.getAllByRole("checkbox")) fireEvent.click(box);
    fireEvent.click(screen.getByRole("button", { name: "Zu einem Anlass zusammenfassen" }));
    const submit = screen.getByRole("button", { name: /Anl(ass|ässe) anlegen/ });
    fireEvent.click(submit);
    await waitFor(() => expect(linkCalls).toBe(2));
    expect(onDone).not.toHaveBeenCalled();
    await waitFor(() => expect(submit).not.toBeDisabled());
    fireEvent.click(submit);
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(1));
    const creates = fetchMock.mock.calls.filter(([url, init]) => url === "/api/projects" && init?.method === "POST");
    expect(creates).toHaveLength(1);
    // Der erste Termin wird nicht erneut angehängt, nur der fehlgeschlagene
    expect(linkCalls).toBe(3);
  });

  it("meldet beim Schliessen nach einem Teilfehler die schon angelegten Anlässe", async () => {
    fetchMock.mockImplementation((url: string, init?: { method?: string }) => {
      if (url === "/api/projects/adoption-candidates") return Promise.resolve(CANDIDATES);
      if (url === "/api/projects" && init?.method === "POST") return Promise.resolve({ id: `p-${fetchMock.mock.calls.length}` });
      if (String(url).endsWith("/links")) {
        const body = JSON.parse(String((init as { body?: string })?.body ?? "{}"));
        return body.item_id === "e-2" ? Promise.reject(new Error("boom")) : Promise.resolve(null);
      }
      return Promise.resolve(null);
    });
    const onDone = vi.fn();
    const onClose = vi.fn();
    render(<ProjectAdoptDialog types={TYPES} onClose={onClose} onDone={onDone} />);
    await screen.findByText("Vorweekend");
    for (const box of screen.getAllByRole("checkbox")) fireEvent.click(box);
    fireEvent.click(screen.getByRole("button", { name: /Anl(ass|ässe) anlegen/ }));
    // Fertige Gruppe verschwindet, die fehlerhafte bleibt
    await waitFor(() => expect(screen.queryByText("Vorweekend")).toBeNull());
    expect(screen.getByText("Sommerlager")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Später" }));
    expect(onDone).toHaveBeenCalledWith(2);
    expect(onClose).not.toHaveBeenCalled();
  });
});
