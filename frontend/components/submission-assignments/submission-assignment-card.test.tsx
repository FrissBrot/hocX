import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SubmissionAssignment } from "@/types/api";
import { SubmissionAssignmentCard } from "./submission-assignment-card";

// Karte nach Design «hocX Abgaben Karten» (1.17): ganze Karte öffnet, «Link kopieren» als Symbol
// mit Häkchen, Zugang «Mit Link»/«Nur intern» im Fuss, Hinweis-Knopf öffnet nicht die Abgabe.

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function assignment(overrides: Partial<SubmissionAssignment> = {}): SubmissionAssignment {
  return {
    id: "a1", title: "Berichte Anlässe 26/27", source_type: "events", allowed_file_types: [".pdf"],
    completed_at: null, access_mode: "link", tag_filter: "Anlass", offset_days_before: 0, offset_days_after: 14,
    ...overrides,
  } as SubmissionAssignment;
}

function renderCard(props: Partial<Parameters<typeof SubmissionAssignmentCard>[0]> = {}) {
  const handlers = { onOpen: vi.fn(), onCopyLink: vi.fn(async () => true), onEdit: vi.fn(), onDelete: vi.fn() };
  render(
    <SubmissionAssignmentCard
      assignment={assignment()}
      summary={undefined}
      line="Für jeden Anlass mit Tag «Anlass» · jeweils bis 14 Tage danach"
      canManage
      publicUrl="https://upload.example.com/tok"
      {...handlers}
      {...props}
    />,
  );
  return { ...handlers, ...props };
}

describe("SubmissionAssignmentCard (Abgaben Karten, 1.17)", () => {
  it("Klick auf die Karte öffnet; Titel bleibt der Knopf für die Tastatur", () => {
    const { onOpen } = renderCard();
    fireEvent.click(screen.getByText("Für jeden Anlass mit Tag «Anlass» · jeweils bis 14 Tage danach"));
    expect(onOpen).toHaveBeenCalledTimes(1);
    const title = screen.getByRole("button", { name: "Berichte Anlässe 26/27" });
    fireEvent.click(title);
    expect(onOpen).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: "Öffnen: Berichte Anlässe 26/27" }));
    expect(onOpen).toHaveBeenCalledTimes(3);
  });

  it("«Link kopieren» als Symbol: kopiert ohne zu öffnen, wird 2 s zum Häkchen «Link kopiert»", async () => {
    vi.useFakeTimers();
    const { onOpen, onCopyLink } = renderCard();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Link kopieren: Berichte Anlässe 26/27" }));
    });
    expect(onCopyLink).toHaveBeenCalledWith("https://upload.example.com/tok");
    expect(onOpen).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Link kopiert" })).toHaveClass("subm-card-copy-done");
    act(() => { vi.advanceTimersByTime(2000); });
    expect(screen.getByRole("button", { name: "Link kopieren: Berichte Anlässe 26/27" })).not.toHaveClass("subm-card-copy-done");
  });

  it("fehlgeschlagenes Kopieren zeigt kein Häkchen", async () => {
    renderCard({ onCopyLink: vi.fn(async () => false) });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Link kopieren: Berichte Anlässe 26/27" }));
    });
    expect(screen.queryByRole("button", { name: "Link kopiert" })).toBeNull();
  });

  it("Aktionsmenü öffnet nicht die Abgabe", () => {
    const { onOpen } = renderCard();
    fireEvent.click(screen.getByRole("button", { name: "Weitere Aktionen zu «Berichte Anlässe 26/27»" }));
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("Fuss nennt den Zugang: «Mit Link» bzw. «Nur intern» (dann ohne Kopieren)", () => {
    renderCard();
    expect(screen.getByText("Mit Link")).toHaveClass("badge");
    cleanup();
    renderCard({ assignment: assignment({ access_mode: "internal" }), publicUrl: null });
    expect(screen.getByText("Nur intern")).toHaveClass("badge");
    expect(screen.queryByRole("button", { name: /Link kopieren/ })).toBeNull();
  });

  it("ohne Verwalten weder Kopieren noch Aktionsmenü", () => {
    renderCard({ canManage: false });
    expect(screen.queryByRole("button", { name: /Link kopieren/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Weitere Aktionen/ })).toBeNull();
  });

  it("Knopf im Hinweis öffnet nicht die Abgabe", () => {
    const edit = vi.fn();
    const { onOpen } = renderCard({
      boxHint: (
        <div data-testid="submission-box-hint">
          <button type="button" className="subm-card-hint-link" onClick={edit}>Zeitfenster bearbeiten</button>
        </div>
      ),
    });
    fireEvent.click(within(screen.getByTestId("submission-box-hint")).getByRole("button", { name: "Zeitfenster bearbeiten" }));
    expect(edit).toHaveBeenCalled();
    expect(onOpen).not.toHaveBeenCalled();
  });
});
