import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchClaudeOptions: vi.fn(),
  previewClaudeConfig: vi.fn(),
  createClaudeConnection: vi.fn(),
  updateClaudeConnection: vi.fn(),
  prepareClaudeConnection: vi.fn(),
  fetchClaudeConnectionStatus: vi.fn(),
  searchClaudePhotos: vi.fn(),
  searchClaudeDocuments: vi.fn(),
}));
const showToast = vi.hoisted(() => vi.fn());

vi.mock("@/lib/claude-access/api", () => api);
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import { ConnectionWizard } from "@/components/claude-access/connection-wizard";
import { ApiError } from "@/lib/api/client";
import { defaultProtocolFilter, defaultTodoFilter } from "@/lib/claude-access/config";
import type { ClaudeAccessMe, ClaudeConnection } from "@/lib/claude-access/types";

const ME: ClaudeAccessMe = {
  available: true,
  reason: null,
  connector_url: "https://connect.example.ch/mcp",
  areas_allowed: ["protocols", "todos"],
  allow_photo_originals: false,
  max_expiry_days: 365,
  default_expiry_days: 90,
  force_name_masking: false,
  max_connections: 3,
  connection_count: 0,
  available_areas: ["protocols", "photos", "todos"],
  limits: { calls_per_minute: 60, calls_per_day: 1000, images_per_day: 300, originals_per_day: 30, text_chars_per_day: 20_000_000 },
};

function saved(overrides: Partial<ClaudeConnection> = {}): ClaudeConnection {
  return {
    id: "c1",
    name: "Vorstand",
    status: "pending",
    effective_status: "pending",
    restriction_reasons: [],
    summary: { areas: ["protocols"] },
    config: { schema_version: 1, protocols: defaultProtocolFilter() },
    created_at: "2026-11-29T10:00:00Z",
    pending_until: "2026-11-29T10:30:00Z",
    authorized_at: null,
    expires_at: "2027-02-27T10:00:00Z",
    last_used_at: null,
    revoked_at: null,
    revoke_reason: null,
    client_host: null,
    ...overrides,
  };
}

function next() {
  fireEvent.click(screen.getByRole("button", { name: /^(Weiter|Verbindung anlegen|Änderungen speichern)$/ }));
}

/** Schritt «Eingrenzen»: in jedem Bereich «Alle … freigeben» einschalten (Standard ist «nichts») */
async function releaseAll() {
  await screen.findAllByRole("region");
  for (const toggle of screen.getAllByRole("switch", { name: /^Alle .* freigeben/ })) fireEvent.click(toggle);
}

/** Debounce der Live-Vorschau abwarten (echte Timer, kurz) */
async function flushPreview() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 500));
  });
}

