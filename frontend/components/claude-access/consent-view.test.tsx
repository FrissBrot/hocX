import { StrictMode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.hoisted(() => vi.fn());
const api = vi.hoisted(() => ({ inspectClaudeConsent: vi.fn(), approveClaudeConsent: vi.fn(), denyClaudeConsent: vi.fn() }));
const navigate = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (path: string) => fetchMock(path) };
});
vi.mock("@/lib/claude-access/api", () => api);
// Nur navigateTo ersetzen; postConsentCompletion baut das echte Formular (submit wird unten abgefangen)
vi.mock("@/lib/claude-access/navigate", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/claude-access/navigate")>();
  return { ...actual, navigateTo: (url: string) => navigate(url) };
});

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

const COMPLETE_URL = "https://connect.example.ch/oauth/authorize/complete";
// Zur Laufzeit erzeugt (keine festen Geheimnis-ähnlichen Werte im Repo, Gitleaks)
const TOKEN = `ct-${crypto.randomUUID()}`;

/** Abgeschickte Formulare (jsdom kennt kein echtes submit) */
let submitted: HTMLFormElement[] = [];

function expectFormPost(form: HTMLFormElement | undefined, token: string) {
  expect(form).toBeDefined();
  const sent = form as HTMLFormElement;
  expect(sent.method).toBe("post");
  expect(sent.action).toBe(COMPLETE_URL);
  expect(sent.enctype).toBe("application/x-www-form-urlencoded");
  expect(sent.isConnected).toBe(true);
  const fields = Array.from(sent.elements) as HTMLInputElement[];
  expect(fields.map((field) => [field.type, field.name, field.value])).toEqual([["hidden", "complete_token", token]]);
  // Das Token steht nie in der URL (weder Ziel noch Adresszeile)
  expect(sent.action).not.toContain(token);
  expect(window.location.href).not.toContain(token);
}

describe("ClaudeConsentView", () => {
  afterEach(() => {
    document.querySelectorAll("form").forEach((form) => form.remove());
    vi.restoreAllMocks();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    submitted = [];
    vi.spyOn(HTMLFormElement.prototype, "submit").mockImplementation(function (this: HTMLFormElement) {
      submitted.push(this);
    });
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

  it("puts Cancel before Connect in the tab order and connects with a form POST", async () => {
    api.approveClaudeConsent.mockResolvedValue({ redirect_url: COMPLETE_URL, complete_token: TOKEN });
    render(<ClaudeConsentView />);
    const approve = await screen.findByRole("button", { name: "Verbinden" });
    const deny = screen.getByRole("button", { name: "Abbrechen" });
    expect(deny.compareDocumentPosition(approve) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    approve.focus();
    // Enter/Leertaste auf einem fokussierten Knopf lösen click aus
    fireEvent.click(approve);
    await waitFor(() => expect(api.approveClaudeConsent).toHaveBeenCalledWith("req_12345678", "c1"));
    await waitFor(() => expect(submitted).toHaveLength(1));
    expectFormPost(submitted[0], TOKEN);
    expect(navigate).not.toHaveBeenCalled();
    // Während die Seite wechselt, kein zweiter Klick
    expect(approve).toBeDisabled();
  });

  it.each([
    ["a foreign host", "https://evil.example/oauth/authorize/complete"],
    ["the client redirect host", "https://claude.ai/api/mcp/auth_callback"],
    ["plain http", "http://connect.example.ch/oauth/authorize/complete"],
  ])("refuses to post the token to %s", async (_label, redirectUrl) => {
    api.approveClaudeConsent.mockResolvedValue({ redirect_url: redirectUrl, complete_token: TOKEN });
    render(<ClaudeConsentView />);
    fireEvent.click(await screen.findByRole("button", { name: "Verbinden" }));
    expect(await screen.findByText(/Weiterleitung passt nicht zur Anfrage/)).toBeInTheDocument();
    expect(submitted).toHaveLength(0);
    expect(document.querySelector("form")).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("never posts without a known connector host or without a token", async () => {
    api.inspectClaudeConsent.mockResolvedValue({ ...REQUEST, connector_host: null });
    api.approveClaudeConsent.mockResolvedValue({ redirect_url: COMPLETE_URL, complete_token: TOKEN });
    const { unmount } = render(<ClaudeConsentView />);
    fireEvent.click(await screen.findByRole("button", { name: "Verbinden" }));
    expect(await screen.findByText(/Weiterleitung passt nicht zur Anfrage/)).toBeInTheDocument();
    unmount();

    api.inspectClaudeConsent.mockResolvedValue(REQUEST);
    api.approveClaudeConsent.mockResolvedValue({ redirect_url: COMPLETE_URL, complete_token: "" });
    render(<ClaudeConsentView />);
    fireEvent.click(await screen.findByRole("button", { name: "Verbinden" }));
    expect(await screen.findByText(/Weiterleitung passt nicht zur Anfrage/)).toBeInTheDocument();
    expect(submitted).toHaveLength(0);
  });

  it("denies with the same form POST to the connector", async () => {
    api.denyClaudeConsent.mockResolvedValue({ redirect_url: COMPLETE_URL, complete_token: "deny_token_123456" });
    render(<ClaudeConsentView />);
    fireEvent.click(await screen.findByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(api.denyClaudeConsent).toHaveBeenCalledWith("req_12345678"));
    await waitFor(() => expect(submitted).toHaveLength(1));
    expectFormPost(submitted[0], "deny_token_123456");
    expect(navigate).not.toHaveBeenCalled();
  });

  it("lets the person choose between several prepared connections in a radio group", async () => {
    api.inspectClaudeConsent.mockResolvedValue({
      ...REQUEST,
      connections: [...REQUEST.connections, { ...REQUEST.connections[0], id: "c2", name: "Fotos Lager", summary: { areas: ["photos"] } }],
    });
    api.approveClaudeConsent.mockResolvedValue({ redirect_url: COMPLETE_URL, complete_token: TOKEN });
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
    expect(screen.getByRole("link", { name: "Zu den Verbindungen" })).toHaveAttribute("href", "/profile/connections#connections-claude");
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
