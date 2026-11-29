import { StrictMode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.hoisted(() => vi.fn());
const api = vi.hoisted(() => ({ inspectClaudeConsent: vi.fn(), approveClaudeConsent: vi.fn(), denyClaudeConsent: vi.fn() }));
const navigate = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (path: string) => fetchMock(path) };
});
vi.mock("@/lib/claude-access/api", () => api);
vi.mock("@/lib/claude-access/navigate", () => ({ navigateTo: (url: string) => navigate(url) }));

import { ClaudeConsentView } from "@/components/claude-access/consent-view";
import { ApiError } from "@/lib/api/client";
import type { ClaudeConsentRequest } from "@/lib/claude-access/types";

const REQUEST: ClaudeConsentRequest = {
  client_host: "claude.ai",
  redirect_host: "claude.ai",
  connector_host: "connect.example.ch",
  tenant_name: "Pfadi Test",
  expires_at: "2026-11-29T10:10:00Z",
  available: true,
  reason: null,
  connections: [
    {
      id: "c1",
      name: "Vorstand",
      summary: { areas: ["protocols"], protocols: { templates: ["Vorstandssitzung"], date_from: null, date_to: null, mask_names: true } },
      expires_at: "2027-02-27T10:00:00Z",
      pending_until: "2026-11-29T10:30:00Z",
    },
  ],
};

describe("ClaudeConsentView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/claude-connect#request=req_12345678");
    fetchMock.mockResolvedValue({ authenticated: true });
    api.inspectClaudeConsent.mockResolvedValue(REQUEST);
  });

  it("shows organisation, redirect host, connection and filters in words", async () => {
    render(<StrictMode><ClaudeConsentView /></StrictMode>);
    const heading = await screen.findByRole("heading", { name: "Claude mit hocX verbinden" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(api.inspectClaudeConsent).toHaveBeenCalledWith("req_12345678");
    expect(screen.getByText(/claude.ai möchte im Namen von dir lesend auf Daten von Pfadi Test/)).toBeInTheDocument();
    expect(screen.getByText("claude.ai", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getByText("Vorstand", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getByText("Vorlagen: Vorstandssitzung")).toBeInTheDocument();
    expect(screen.getByText("Personennamen ausgeblendet")).toBeInTheDocument();
  });

  it("puts Cancel before Connect in the tab order and connects on activation", async () => {
    api.approveClaudeConsent.mockResolvedValue({ redirect_url: "https://connect.example.ch/oauth/authorize/complete?x=1" });
    render(<ClaudeConsentView />);
    const approve = await screen.findByRole("button", { name: "Verbinden" });
    const deny = screen.getByRole("button", { name: "Abbrechen" });
    expect(deny.compareDocumentPosition(approve) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    approve.focus();
    // Enter/Leertaste auf einem fokussierten Knopf lösen click aus
    fireEvent.click(approve);
    await waitFor(() => expect(api.approveClaudeConsent).toHaveBeenCalledWith("req_12345678", "c1"));
    expect(navigate).toHaveBeenCalledWith("https://connect.example.ch/oauth/authorize/complete?x=1");
  });

  it("refuses a redirect to an unexpected host", async () => {
    api.approveClaudeConsent.mockResolvedValue({ redirect_url: "https://evil.example/steal" });
    render(<ClaudeConsentView />);
    fireEvent.click(await screen.findByRole("button", { name: "Verbinden" }));
    expect(await screen.findByText(/Weiterleitung passt nicht zur Anfrage/)).toBeInTheDocument();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("denies and hands the redirect back to Claude", async () => {
    api.denyClaudeConsent.mockResolvedValue({ redirect_url: "https://claude.ai/api/mcp/auth_callback?error=access_denied" });
    render(<ClaudeConsentView />);
    fireEvent.click(await screen.findByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(api.denyClaudeConsent).toHaveBeenCalledWith("req_12345678"));
    expect(navigate).toHaveBeenCalledWith("https://claude.ai/api/mcp/auth_callback?error=access_denied");
  });

  it("lets the person choose between several prepared connections in a radio group", async () => {
    api.inspectClaudeConsent.mockResolvedValue({
      ...REQUEST,
      connections: [...REQUEST.connections, { ...REQUEST.connections[0], id: "c2", name: "Fotos Lager", summary: { areas: ["photos"] } }],
    });
    api.approveClaudeConsent.mockResolvedValue({ redirect_url: "https://connect.example.ch/oauth/authorize/complete" });
    render(<ClaudeConsentView />);
    const second = await screen.findByRole("radio", { name: /Fotos Lager/ });
    expect(screen.getByRole("radio", { name: /Vorstand/ })).toBeChecked();
    fireEvent.click(second);
    fireEvent.click(screen.getByRole("button", { name: "Verbinden" }));
    await waitFor(() => expect(api.approveClaudeConsent).toHaveBeenCalledWith("req_12345678", "c2"));
  });

  it("explains a missing prepared connection and links back to hocX", async () => {
    api.inspectClaudeConsent.mockResolvedValue({ ...REQUEST, connections: [], reason: "no_pending_connection" });
    render(<ClaudeConsentView />);
    expect(await screen.findByText(/keine vorbereitete Verbindung/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Zu den Verknüpfungen" })).toHaveAttribute("href", "/connections");
    expect(screen.queryByRole("button", { name: "Verbinden" })).not.toBeInTheDocument();
  });

  it("remembers the request and sends a signed-out person to the login", async () => {
    fetchMock.mockRejectedValue(new ApiError("x", "auth", 401));
    render(<ClaudeConsentView />);
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/login"));
    expect(api.inspectClaudeConsent).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem("hocx.claudeConsentReturn")).toContain("req_12345678");
  });

  it("shows an expired request", async () => {
    api.inspectClaudeConsent.mockRejectedValue(new ApiError("x", "backend", 404, { code: "claude_consent_not_found" }));
    render(<ClaudeConsentView />);
    expect(await screen.findByText(/abgelaufen oder wurde schon verwendet/)).toBeInTheDocument();
  });

  it("rejects a missing request ID without calling the backend", async () => {
    window.history.replaceState(null, "", "/claude-connect");
    render(<ClaudeConsentView />);
    expect(await screen.findByText(/Diese Anfrage ist ungültig/)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
