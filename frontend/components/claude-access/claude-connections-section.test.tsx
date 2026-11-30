import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchClaudeLog: vi.fn(),
  prepareClaudeConnection: vi.fn(),
  revokeClaudeConnection: vi.fn(),
  fetchClaudeOptions: vi.fn(),
  previewClaudeConfig: vi.fn(),
  createClaudeConnection: vi.fn(),
  updateClaudeConnection: vi.fn(),
  searchClaudePhotos: vi.fn(),
}));
const showToast = vi.hoisted(() => vi.fn());
const confirm = vi.hoisted(() => vi.fn());

vi.mock("@/lib/claude-access/api", () => api);
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

import { ClaudeConnectionsSection } from "@/components/claude-access/claude-connections-section";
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
  connection_count: 1,
  available_areas: ["protocols", "photos"],
  limits: { calls_per_minute: 60, calls_per_day: 1000, images_per_day: 300, originals_per_day: 30, text_chars_per_day: 20_000_000 },
};

function connection(overrides: Partial<ClaudeConnection> = {}): ClaudeConnection {
  return {
    id: "c1",
    name: "Vorstand",
    status: "active",
    effective_status: "active",
    restriction_reasons: [],
    summary: { areas: ["protocols"], protocols: { templates: [], date_from: null, date_to: null, mask_names: true } },
    config: { schema_version: 1, protocols: defaultProtocolFilter() },
    created_at: "2026-11-01T10:00:00Z",
    pending_until: null,
    authorized_at: "2026-11-01T10:05:00Z",
    expires_at: "2027-01-30T10:00:00Z",
    last_used_at: null,
    revoked_at: null,
    revoke_reason: null,
    client_host: "claude.ai",
    ...overrides,
  };
}

describe("ClaudeConnectionsSection", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    confirm.mockReset();
    showToast.mockReset();
  });

  it("shows only a hint when the person is not enabled", () => {
    render(<ClaudeConnectionsSection initialMe={{ ...ME, available: false, reason: "user_not_allowed" }} initialConnections={[]} />);
    expect(screen.getByText(/noch nicht freigeschaltet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Claude verbinden" })).not.toBeInTheDocument();
  });

  it("disables «connect» at three open connections", () => {
    const list = [connection(), connection({ id: "c2", name: "B" }), connection({ id: "c3", name: "C", status: "pending", effective_status: "pending" })];
    render(<ClaudeConnectionsSection initialMe={ME} initialConnections={list} />);
    expect(screen.getByRole("button", { name: "Claude verbinden" })).toBeDisabled();
    expect(screen.getByText(/Du hast 3 Verbindungen/)).toBeInTheDocument();
    // vorbereitete Verbindung: Connector-URL und Anleitung sichtbar
    expect(screen.getByRole("button", { name: "https://connect.example.ch/mcp" })).toBeInTheDocument();
  });

  it("offers «connect again» after a password change", async () => {
    api.prepareClaudeConnection.mockResolvedValue(connection({ status: "pending", effective_status: "pending", pending_until: "2026-11-29T10:30:00Z" }));
    render(
      <ClaudeConnectionsSection
        initialMe={ME}
        initialConnections={[connection({ effective_status: "limited", restriction_reasons: ["session_revoked"] })]}
      />,
    );
    expect(screen.getByText(/Passwortwechsel/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Neu verbinden" }));
    await waitFor(() => expect(api.prepareClaudeConnection).toHaveBeenCalledWith("c1"));
    expect(await screen.findByText("Bereit zum Verbinden", { selector: ".badge, .badge *" })).toBeInTheDocument();
  });

  it("revokes from the row menu after a danger confirmation (keyboard: menu button)", async () => {
    confirm.mockResolvedValue(true);
    api.revokeClaudeConnection.mockResolvedValue(connection({ status: "revoked", effective_status: "revoked", revoked_at: "2026-11-29T11:00:00Z", revoke_reason: "user" }));
    render(<ClaudeConnectionsSection initialMe={ME} initialConnections={[connection()]} />);
    const trigger = screen.getByRole("button", { name: "Aktionen für Vorstand" });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Widerrufen" }));
    await waitFor(() => expect(api.revokeClaudeConnection).toHaveBeenCalledWith("c1"));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger" }));
    expect(await screen.findByText(/1 beendete Verbindung/)).toBeInTheDocument();
  });
});
