import { StrictMode } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
    fetchMock.mockResolvedValue({ authenticated: true, user: { email: "vera@example.ch", display_name: "Vera Vorstand" } });
    api.inspectClaudeConsent.mockResolvedValue(REQUEST);
  });

  it("shows organisation, redirect host, connection and filters in words", async () => {
    render(<StrictMode><ClaudeConsentView /></StrictMode>);
    await screen.findByText("Nur lesen");
    const heading = screen.getByRole("heading", { name: "Claude mit hocX verbinden" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(api.inspectClaudeConsent).toHaveBeenCalledWith("req_12345678");
    // Client und Verein im Untertitel, Ziel der Weiterleitung (MCP-Spezifikation) gut sichtbar
    expect(screen.getByText("möchte im Namen von dir Daten von", { exact: false })).toHaveTextContent(
      "claude.ai möchte im Namen von dir Daten von Pfadi Test lesen.",
    );
    expect(screen.getByText("Pfadi Test", { selector: "strong" })).toBeInTheDocument();
    // Angemeldetes Konto sichtbar
    expect(screen.getByText(/Angemeldet als/)).toHaveTextContent("Angemeldet als vera@example.ch");
    // Drei Zusagen zuerst
    for (const promise of ["Nur lesen", "Keine Finanzen", "Jederzeit beenden"]) expect(screen.getByText(promise)).toBeInTheDocument();
    // Ziel der Weiterleitung (MCP-Spezifikation) beim Knopf
    expect(screen.getByText("Danach geht es weiter zu").closest("p")).toHaveTextContent("claude.ai");
    const grant = screen.getByRole("region", { name: "Was Claude lesen darf" });
    expect(within(grant).getByText("Vorstand", { selector: "strong" })).toBeInTheDocument();
    expect(within(grant).getByText("Gültig bis 27.02.2027")).toBeInTheDocument();
    // Desktop: Bereich aufgeklappt, Filter als Zeilen; per Tastatur einklappbar
    const toggle = within(grant).getByRole("button", { name: /Protokolle/ });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(within(grant).getByText("Vorlagen: Vorstandssitzung")).toBeInTheDocument();
    expect(within(grant).getByText("Personennamen ausgeblendet")).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(within(grant).getByText(/Vorlagen: Vorstandssitzung · Personennamen ausgeblendet/)).toBeInTheDocument();
    expect(screen.getByText(/kann hocX nicht beeinflussen/)).toBeInTheDocument();
    // Eine Verbindung: keine Auswahl
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  });

  it("shows the organisation logo from the session, otherwise the organisation's initials", async () => {
    const logo = "/api/tenants/0b6e2f1c-0000-4000-8000-000000000001/profile-image?v=abc123";
    fetchMock.mockResolvedValue({
      authenticated: true,
      user: { email: "vera@example.ch", display_name: "Vera Vorstand" },
      current_tenant: { id: "t1", name: "Pfadi Test", profile_image_url: logo },
    });
    const { container, unmount } = render(<ClaudeConsentView />);
    await screen.findByText("Nur lesen");
    const image = container.querySelector(".claude-consent-logo-org img");
    expect(image).toHaveAttribute("src", logo);
    // Bild kaputt: zurück zu den Initialen der Organisation (nicht der Person)
    fireEvent.error(image as Element);
    expect(container.querySelector(".claude-consent-logo-org")).toHaveTextContent("PT");
    unmount();

    fetchMock.mockResolvedValue({ authenticated: true, user: { email: "vera@example.ch", display_name: "Vera Vorstand" }, current_tenant: null });
    const second = render(<ClaudeConsentView />);
    await screen.findByText("Nur lesen");
    expect(second.container.querySelector(".claude-consent-logo-org img")).toBeNull();
    expect(second.container.querySelector(".claude-consent-logo-org")).toHaveTextContent("PT");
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
    await waitFor(() => expect(api.approveClaudeConsent).toHaveBeenCalledWith("req_12345678", "c1", expect.stringMatching(/gibt Daten frei/)));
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
    expect(screen.getByRole("group", { name: "Welche Verbindung?" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Vorstand/ })).toBeChecked();
    fireEvent.click(second);
    // Die Zusammenfassung folgt der Auswahl
    await waitFor(() => expect(screen.getByRole("region", { name: "Was Claude lesen darf" })).toHaveTextContent("Fotos Lager"));
    fireEvent.click(screen.getByRole("button", { name: "Verbinden" }));
    await waitFor(() => expect(api.approveClaudeConsent).toHaveBeenCalledWith("req_12345678", "c2", expect.any(String)));
  });

  it("explains a missing prepared connection and links back to hocX", async () => {
    api.inspectClaudeConsent.mockResolvedValue({ ...REQUEST, connections: [], reason: "no_pending_connection" });
    render(<ClaudeConsentView />);
    expect(await screen.findByText("Noch keine Verbindung vorbereitet")).toBeInTheDocument();
    expect(screen.getByText(/Lege sie zuerst in hocX/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Verbindung vorbereiten" })).toHaveAttribute("href", "/profile/connections#connections-claude");
    expect(screen.getByText("Danach geht es weiter zu").closest("p")).toHaveTextContent("claude.ai");
    expect(screen.queryByRole("button", { name: "Verbinden" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Abbrechen" })).toBeInTheDocument();
  });

  it("explains why connecting is not possible and offers the way back to Claude", async () => {
    api.inspectClaudeConsent.mockResolvedValue({ ...REQUEST, available: false, reason: "tenant_disabled", connections: [] });
    api.denyClaudeConsent.mockResolvedValue({ redirect_url: COMPLETE_URL, complete_token: "deny_token_123456" });
    render(<ClaudeConsentView />);
    expect(await screen.findByText("Verbinden ist nicht möglich")).toBeInTheDocument();
    expect(screen.getByText("Deine Organisation hat den Claude-Zugriff nicht eingeschaltet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Verbinden" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Zurück zu Claude" }));
    await waitFor(() => expect(submitted).toHaveLength(1));
    expectFormPost(submitted[0], "deny_token_123456");
  });

  it("remembers the request and sends a signed-out person to the login", async () => {
    fetchMock.mockRejectedValue(new ApiError("x", "auth", 401));
    render(<ClaudeConsentView />);
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/login"));
    expect(api.inspectClaudeConsent).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem("hocx.claudeConsentReturn")).toContain("req_12345678");
  });

  it("rejects approving an expired or already used request without posting anything", async () => {
    api.approveClaudeConsent.mockRejectedValue(new ApiError("x", "backend", 404, { code: "claude_consent_not_found" }));
    render(<ClaudeConsentView />);
    fireEvent.click(await screen.findByRole("button", { name: "Verbinden" }));
    await waitFor(() => expect(api.approveClaudeConsent).toHaveBeenCalledWith("req_12345678", "c1", expect.any(String)));
    expect(await screen.findByText(/abgelaufen oder wurde schon verwendet/)).toBeInTheDocument();
    expect(submitted).toHaveLength(0);
    expect(document.querySelector("form")).toBeNull();
    expect(window.location.href).not.toContain("complete_token");
    expect(navigate).not.toHaveBeenCalled();
    // Erneut versuchen bleibt möglich (kein hängender Zustand)
    expect(screen.getByRole("button", { name: "Verbinden" })).toBeEnabled();
  });

  it("shows an expired request", async () => {
    api.inspectClaudeConsent.mockRejectedValue(new ApiError("x", "backend", 404, { code: "claude_consent_not_found" }));
    render(<ClaudeConsentView />);
    expect(await screen.findByText("Anfrage abgelaufen")).toBeInTheDocument();
    expect(screen.getByText(/abgelaufen oder wurde schon verwendet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Zu den Verbindungen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Verbinden" })).not.toBeInTheDocument();
  });

  it("rejects a missing request ID without calling the backend", async () => {
    window.history.replaceState(null, "", "/claude-connect");
    render(<ClaudeConsentView />);
    expect(await screen.findByText(/Diese Anfrage ist ungültig/)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
