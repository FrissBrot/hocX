import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mergeTimeline, ProjectHistoryTab } from "./project-history-tab";
import { ProjectLinksTab } from "./project-links";
import { milestoneState } from "./project-overview-tab";
import type { ProjectHistoryEntry, ProjectNote } from "./types";

const fetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({
  ApiError: class extends Error {},
  browserApiFetch: (...args: unknown[]) => fetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => async () => true }));

const CHANGE: ProjectHistoryEntry = {
  at: "2027-01-02T10:00:00Z", action: "created", actor_name: "Timo Weber", fields: [], kind: null, item_id: null, item_title: null,
  status_from: null, status_to: null,
};
const NOTE: ProjectNote = { id: "n-1", body: "Telefon mit Lagerhaus", author_name: "Timo Weber", created_at: "2027-01-03T09:00:00Z", can_delete: true };

beforeEach(() => {
  fetchMock.mockReset();
});

describe("Meilensteine", () => {
  it("bestimmt den Stand aus Status und Fälligkeit", () => {
    expect(milestoneState({ status: "done", date: "2027-01-01" }, "2027-02-01")).toBe("done");
    expect(milestoneState({ status: "open", date: "2027-01-01" }, "2027-02-01")).toBe("overdue");
    expect(milestoneState({ status: "in_progress", date: "2027-03-01" }, "2027-02-01")).toBe("due");
    expect(milestoneState({ status: "open", date: null }, "2027-02-01")).toBe("open");
  });

  it("teilt die Pendenzen in Meilensteine und Übrige und markiert per Zeilen-Menü", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (String(url).startsWith("/api/projects/p-1/links?kind=todo")) {
        return Promise.resolve({
          items: [
            { kind: "todo", id: "t-1", title: "Lagerhaus reservieren", date: null, status: "open", classification: null, writable: true, milestone: true },
            { kind: "todo", id: "t-2", title: "Menüplan", date: null, status: "open", classification: null, writable: true, milestone: false },
          ],
          truncated: false,
        });
      }
      return Promise.resolve(null);
    });
    render(<ProjectLinksTab projectId="p-1" kind="todo" editable onChanged={vi.fn()} />);
    expect(await screen.findByRole("heading", { level: 3, name: "Meilensteine" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 3, name: "Übrige" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Aktionen für Menüplan" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Als Meilenstein markieren" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/projects/p-1/milestones/t-2", expect.objectContaining({ method: "PUT", body: JSON.stringify({ is_milestone: true }) })));
  });
});

describe("Verlauf mit Notizen", () => {
  it("mischt Änderungen und Notizen nach Zeit und filtert", () => {
    expect(mergeTimeline([CHANGE], [NOTE], "all").map((row) => row.kind)).toEqual(["note", "change"]);
    expect(mergeTimeline([CHANGE], [NOTE], "notes").map((row) => row.kind)).toEqual(["note"]);
    expect(mergeTimeline([CHANGE], [NOTE], "changes").map((row) => row.kind)).toEqual(["change"]);
  });

  it("fügt eine Notiz hinzu und zeigt das Eingabefeld nur mit Recht", async () => {
    fetchMock.mockImplementation((url: string, init?: { method?: string }) => {
      if (url === "/api/projects/p-1/history") return Promise.resolve([CHANGE]);
      if (url === "/api/projects/p-1/notes" && init?.method === "POST") {
        return Promise.resolve({ ...NOTE, id: "n-2", body: "Neue Notiz", created_at: "2027-01-04T09:00:00Z" });
      }
      if (url === "/api/projects/p-1/notes") return Promise.resolve({ items: [NOTE], can_add: true });
      return Promise.resolve(null);
    });
    render(<ProjectHistoryTab projectId="p-1" revision={0} />);
    const field = await screen.findByRole("textbox", { name: "Notiz" });
    const submit = screen.getByRole("button", { name: "Notiz hinzufügen" });
    expect(submit).toBeDisabled();
    fireEvent.change(field, { target: { value: "Neue Notiz" } });
    fireEvent.click(submit);
    expect(await screen.findByText("Neue Notiz")).toBeInTheDocument();
    expect(screen.getByText("Telefon mit Lagerhaus")).toBeInTheDocument();
  });

  it("zeigt ohne Recht kein Eingabefeld", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/projects/p-1/history") return Promise.resolve([CHANGE]);
      if (url === "/api/projects/p-1/notes") return Promise.resolve({ items: [], can_add: false });
      return Promise.resolve(null);
    });
    render(<ProjectHistoryTab projectId="p-1" revision={0} />);
    await screen.findByText("Angelegt");
    expect(screen.queryByRole("textbox", { name: "Notiz" })).toBeNull();
  });
});