describe("ConnectionWizard", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    showToast.mockReset();
    api.fetchClaudeOptions.mockResolvedValue({ templates: [{ id: "t1", name: "Vorstandssitzung" }], albums: [], photo_sources: [], photo_tags: [], todo_tags: [] });
    api.previewClaudeConfig.mockImplementation((config: Record<string, unknown>) =>
      Promise.resolve({ counts: { ...(config.protocols ? { protocols: 41 } : {}), ...(config.todos ? { todos: 28 } : {}) }, sample: null }));
  });
  afterEach(() => vi.useRealTimers());

  it("walks through purpose, areas, filters and review with a preset and creates a pending connection", async () => {
    const onSaved = vi.fn();
    api.createClaudeConnection.mockResolvedValue(saved({ pending_until: new Date(Date.now() + 30 * 60 * 1000).toISOString() }));
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={onSaved} />);

    // Schritt 1: Vorlage «Protokolle zusammenfassen» ist vorgewählt und schlägt einen Namen vor
    expect(screen.getByRole("heading", { name: "Wofür ist die Verbindung?" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Protokolle zusammenfassen/ })).toBeChecked();
    const name = screen.getByRole("textbox", { name: /Name der Verbindung/ });
    expect(name).toHaveValue("Protokolle");
    expect(screen.getByRole("radio", { name: "90 Tage" })).toBeChecked();
    // Ohne Namen: Weiter bleibt bedienbar, erklärt aber, was fehlt
    fireEvent.change(name, { target: { value: "" } });
    next();
    expect(screen.getByRole("status")).toHaveTextContent("Gib der Verbindung einen Namen.");
    fireEvent.change(name, { target: { value: "Vorstand" } });
    fireEvent.submit(name.closest("form")!);

    // Schritt 2: Bereiche der Vorlage gewählt, nicht erlaubte als Hinweis
    const heading = await screen.findByRole("heading", { name: "Was darf Claude lesen?" });
    expect(heading).toHaveFocus();
    expect(screen.getByRole("checkbox", { name: /Protokolle/ })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Pendenzen/ })).toBeChecked();
    expect(screen.queryByRole("checkbox", { name: /Fotos/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Fotos hat deine Organisation für Claude nicht freigegeben/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: /Pendenzen/ }));
    // Live-Vorschau aus echten Zahlen (nur Zählmodus)
    await flushPreview();
    const preview = screen.getByRole("complementary", { name: "Was Claude sehen würde" });
    await waitFor(() => expect(within(preview).getByText("41")).toBeInTheDocument());
    expect(api.previewClaudeConfig).toHaveBeenLastCalledWith({ schema_version: 1, protocols: defaultProtocolFilter() }, { countsOnly: true });
    expect(within(preview).getByText("Protokoll-Entwürfe")).toBeInTheDocument();
    next();

    // Schritt 3: Standard «nichts» - ohne Auswahl geht es nicht weiter
    expect(await screen.findByRole("switch", { name: /Personennamen ausblenden/ })).toBeChecked();
    const section = screen.getByRole("region", { name: "Protokolle" });
    expect(within(section).getByText(/Noch nichts freigegeben/)).toBeInTheDocument();
    expect(within(section).getByRole("switch", { name: /^Alle Vorlagen freigeben/ })).not.toBeChecked();
    next();
    expect(document.getElementById("claude-wizard-hint")).toHaveTextContent("Wähle bei Protokolle aus, was Claude sehen darf");
    expect(screen.getByRole("heading", { name: "Eingrenzen" })).toBeInTheDocument();
    // Ausdrückliche Freigabe: eine Vorlage
    fireEvent.click(within(section).getByRole("button", { name: "Vorstandssitzung" }));
    expect(within(section).queryByText(/Noch nichts freigegeben/)).not.toBeInTheDocument();
    expect(section).toHaveTextContent("41 Protokolle");
    next();

    // Schritt 4: Zusammenfassung, Hinweis bestätigen
    expect(await screen.findByRole("heading", { name: "Prüfen und freigeben" })).toBeInTheDocument();
    expect(screen.getByText("Nur lesen")).toBeInTheDocument();
    expect(screen.getAllByText("Nur abgeschlossene Protokolle, nie Entwürfe").length).toBeGreaterThan(0);
    next();
    expect(screen.getByRole("status")).toHaveTextContent("Bestätige zuerst den Hinweis.");
    expect(api.createClaudeConnection).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("checkbox", { name: /gebe diese Daten für meinen Claude-Zugang frei/ }));
    next();

    await waitFor(() =>
      expect(api.createClaudeConnection).toHaveBeenCalledWith(
        { name: "Vorstand", expires_in_days: 90, config: { schema_version: 1, protocols: { ...defaultProtocolFilter(), template_ids: ["t1"] } } },
        expect.stringMatching(/gibt Daten frei/),
      ),
    );
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: "c1" }));

    // Schritt 5: Connector-Adresse und Warten auf Claude
    expect(await screen.findByRole("heading", { name: "In Claude verbinden" })).toBeInTheDocument();
    expect(screen.getByText("https://connect.example.ch/mcp")).toBeInTheDocument();
    expect(screen.getByText("Warte auf Claude.")).toBeInTheDocument();
    expect(screen.getByText("Eigenen Connector hinzufügen")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Zurück" })).not.toBeInTheDocument();
  });

  it("notices by itself when Claude is connected (polling the status)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const until = new Date(Date.now() + 30 * 60 * 1000).toISOString();
    const onSaved = vi.fn();
    api.createClaudeConnection.mockResolvedValue(saved({ pending_until: until }));
    api.fetchClaudeConnectionStatus
      .mockResolvedValueOnce({ id: "c1", status: "pending", effective_status: "pending", restriction_reasons: [], pending_until: until, authorized_at: null, expires_at: null, client_host: null })
      .mockResolvedValue({ id: "c1", status: "active", effective_status: "active", restriction_reasons: [], pending_until: null, authorized_at: new Date().toISOString(), expires_at: null, client_host: "claude.ai" });
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={onSaved} />);
    next();
    await screen.findByRole("heading", { name: "Was darf Claude lesen?" });
    next();
    await screen.findByRole("region", { name: "Protokolle" });
    await releaseAll();
    next();
    fireEvent.click(await screen.findByRole("checkbox", { name: /gebe diese Daten/ }));
    next();
    await screen.findByText("Warte auf Claude.");
    expect(await screen.findByText(/^Noch \d+:\d\d bereit$/)).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(4100);
    });
    expect(api.fetchClaudeConnectionStatus).toHaveBeenCalledWith("c1");
    await act(async () => {
      vi.advanceTimersByTime(4100);
    });
    expect(await screen.findByRole("heading", { name: "Verbunden" })).toBeInTheDocument();
    expect(screen.getByText(/Claude kann jetzt die freigegebenen Daten lesen/)).toBeInTheDocument();
    // Liste im Profil neu laden
    expect(onSaved).toHaveBeenLastCalledWith(null);
    // Danach wird nicht weiter abgefragt
    const calls = api.fetchClaudeConnectionStatus.mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });
    expect(api.fetchClaudeConnectionStatus.mock.calls.length).toBe(calls);
  });

  it("offers «Neu vorbereiten» when the 30-minute window has run out", async () => {
    const expired = saved({ pending_until: new Date(Date.now() - 60_000).toISOString() });
    api.createClaudeConnection.mockResolvedValue(expired);
    api.prepareClaudeConnection.mockResolvedValue(saved({ pending_until: new Date(Date.now() + 30 * 60 * 1000).toISOString() }));
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={vi.fn()} />);
    next();
    await screen.findByRole("heading", { name: "Was darf Claude lesen?" });
    next();
    await screen.findByRole("region", { name: "Protokolle" });
    await releaseAll();
    next();
    fireEvent.click(await screen.findByRole("checkbox", { name: /gebe diese Daten/ }));
    next();
    expect(await screen.findByText(/Zeitfenster ist abgelaufen/)).toBeInTheDocument();
    expect(api.fetchClaudeConnectionStatus).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Neu vorbereiten" }));
    await waitFor(() => expect(api.prepareClaudeConnection).toHaveBeenCalledWith("c1", expect.stringMatching(/gibt Daten frei/)));
    expect(await screen.findByText("Warte auf Claude.")).toBeInTheDocument();
  });

  it("goes back without losing input", async () => {
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox", { name: /Name der Verbindung/ }), { target: { value: "Fotos" } });
    next();
    await screen.findByRole("heading", { name: "Was darf Claude lesen?" });
    fireEvent.click(screen.getByRole("button", { name: "Zurück" }));
    expect(await screen.findByRole("textbox", { name: /Name der Verbindung/ })).toHaveValue("Fotos");
  });

  it("jumps from the review straight to the area's filters with «Ändern»", async () => {
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={vi.fn()} />);
    next();
    await screen.findByRole("heading", { name: "Was darf Claude lesen?" });
    next();
    await screen.findByRole("region", { name: "Pendenzen" });
    await releaseAll();
    next();
    fireEvent.click(await screen.findByRole("button", { name: "Pendenzen ändern" }));
    const title = await screen.findByRole("heading", { name: "Pendenzen" });
    await waitFor(() => expect(title).toHaveFocus());
  });

  it("keeps a typed name when switching the preset", async () => {
    render(<ConnectionWizard open me={{ ...ME, areas_allowed: ["protocols", "todos", "events", "files"] }} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("radio", { name: /Lager planen/ }));
    expect(screen.getByRole("textbox", { name: /Name der Verbindung/ })).toHaveValue("Lagerplanung");
    fireEvent.change(screen.getByRole("textbox", { name: /Name der Verbindung/ }), { target: { value: "Sommerlager" } });
    fireEvent.click(screen.getByRole("radio", { name: /Protokolle zusammenfassen/ }));
    expect(screen.getByRole("textbox", { name: /Name der Verbindung/ })).toHaveValue("Sommerlager");
    next();
    expect(await screen.findByRole("checkbox", { name: /Protokolle/ })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Termine/ })).not.toBeChecked();
  });

  it("shows the backend error message as toast and stays on the review", async () => {
    const { ApiError } = await import("@/lib/api/client");
    api.createClaudeConnection.mockRejectedValue(new ApiError("x", "conflict", 409, { code: "claude_connection_limit", params: { max: 3 } }));
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={vi.fn()} />);
    next();
    await screen.findByRole("heading", { name: "Was darf Claude lesen?" });
    next();
    await screen.findByRole("region", { name: "Protokolle" });
    await releaseAll();
    next();
    fireEvent.click(await screen.findByRole("checkbox", { name: /gebe diese Daten/ }));
    next();
    await waitFor(() => expect(showToast).toHaveBeenCalledWith("Du hast bereits 3 Verbindungen. Widerrufe zuerst eine.", "error"));
    expect(screen.getByRole("heading", { name: "Prüfen und freigeben" })).toBeInTheDocument();
  });

  it("edits an existing connection without changing the expiry unless asked", async () => {
    const onClose = vi.fn();
    // Gespeichert ohne Maskierung, der Verein verlangt sie inzwischen: beim Speichern wieder an
    const existing = saved({ status: "active", effective_status: "active",
      config: { schema_version: 1, protocols: { ...defaultProtocolFilter(), template_ids: ["t1"], mask_names: false },
        todos: { ...defaultTodoFilter(), all_todos: true, mask_names: false } } });
    api.updateClaudeConnection.mockResolvedValue({ ...existing, name: "Vorstand neu" });
    render(<ConnectionWizard open me={{ ...ME, force_name_masking: true }} connection={existing} onClose={onClose} onSaved={vi.fn()} />);
    expect(screen.getByRole("dialog", { name: "Verbindung ändern" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Eigene Auswahl/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Unverändert" })).toBeChecked();
    const name = screen.getByRole("textbox", { name: /Name der Verbindung/ });
    expect(name).toHaveValue("Vorstand");
    fireEvent.change(name, { target: { value: "Vorstand neu" } });
    next();
    await screen.findByRole("heading", { name: "Was darf Claude lesen?" });
    next();
    await screen.findByRole("region", { name: "Protokolle" });
    // Vom Verein erzwungen: kein Schalter, sondern «Immer» (je Bereich), nicht abschaltbar
    expect(screen.queryByRole("switch", { name: /Personennamen ausblenden/ })).not.toBeInTheDocument();
    expect(screen.getAllByText("Immer")).toHaveLength(2);
    next();
    expect(await screen.findByRole("heading", { name: "Prüfen und speichern" })).toBeInTheDocument();
    expect(screen.queryByText(/bestätigst du deine Anmeldung/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: /gebe diese Daten/ }));
    next();
    await waitFor(() =>
      expect(api.updateClaudeConnection).toHaveBeenCalledWith(
        "c1",
        { name: "Vorstand neu", config: { schema_version: 1, protocols: { ...defaultProtocolFilter(), template_ids: ["t1"] }, todos: { ...defaultTodoFilter(), all_todos: true } } },
        expect.any(String),
      ),
    );
    expect(onClose).toHaveBeenCalled();
  });

  describe("Erweitern speichern (Bugfix 1.12: nie still)", () => {
    // Verbindung von vor 1.10.2: kein exclude_cloud_imports gespeichert (Server: blockiert)
    const legacy = () => saved({ status: "active", effective_status: "active", summary: { areas: ["photos"] },
      config: { schema_version: 1, photos: { album_ids: [], file_ids: [], all_photos: true, sources: [], tags_any: [], date_from: null, date_to: null,
        allow_originals: false } as never } });
    const PHOTO_ME = { ...ME, areas_allowed: ["photos"] as ClaudeAccessMe["areas_allowed"] };
    const stepUpError = () => new ApiError("Bitte bestätige zuerst deine Identität", "auth", 403, { code: "step_up_required", message: "x", max_age_minutes: 10 });

    async function toCloudSwitch() {
      next();
      await screen.findByRole("heading", { name: "Was darf Claude lesen?" });
      next();
      return screen.findByRole("switch", { name: /Cloud-Importe/ });
    }

    async function releaseCloudAndSave() {
      fireEvent.click(await toCloudSwitch());
      next();
      fireEvent.click(await screen.findByRole("checkbox", { name: /gebe diese Daten/ }));
      next();
    }

    it("zeigt fehlende Cloud-Freigabe wie der Server als blockiert und sendet die Freigabe ausdrücklich", async () => {
      api.updateClaudeConnection.mockResolvedValue(legacy());
      render(<ConnectionWizard open me={PHOTO_ME} connection={legacy()} onClose={vi.fn()} onSaved={vi.fn()} />);
      const cloud = await toCloudSwitch();
      expect(cloud).not.toBeChecked();
      expect(screen.getByText(/Cloud-Importe: blockiert/)).toBeInTheDocument();
      fireEvent.click(cloud);
      next();
      fireEvent.click(await screen.findByRole("checkbox", { name: /gebe diese Daten/ }));
      next();
      await waitFor(() => expect(api.updateClaudeConnection).toHaveBeenCalled());
      expect(api.updateClaudeConnection.mock.calls[0][1].config.photos.exclude_cloud_imports).toBe(false);
    });

    it("403 step_up_required ohne Bestätigung (kein Dialog/abgebrochen): bleibende Meldung, Editor bleibt offen, Erneut speichert", async () => {
      const onClose = vi.fn();
      const onSaved = vi.fn();
      const server = { ...legacy(), config: { ...legacy().config, photos: { ...legacy().config.photos!, exclude_cloud_imports: false } } };
      api.updateClaudeConnection.mockRejectedValueOnce(stepUpError()).mockResolvedValueOnce(server);
      render(<ConnectionWizard open me={PHOTO_ME} connection={legacy()} onClose={onClose} onSaved={onSaved} />);
      await releaseCloudAndSave();

      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("Nicht gespeichert – bitte mit Passkey oder Code bestätigen.");
      expect(onClose).not.toHaveBeenCalled();
      expect(onSaved).not.toHaveBeenCalled();
      expect(screen.getByRole("dialog", { name: "Verbindung ändern" })).toBeInTheDocument();
      const retry = screen.getByRole("button", { name: "Bestätigen und speichern" });
      await waitFor(() => expect(retry).toHaveFocus());
      // bleibt stehen (kein flüchtiger Toast allein)
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
      expect(screen.getByRole("alert")).toBeInTheDocument();

      fireEvent.click(retry);
      await waitFor(() => expect(onClose).toHaveBeenCalled());
      expect(api.updateClaudeConnection).toHaveBeenCalledTimes(2);
      // Liste übernimmt die Antwort des Servers, nicht den lokalen Stand
      expect(onSaved).toHaveBeenCalledWith(server);
    });

    it("anderer Fehler: Meldung mit Grund bleibt im Editor, dazu Toast", async () => {
      api.updateClaudeConnection.mockRejectedValueOnce(new ApiError("Verbindung beendet", "conflict", 409, { code: "claude_connection_ended", message: "Verbindung beendet" }));
      render(<ConnectionWizard open me={PHOTO_ME} connection={legacy()} onClose={vi.fn()} onSaved={vi.fn()} />);
      await releaseCloudAndSave();
      expect(await screen.findByRole("alert")).toHaveTextContent(/^Nicht gespeichert: /);
      expect(screen.getByRole("button", { name: "Erneut speichern" })).toBeInTheDocument();
      expect(showToast).toHaveBeenCalledWith(expect.any(String), "error");
      // Hinweis wieder abgewählt: Meldung weg, ohne Bestätigung wird nicht gespeichert
      fireEvent.click(screen.getByRole("checkbox", { name: /gebe diese Daten/ }));
      expect(screen.queryByRole("button", { name: "Erneut speichern" })).not.toBeInTheDocument();
      next();
      expect(screen.getByRole("status")).toHaveTextContent("Bestätige zuerst den Hinweis.");
      expect(api.updateClaudeConnection).toHaveBeenCalledTimes(1);
    });

    it("Erfolg: schliesst und meldet die Antwort des Servers", async () => {
      const onClose = vi.fn();
      const onSaved = vi.fn();
      const server = legacy();
      api.updateClaudeConnection.mockResolvedValueOnce(server);
      render(<ConnectionWizard open me={PHOTO_ME} connection={legacy()} onClose={onClose} onSaved={onSaved} />);
      await releaseCloudAndSave();
      await waitFor(() => expect(onClose).toHaveBeenCalled());
      expect(onSaved).toHaveBeenCalledWith(server);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  it("closes with Escape like every dialog", () => {
    const onClose = vi.fn();
    render(<ConnectionWizard open me={ME} onClose={onClose} onSaved={vi.fn()} />);
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});
