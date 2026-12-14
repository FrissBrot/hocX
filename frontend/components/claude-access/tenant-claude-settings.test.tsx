import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  saveClaudeTenantSettings: vi.fn(),
  setClaudeTenantUserState: vi.fn(),
  revokeClaudeTenantConnection: vi.fn(),
  fetchClaudeTenantUsers: vi.fn(),
  fetchClaudeTenantLog: vi.fn(),
}));
const showToast = vi.hoisted(() => vi.fn());
const confirm = vi.hoisted(() => vi.fn());

vi.mock("@/lib/claude-access/api", () => api);
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

import { TenantClaudeSettings, widensAccess } from "@/components/claude-access/tenant-claude-settings";
import type { ClaudeTenantConnection, ClaudeTenantSettings, ClaudeTenantUser } from "@/lib/claude-access/types";

const SETTINGS: ClaudeTenantSettings = {
  feature_booked: true,
  platform_enabled: true,
  enabled: false,
  areas: { protocols: false, photos: false },
  allow_photo_originals: false,
  user_mode: "only_listed",
  max_expiry_days: 365,
  force_name_masking: false,
  acknowledged_at: null,
  updated_at: null,
  updated_by_name: null,
  available_areas: ["protocols", "photos"],
  connector_url: "https://connect.example.ch/mcp",
  limits: { calls_per_minute: 60, calls_per_day: 1000, images_per_day: 300, originals_per_day: 30, text_chars_per_day: 20_000_000 },
};

const USER: ClaudeTenantUser = {
  id: "u1",
  display_name: "Anna Muster",
  email: "anna@example.com",
  state: "default",
  effective: false,
  connection_count: 1,
  active_connection_count: 1,
};

const CONNECTION: ClaudeTenantConnection = {
  id: "c1",
  user: { id: "u1", display_name: "Anna Muster" },
  name: "Vorstand",
  status: "active",
  effective_status: "active",
  restriction_reasons: [],
  summary: { areas: ["protocols"], protocols: { templates: [], date_from: null, date_to: null, mask_names: true } },
  created_at: "2026-11-01T10:00:00Z",
  authorized_at: "2026-11-01T10:05:00Z",
  expires_at: "2027-01-30T10:00:00Z",
  last_used_at: null,
  revoked_at: null,
  revoke_reason: null,
  client_host: "claude.ai",
};

function renderPage(settings: ClaudeTenantSettings = SETTINGS) {
  return render(<TenantClaudeSettings initialSettings={settings} initialUsers={[USER]} initialUsersTotal={1} initialConnections={[CONNECTION]} />);
}

