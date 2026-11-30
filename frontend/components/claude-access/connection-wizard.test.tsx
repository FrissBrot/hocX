import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchClaudeOptions: vi.fn(),
  previewClaudeConfig: vi.fn(),
  createClaudeConnection: vi.fn(),
  updateClaudeConnection: vi.fn(),
  searchClaudePhotos: vi.fn(),
}));
const showToast = vi.hoisted(() => vi.fn());

vi.mock("@/lib/claude-access/api", () => api);
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import { ConnectionWizard } from "@/components/claude-access/connection-wizard";
import { defaultProtocolFilter } from "@/lib/claude-access/config";
import type { ClaudeAccessMe, ClaudeConnection } from "@/lib/claude-access/types";

const ME: ClaudeAccessMe = {
  available: true,
  reason: null,
  connector_url: "https://connect.example.ch/mcp",
  areas_allowed: ["protocols"],
  allow_photo_originals: false,
  max_expiry_days: 365,
  default_expiry_days: 90,
  force_name_masking: false,
  max_connections: 3,
  connection_count: 0,
  available_areas: ["protocols", "photos"],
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
  fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
}

describe("ConnectionWizard", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    showToast.mockReset();
    api.fetchClaudeOptions.mockResolvedValue({ templates: [{ id: "t1", name: "Vorstandssitzung" }], albums: [], photo_sources: [], photo_tags: [] });
    api.previewClaudeConfig.mockResolvedValue({ counts: { protocols: 12 }, sample: { protocol_id: "p1", title: "Vorstand 3/2026", markdown: "# Vorstand\n[Name]" } });
  });

  it("walks through name, areas, filters and summary and creates a pending connection", async () => {
    const onSaved = vi.fn();
    api.createClaudeConnection.mockResolvedValue(saved());
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={onSaved} />);

    // Schritt 1: ohne Namen geht es nicht weiter; Enter im Feld sendet das Formular (Weiter)
    expect(screen.getByRole("button", { name: "Weiter" })).toBeDisabled();
    const name = screen.getByRole("textbox", { name: /Name der Verbindung/ });
    fireEvent.change(name, { target: { value: "Vorstand" } });
    fireEvent.submit(name.closest("form")!);

    // Schritt 2: nur die vom Verein erlaubten Bereiche, alle aus
    const heading = await screen.findByRole("heading", { name: "Bereiche" });
    expect(heading).toHaveFocus();
    expect(screen.queryByRole("checkbox", { name: /Fotos/ })).not.toBeInTheDocument();
    const protocols = screen.getByRole("checkbox", { name: /Protokolle/ });
    expect(protocols).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Weiter" })).toBeDisabled();
    fireEvent.click(protocols);
    next();

    // Schritt 3: Filter mit Maskierung (Standard an)
    expect(await screen.findByRole("switch", { name: /Personennamen ausblenden/ })).toBeChecked();
    next();

    // Schritt 4: Vorschau, Hinweis und Einwilligung
    expect(await screen.findByText("12 Protokolle")).toBeInTheDocument();
    expect(screen.getByText(/# Vorstand/)).toBeInTheDocument();
    const create = screen.getByRole("button", { name: "Verbindung anlegen" });
    expect(create).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /gebe diese Daten für meinen Claude-Zugang frei/ }));
    fireEvent.click(create);

    await waitFor(() =>
      expect(api.createClaudeConnection).toHaveBeenCalledWith({
        name: "Vorstand",
        expires_in_days: 90,
        config: { schema_version: 1, protocols: defaultProtocolFilter() },
      }),
    );
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: "c1" }));

    // Schritt «Fertig»: zentrale Connector-URL zum Kopieren und Anleitung
    expect(await screen.findByRole("heading", { name: "Jetzt in Claude verbinden" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "https://connect.example.ch/mcp" })).toBeInTheDocument();
    expect(screen.getByText(/Eigenen Connector hinzufügen/)).toBeInTheDocument();
  });

  it("goes back without losing input", async () => {
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox", { name: /Name der Verbindung/ }), { target: { value: "Fotos" } });
    next();
    await screen.findByRole("heading", { name: "Bereiche" });
    fireEvent.click(screen.getByRole("button", { name: "Zurück" }));
    expect(await screen.findByRole("textbox", { name: /Name der Verbindung/ })).toHaveValue("Fotos");
  });

  it("shows the backend error message as toast and stays on the summary", async () => {
    const { ApiError } = await import("@/lib/api/client");
    api.createClaudeConnection.mockRejectedValue(new ApiError("x", "conflict", 409, { code: "claude_connection_limit", params: { max: 3 } }));
    render(<ConnectionWizard open me={ME} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox", { name: /Name der Verbindung/ }), { target: { value: "X" } });
    next();
    fireEvent.click(await screen.findByRole("checkbox", { name: /Protokolle/ }));
    next();
    await screen.findByRole("switch", { name: /Personennamen ausblenden/ });
    next();
    fireEvent.click(await screen.findByRole("checkbox", { name: /gebe diese Daten/ }));
    fireEvent.click(screen.getByRole("button", { name: "Verbindung anlegen" }));
    await waitFor(() => expect(showToast).toHaveBeenCalledWith("Du hast bereits 3 Verbindungen. Widerrufe zuerst eine.", "error"));
    expect(screen.getByRole("heading", { name: "Zusammenfassung" })).toBeInTheDocument();
  });

  it("edits an existing connection without changing the expiry unless asked", async () => {
    const onClose = vi.fn();
    const existing = saved({ status: "active", effective_status: "active" });
    api.updateClaudeConnection.mockResolvedValue({ ...existing, name: "Vorstand neu" });
    render(<ConnectionWizard open me={{ ...ME, force_name_masking: true }} connection={existing} onClose={onClose} onSaved={vi.fn()} />);
    const name = screen.getByRole("textbox", { name: /Name der Verbindung/ });
    expect(name).toHaveValue("Vorstand");
    fireEvent.change(name, { target: { value: "Vorstand neu" } });
    next();
    next();
    const mask = await screen.findByRole("switch", { name: /Personennamen ausblenden/ });
    expect(mask).toBeDisabled();
    next();
    fireEvent.click(await screen.findByRole("checkbox", { name: /gebe diese Daten/ }));
    fireEvent.click(screen.getByRole("button", { name: "Änderungen speichern" }));
    await waitFor(() =>
      expect(api.updateClaudeConnection).toHaveBeenCalledWith("c1", { name: "Vorstand neu", config: { schema_version: 1, protocols: defaultProtocolFilter() } }),
    );
    expect(onClose).toHaveBeenCalled();
  });

  it("closes with Escape like every dialog", () => {
    const onClose = vi.fn();
    render(<ConnectionWizard open me={ME} onClose={onClose} onSaved={vi.fn()} />);
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});
