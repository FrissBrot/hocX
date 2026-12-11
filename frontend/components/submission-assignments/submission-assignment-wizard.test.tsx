import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SubmissionAssignmentWizard } from "./submission-assignment-wizard";
import type { SubmissionLink, SubmissionPreview } from "@/types/api";

const browserApiFetchMock = vi.hoisted(() => vi.fn());
const showToastMock = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

vi.mock("@/contexts/toast-context", () => ({
  useToast: () => showToastMock,
}));

const link: SubmissionLink = {
  id: "link-1",
  name: "Mitglieder",
  is_default: true,
  token: "tok",
  url: "https://abgabe.example.test/org",
  assignment_count: 0,
  created_at: "2026-09-19T10:00:00Z",
};

const preview: SubmissionPreview = {
  element_count: 9,
  samples: [{ label: "Sommerfest", window_start: "2026-09-12", window_end: "2026-09-26" }],
  responsible_sources: [
    { key: "leadership_ids", title: null, filled: 9 },
    { key: "spezial1_ids", title: null, filled: 0 },
  ],
  people: 3,
  cannot_submit: 1,
  cannot_submit_names: ["Nico Beispiel"],
};

function renderWizard(onCreated = vi.fn()) {
  render(
    <SubmissionAssignmentWizard
      open
      onClose={vi.fn()}
      onCreated={onCreated}
      tenantName={null}
      links={[link]}
      availableLists={[]}
      availableTags={["Teamanlass"]}
      availableCycleConfigs={[]}
      availableEvents={[{ tag: "Teamanlass" }]}
    />,
  );
  return onCreated;
}

async function flushPreview() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(400);
  });
}

describe("SubmissionAssignmentWizard", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockImplementation((path: string) =>
      Promise.resolve(
        path.endsWith("/preview")
          ? preview
          : path === "/api/submission-assignments"
            ? { id: "new-1", title: "Anlassberichte", access_mode: "internal", link_ids: [] }
            : {},
      ),
    );
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("führt «nur intern» bis zum Erstellen, mit Vorschau, Personenfeld und Warnung", async () => {
    const onCreated = renderWizard();
    const next = () => screen.getByRole("button", { name: "Weiter" });
    expect(next()).toBeDisabled();

    fireEvent.click(screen.getByRole("radio", { name: /Bericht nach jedem Anlass/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Nur intern \(über Pendenzen\)/ }));
    fireEvent.change(screen.getByLabelText("Titel"), { target: { value: "Anlassberichte" } });
    expect(next()).toBeEnabled();
    fireEvent.click(next());

    // Schritt 2: Tag wählen, Vorschau lädt, Personenfeld mit Einträgen wird vorgewählt
    expect(next()).toBeDisabled();
    fireEvent.click(screen.getByRole("radio", { name: /Teamanlass/ }));
    await flushPreview();
    expect(await screen.findByText(/9 Anlässe bekommen je ein eigenes Abgabefeld/)).toBeInTheDocument();
    expect(screen.getByText("Sommerfest")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /9 Einträge gefüllt/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByRole("radio", { name: /Niemand Bestimmtes/ })).not.toBeInTheDocument();
    fireEvent.click(next());

    // Schritt 3: Vorlage hat «rund um den Anlass» gesetzt; im Link-Modus gäbe es die Link-Auswahl
    expect(screen.getByRole("radio", { name: /Rund um den Anlass/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: "Weitere Einstellungen" }));
    expect(screen.queryByText("Erreichbar über")).not.toBeInTheDocument();
    fireEvent.click(next());

    // Schritt 4: Zusammenfassung und Warnung zu Personen ohne Login
    await flushPreview();
    expect(screen.getByText(/Nur intern: Es gibt keinen Link\./)).toBeInTheDocument();
    expect(screen.getByText(/kein Login haben: Nico Beispiel/)).toBeInTheDocument();
    // Vorschau der Pendenz (nur intern, Design «Abgaben neu»), keine Abgabeseite
    expect(screen.getByRole("img", { name: "Vorschau der Pendenz" })).toHaveTextContent("Anlassberichte: Sommerfest");
    expect(screen.queryByRole("img", { name: "Vorschau der Abgabeseite" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Abgabe erstellen" }));
    await act(async () => {
      await vi.runOnlyPendingTimersAsync();
    });

    const createCall = browserApiFetchMock.mock.calls.find(([path, init]) => path === "/api/submission-assignments" && init?.method === "POST");
    expect(createCall).toBeDefined();
    const body = JSON.parse(createCall![1].body as string);
    expect(body).toMatchObject({
      title: "Anlassberichte", public_slug: "anlassberichte", source_type: "events", tag_filter: "Teamanlass",
      responsible_participant_source: "leadership_ids", access_mode: "internal", link_ids: [], owner_access: "off",
      offset_days_before: 0, offset_days_after: 14,
    });
    expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ id: "new-1" }));
  });

  it("bietet im Link-Modus «Niemand Bestimmtes» und die Standard-Links an", async () => {
    renderWizard();
    fireEvent.click(screen.getByRole("radio", { name: /Intern und über einen Link/ }));
    fireEvent.change(screen.getByLabelText("Titel"), { target: { value: "Fotos" } });
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    fireEvent.click(screen.getByRole("radio", { name: /Teamanlass/ }));
    await flushPreview();
    expect(await screen.findByRole("radio", { name: "Niemand Bestimmtes" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    fireEvent.click(screen.getByRole("button", { name: "Weitere Einstellungen" }));
    expect(screen.getByRole("button", { name: /Mitglieder/ })).toHaveAttribute("aria-pressed", "true");

    // «Prüfen»: Vorschau der Abgabeseite; «Etwas ändern» führt zurück zum ersten Schritt
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByRole("img", { name: "Vorschau der Abgabeseite" })).toHaveTextContent("Sommerfest");
    fireEvent.click(screen.getByRole("button", { name: "Etwas ändern" }));
    expect(screen.getByRole("heading", { name: "Was möchtest du sammeln?" })).toBeInTheDocument();
  });
});