describe("TenantClaudeSettings", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    showToast.mockReset();
    confirm.mockReset();
  });

  it("shows only a hint without the feature", () => {
    renderPage({ ...SETTINGS, feature_booked: false });
    expect(screen.getAllByText(/im Abo nicht enthalten/).length).toBeGreaterThan(0);
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  });

  it("explains the limits of enforced name masking", () => {
    renderPage();
    const force = screen.getByRole("switch", { name: /Personennamen immer ausblenden/ });
    expect(force).toHaveAccessibleDescription(/Maskiert werden nur bekannte Namen und erfasste Übernamen der Personen in der Organisation\. Kontaktangaben \(E-Mail, Telefon, IBAN, AHV-Nummer\) werden ebenfalls ausgeblendet\./);
  });

  it("shows every available area as a switch in «Was Claude lesen darf»", () => {
    renderPage({ ...SETTINGS, available_areas: ["protocols", "photos", "todos", "events", "files", "submissions"] });
    for (const name of ["Protokolle", "Fotos", "Pendenzen", "Termine", "Dateien", "Abgaben"]) {
      expect(screen.getByRole("switch", { name })).not.toBeChecked();
    }
  });

  it("shows «—» for a connection whose account no longer belongs to the club", () => {
    render(<TenantClaudeSettings initialSettings={SETTINGS} initialUsers={[USER]} initialUsersTotal={1} initialConnections={[{ ...CONNECTION, user: null }]} />);
    fireEvent.click(screen.getByRole("tab", { name: /Verbindungen/ }));
    const row = screen.getByRole("button", { name: CONNECTION.name }).closest("tr")!;
    expect(within(row).getAllByRole("cell")[0]).toHaveTextContent("—");
  });

  it("asks in a dialog before switching on and sends the acknowledgement from the save bar", async () => {
    api.saveClaudeTenantSettings.mockImplementation(async (input) => ({ ...SETTINGS, ...input }));
    renderPage();
    expect(screen.queryByRole("region", { name: "Ungespeicherte Änderungen" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: /Claude-Zugriff erlauben/ }));
    const dialog = screen.getByRole("dialog", { name: "Claude-Zugriff erlauben?" });
    expect(dialog).toHaveTextContent("Anthropic (USA)");
    fireEvent.click(within(dialog).getByRole("button", { name: "Erlauben" }));
    fireEvent.click(screen.getByRole("switch", { name: /Protokolle/ }));
    const bar = screen.getByRole("region", { name: "Ungespeicherte Änderungen" });
    expect(bar).toHaveTextContent(/bestätigst du deine Anmeldung/);
    fireEvent.click(within(bar).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(api.saveClaudeTenantSettings).toHaveBeenCalled());
    expect(api.saveClaudeTenantSettings).toHaveBeenCalledWith(expect.objectContaining({ enabled: true, acknowledged: true, areas: { protocols: true, photos: false } }));
    expect(showToast).toHaveBeenCalledWith("Einstellungen gespeichert", "success");
    await waitFor(() => expect(screen.queryByRole("region", { name: "Ungespeicherte Änderungen" })).not.toBeInTheDocument());
  });

  it("does not switch on when the dialog is cancelled", () => {
    renderPage();
    fireEvent.click(screen.getByRole("switch", { name: /Claude-Zugriff erlauben/ }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Abbrechen" }));
    expect(screen.getByRole("switch", { name: /Claude-Zugriff erlauben/ })).not.toBeChecked();
    expect(screen.queryByRole("region", { name: "Ungespeicherte Änderungen" })).not.toBeInTheDocument();
  });

  it("switches off right away after a danger confirmation", async () => {
    confirm.mockResolvedValue(true);
    const on = { ...SETTINGS, enabled: true, acknowledged_at: "2026-11-01T10:00:00Z", areas: { protocols: true, photos: false } };
    api.saveClaudeTenantSettings.mockImplementation(async (input) => ({ ...on, ...input }));
    renderPage(on);
    expect(screen.getByText("https://connect.example.ch/mcp")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: /Claude-Zugriff erlauben/ }));
    await waitFor(() => expect(api.saveClaudeTenantSettings).toHaveBeenCalledWith(expect.objectContaining({ enabled: false })));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger", message: expect.stringContaining("aktive Verbindung") }));
    expect(showToast).toHaveBeenCalledWith("Claude-Zugriff ausgeschaltet", "success");
  });

  it("asks before allowing photos and discards drafts from the save bar", async () => {
    confirm.mockResolvedValue(true);
    renderPage();
    fireEvent.click(screen.getByRole("switch", { name: "Fotos" }));
    await waitFor(() => expect(screen.getByRole("switch", { name: "Fotos" })).toBeChecked());
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ title: "Fotos freigeben?" }));
    expect(screen.getByRole("switch", { name: /Originale in voller Auflösung/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Verwerfen" }));
    expect(screen.getByRole("switch", { name: "Fotos" })).not.toBeChecked();
  });

  it("enables a member from the row and asks before blocking one with connections", async () => {
    api.setClaudeTenantUserState.mockImplementation(async (_id, state) => ({ ...USER, state, effective: state === "allowed" }));
    confirm.mockResolvedValue(true);
    renderPage();
    fireEvent.click(screen.getByRole("tab", { name: /Mitglieder/ }));
    const group = screen.getByRole("group", { name: "Claude-Zugriff für Anna Muster" });
    expect(within(group).getByRole("button", { name: "Standard" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(within(group).getByRole("button", { name: "Freischalten" }));
    await waitFor(() => expect(api.setClaudeTenantUserState).toHaveBeenCalledWith("u1", "allowed"));
    expect(await screen.findAllByText("Darf verbinden")).not.toHaveLength(0);
    fireEvent.click(within(group).getByRole("button", { name: "Sperren" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" })));
    await waitFor(() => expect(api.setClaudeTenantUserState).toHaveBeenCalledWith("u1", "blocked"));
  });

  it("revokes a connection after a danger confirmation and shows no object IDs", async () => {
    confirm.mockResolvedValue(true);
    api.revokeClaudeTenantConnection.mockResolvedValue({ ...CONNECTION, status: "revoked", effective_status: "revoked" });
    renderPage();
    fireEvent.click(screen.getByRole("tab", { name: /Verbindungen/ }));
    fireEvent.click(screen.getByRole("button", { name: "«Vorstand» widerrufen" }));
    await waitFor(() => expect(api.revokeClaudeTenantConnection).toHaveBeenCalledWith("c1"));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
    // Widerrufene Verbindung wandert nach «Beendet»
    await waitFor(() => expect(showToast).toHaveBeenCalledWith("Verbindung «Vorstand» widerrufen", "success"));
    fireEvent.click(screen.getByRole("tab", { name: /Beendet/ }));
    const row = screen.getByRole("button", { name: "Vorstand" }).closest("tr")!;
    expect(within(row).getByText("Widerrufen", { selector: ".badge, .badge *" })).toBeInTheDocument();
  });

  it("opens the details with «Was Claude sieht» and switches to the access log", async () => {
    api.fetchClaudeTenantLog.mockResolvedValue({ items: [], next_before: null });
    renderPage();
    fireEvent.click(screen.getByRole("tab", { name: /Verbindungen/ }));
    fireEvent.click(screen.getByRole("button", { name: "Vorstand" }));
    const drawer = screen.getByRole("dialog", { name: "Vorstand" });
    expect(drawer).toHaveTextContent("Verbindung von Anna Muster");
    expect(within(drawer).getByRole("heading", { name: "Was Claude sieht" })).toBeInTheDocument();
    expect(drawer).toHaveTextContent("Nur abgeschlossene");
    fireEvent.click(within(drawer).getByRole("button", { name: "Zugriffe ansehen" }));
    await waitFor(() => expect(api.fetchClaudeTenantLog).toHaveBeenCalledWith("c1", null));
    expect(screen.getByRole("dialog", { name: /Zugriffe: Vorstand/ })).toBeInTheDocument();
  });

  it("shows the capabilities and a link to the subscription without the feature", () => {
    renderPage({ ...SETTINGS, feature_booked: false });
    expect(screen.getByRole("heading", { name: "Was der Claude-Zugriff kann" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Abo & Nutzung" })).toHaveAttribute("href", "/tenant-settings/abo");
  });

  it("knows which changes widen access (step-up)", () => {
    const base = { enabled: true, areas: { protocols: true, photos: false }, allow_photo_originals: false, user_mode: "only_listed" as const, max_expiry_days: 90, force_name_masking: true };
    expect(widensAccess(base, { ...base, areas: { protocols: true, photos: true } })).toBe(true);
    expect(widensAccess(base, { ...base, force_name_masking: false })).toBe(true);
    expect(widensAccess(base, { ...base, max_expiry_days: 30 })).toBe(false);
    expect(widensAccess(base, { ...base, enabled: false })).toBe(false);
  });
});
