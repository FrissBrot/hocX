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
    expect(screen.getByText(/im Abo nicht enthalten/)).toBeInTheDocument();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  });

  it("explains the limits of enforced name masking", () => {
    renderPage();
    const force = screen.getByRole("switch", { name: /Personennamen immer ausblenden/ });
    expect(force).toHaveAccessibleDescription(/Maskiert werden nur bekannte Namen der Vereinspersonen\. Spitznamen, Abkürzungen und Namen Dritter bleiben stehen\./);
  });

  it("shows «—» for a connection whose account no longer belongs to the club", () => {
    render(<TenantClaudeSettings initialSettings={SETTINGS} initialUsers={[USER]} initialUsersTotal={1} initialConnections={[{ ...CONNECTION, user: null }]} />);
    const row = screen.getAllByRole("row").find((item) => within(item).queryByText(CONNECTION.name));
    expect(row).toBeDefined();
    expect(within(row as HTMLElement).getAllByRole("cell")[0]).toHaveTextContent("—");
  });

  it("asks before switching on and sends the acknowledgement", async () => {
    confirm.mockResolvedValue(true);
    api.saveClaudeTenantSettings.mockImplementation(async (input) => ({ ...SETTINGS, ...input }));
    renderPage();
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();
    fireEvent.click(screen.getByRole("switch", { name: /Claude-Zugriff erlauben/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Protokolle/ }));
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(api.saveClaudeTenantSettings).toHaveBeenCalled());
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining("Anthropic (USA)") }));
    expect(api.saveClaudeTenantSettings).toHaveBeenCalledWith(expect.objectContaining({ enabled: true, acknowledged: true, areas: { protocols: true, photos: false } }));
    expect(showToast).toHaveBeenCalledWith("Einstellungen gespeichert", "success");
  });

  it("does not save when the confirmation is cancelled", async () => {
    confirm.mockResolvedValue(false);
    renderPage();
    fireEvent.click(screen.getByRole("switch", { name: /Claude-Zugriff erlauben/ }));
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(api.saveClaudeTenantSettings).not.toHaveBeenCalled();
  });

  it("enables a member from the row and asks before blocking one with connections", async () => {
    api.setClaudeTenantUserState.mockImplementation(async (_id, state) => ({ ...USER, state, effective: state === "allowed" }));
    confirm.mockResolvedValue(true);
    renderPage();
    const select = screen.getByRole("combobox", { name: "Claude-Zugriff für Anna Muster" });
    fireEvent.change(select, { target: { value: "allowed" } });
    await waitFor(() => expect(api.setClaudeTenantUserState).toHaveBeenCalledWith("u1", "allowed"));
    expect(await screen.findAllByText("Darf verbinden")).not.toHaveLength(0);
    fireEvent.change(select, { target: { value: "blocked" } });
    await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" })));
    await waitFor(() => expect(api.setClaudeTenantUserState).toHaveBeenCalledWith("u1", "blocked"));
  });

  it("revokes a connection after a danger confirmation and shows no object IDs", async () => {
    confirm.mockResolvedValue(true);
    api.revokeClaudeTenantConnection.mockResolvedValue({ ...CONNECTION, status: "revoked", effective_status: "revoked" });
    renderPage();
    const row = screen.getByRole("cell", { name: "Vorstand" }).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "Widerrufen" }));
    await waitFor(() => expect(api.revokeClaudeTenantConnection).toHaveBeenCalledWith("c1"));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
    expect(await within(row).findByText("Widerrufen", { selector: ".badge, .badge *" })).toBeInTheDocument();
  });

  it("knows which changes widen access (step-up)", () => {
    const base = { enabled: true, areas: { protocols: true, photos: false }, allow_photo_originals: false, user_mode: "only_listed" as const, max_expiry_days: 90, force_name_masking: true };
    expect(widensAccess(base, { ...base, areas: { protocols: true, photos: true } })).toBe(true);
    expect(widensAccess(base, { ...base, force_name_masking: false })).toBe(true);
    expect(widensAccess(base, { ...base, max_expiry_days: 30 })).toBe(false);
    expect(widensAccess(base, { ...base, enabled: false })).toBe(false);
  });
});
