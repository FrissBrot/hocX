import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ParticipantSummary } from "@/types/api";

const api = vi.hoisted(() => vi.fn());
const confirm = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

import { countAssignmentChanges, matchesParticipantSearch, TemplateParticipantsModal } from "./template-participants-modal";

const person = (id: string, first: string, last: string, email: string | null, isActive = true): ParticipantSummary => ({
  id, tenant_id: "t", first_name: first, last_name: last, display_name: `${first} ${last}`, email,
  is_active: isActive, joined_at: null, left_at: null, created_at: "", updated_at: "",
});

const people = [
  person("a", "Anna", "Bucher", "anna@example.ch"),
  person("b", "Beat", "Gisler", "beat@example.ch"),
  person("c", "Carla", "Imhof", null),
  person("h", "Hanna", "Vogel", "hanna@example.ch"),
];

function renderModal(onClose = vi.fn(), onSaved = vi.fn()) {
  render(
    <TemplateParticipantsModal
      open
      templateId="tpl"
      availableParticipants={people}
      assignments={[{ participant_id: "a", exclude_from_attendance: false }, { participant_id: "h", exclude_from_attendance: true }]}
      onClose={onClose}
      onSaved={onSaved}
    />
  );
  return { onClose, onSaved };
}

const rows = () => screen.getAllByRole("listitem");

describe("Teilnehmende wählen (Vorlage)", () => {
  beforeEach(() => {
    api.mockReset();
    confirm.mockReset();
  });

  it("Hilfsfunktionen: Suche über Name/E-Mail, Änderungen je Person", () => {
    expect(matchesParticipantSearch(people[0], "BUCH")).toBe(true);
    expect(matchesParticipantSearch(people[0], "anna@")).toBe(true);
    expect(matchesParticipantSearch(people[2], "xyz")).toBe(false);
    expect(
      countAssignmentChanges(
        [{ participant_id: "a", exclude_from_attendance: false }, { participant_id: "b", exclude_from_attendance: false }],
        [{ participant_id: "a", exclude_from_attendance: true }, { participant_id: "c", exclude_from_attendance: false }]
      )
    ).toBe(3);
  });

  it("filtert nach Auswahl, zeigt Zahlen und den leeren Zustand der Suche", () => {
    renderModal();
    expect(screen.getByRole("dialog", { name: "Teilnehmende wählen" })).toBeTruthy();
    expect(rows()).toHaveLength(4);
    expect(screen.getByRole("tab", { name: /Ausgewählt\s*2/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Nicht ausgewählt/ }));
    expect(rows().map((row) => row.textContent)).toEqual([expect.stringContaining("Beat"), expect.stringContaining("Carla")]);
    expect(screen.getByText("keine E-Mail")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Alle/ }));
    fireEvent.change(screen.getByPlaceholderText("Name oder E-Mail suchen"), { target: { value: "xyz" } });
    expect(screen.getByText("Niemand gefunden")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Suche zurücksetzen" }));
    expect(rows()).toHaveLength(4);
  });

  it("Filter per Pfeiltaste und Anwesenheit als Umschalter", () => {
    renderModal();
    const all = screen.getByRole("tab", { name: /Alle/ });
    all.focus();
    fireEvent.keyDown(all, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: /Ausgewählt/ }).getAttribute("aria-selected")).toBe("true");
    const hanna = screen.getByRole("button", { name: "Hanna Vogel in der Anwesenheitskontrolle" });
    expect(hanna.getAttribute("aria-pressed")).toBe("false");
    expect(hanna.textContent).toContain("Ohne Anwesenheit");
    fireEvent.click(hanna);
    expect(hanna.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("1 Änderung")).toBeTruthy();
  });

  it("wirkt mit «Alle sichtbaren auswählen» nur auf die gefilterte Liste und speichert per PUT", async () => {
    api.mockResolvedValueOnce({});
    const { onSaved } = renderModal();
    fireEvent.change(screen.getByPlaceholderText("Name oder E-Mail suchen"), { target: { value: "beat" } });
    fireEvent.click(screen.getByRole("button", { name: "Alle sichtbaren auswählen" }));
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(api).toHaveBeenCalled());
    expect(api.mock.calls[0][0]).toBe("/api/templates/tpl/participants");
    expect(JSON.parse(api.mock.calls[0][1].body).participants).toEqual([
      { participant_id: "a", exclude_from_attendance: false },
      { participant_id: "h", exclude_from_attendance: true },
      { participant_id: "b", exclude_from_attendance: false },
    ]);
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it("fragt beim Schliessen mit Änderungen nach und bleibt offen bei «Weiter bearbeiten»", async () => {
    confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const { onClose } = renderModal();
    const anna = rows()[0];
    fireEvent.click(within(anna).getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toMatchObject({ title: "Änderungen verwerfen?", cancelLabel: "Weiter bearbeiten", tone: "danger" });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});
