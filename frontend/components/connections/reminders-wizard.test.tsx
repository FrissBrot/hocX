import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  createCalDavConnection: vi.fn(),
  fetchCalDavConnection: vi.fn(),
  resetCalDavPassword: vi.fn(),
  previewCalDav: vi.fn(),
}));
const showToast = vi.hoisted(() => vi.fn());

vi.mock("@/lib/caldav", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/caldav")>()), ...api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));
// QR-Code braucht Canvas - hier reicht ein Platzhalter mit dem Inhalt als Attribut
vi.mock("@/components/security/totp-qr-code", () => ({
  TotpQrCode: ({ value, alt }: { value: string; alt?: string }) => <img data-testid="qr" data-value={value} alt={alt} />,
}));

import { RemindersWizard } from "@/components/connections/reminders-wizard";
import { detectDevice, tokenFromHash, type CalDavConnection, type CalDavCredentials } from "@/lib/caldav";

function connection(overrides: Partial<CalDavConnection> = {}): CalDavConnection {
  return {
    id: "0190c0de-0000-7000-8000-000000000001",
    name: "Handy",
    list_name: "hocX – Pendenzen (Verein)",
    username: "hocx-abcdefghij",
    todo_scope: "mine",
    filter_tags: [],
    allow_complete: false,
    write_state: "off",
    status: "active",
    created_at: "2026-11-29T10:00:00Z",
    secret_created_at: "2026-11-29T10:00:00Z",
    last_accessed_at: null,
    last_client: null,
    server_url: "https://app.example/api/caldav/",
    principal_url: "https://app.example/api/caldav/principals/0190c0de-0000-7000-8000-000000000001/",
    list_url: "https://app.example/api/caldav/calendars/0190c0de-0000-7000-8000-000000000001/todos/",
    ...overrides,
  };
}

function credentials(overrides: Partial<CalDavConnection> = {}): CalDavCredentials {
  return {
    connection: connection(overrides),
    password: "aaaaa-bbbbb-ccccc-ddddd-eeeee",
    profile_token: "TOKEN_abcdefghijklmnopqrstuvwxyz0123",
    profile_expires_at: "2026-11-29T10:10:00Z",
  };
}

function renderWizard(onCreated = vi.fn(), mfaActive = false) {
  render(<RemindersWizard open tenantName="Verein" tagOptions={["Lager", "Vorstand"]} mfaActive={mfaActive} onClose={vi.fn()} onCreated={onCreated} />);
  return onCreated;
}

beforeEach(() => {
  vi.clearAllMocks();
  api.previewCalDav.mockResolvedValue({ count: 4 });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("RemindersWizard", () => {
  it("startet mit guten Standards und legt ohne weitere Entscheidungen an", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard();

    // jsdom ist weder iPhone noch Mac: «Andere» vorgewählt, Gerätename vorgeschlagen
    expect(screen.getByRole("radio", { name: /Andere/ })).toBeChecked();
    expect(screen.getByLabelText(/Name des Geräts/)).toHaveValue("Handy");
    // Optionen erst unter «Mehr Optionen»
    const more = screen.getByRole("button", { name: "Mehr Optionen" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(document.getElementById("reminders-more-options")).not.toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
    expect(api.createCalDavConnection).toHaveBeenCalledWith({
      name: "Handy",
      list_name: "hocX – Pendenzen (Verein)",
      todo_scope: "mine",
      filter_tags: [],
      allow_complete: false,
    });
    // «Andere»: Angaben zum Kopieren sind gleich offen, inkl. Passwort
    expect(await screen.findByText("aaaaa-bbbbb-ccccc-ddddd-eeeee")).toBeInTheDocument();
    expect(screen.getByText("https://app.example/api/caldav/")).toBeInTheDocument();
  });

  it("schlägt beim Gerätewechsel den passenden Namen vor, ausser er wurde geändert", () => {
    renderWizard();
    fireEvent.click(screen.getByRole("radio", { name: /iPhone oder iPad/ }));
    expect(screen.getByLabelText(/Name des Geräts/)).toHaveValue("iPhone");
    fireEvent.change(screen.getByLabelText(/Name des Geräts/), { target: { value: "Annas iPhone" } });
    fireEvent.click(screen.getByRole("radio", { name: /Mac/ }));
    expect(screen.getByLabelText(/Name des Geräts/)).toHaveValue("Annas iPhone");
    fireEvent.change(screen.getByLabelText(/Name des Geräts/), { target: { value: "  " } });
    expect(screen.getByRole("button", { name: "Weiter" })).toBeDisabled();
  });

  it("zeigt am Computer den QR-Code und das Profil nur per Formular-POST", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard();
    fireEvent.click(screen.getByRole("radio", { name: /iPhone oder iPad/ }));
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));

    const qr = await screen.findByTestId("qr");
    const value = qr.getAttribute("data-value") ?? "";
    // Ticket nur im Fragment, nie in der Query
    expect(value).toMatch(/\/connections\/apple-profile#t=TOKEN_/);
    expect(value).not.toContain("?");
    expect(tokenFromHash(new URL(value).hash)).toBe("TOKEN_abcdefghijklmnopqrstuvwxyz0123");
    // Rückfall: Angaben ausgeblendet, per Knopf aufklappbar (Tastatur: Knopf mit aria-expanded)
    const manual = screen.getByRole("button", { name: "Lieber von Hand einrichten" });
    expect(manual).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(manual);
    expect(manual).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/principals\//)).toBeInTheDocument();
  });

  it("Mac: «Profil herunterladen» ist ein echter POST an den Profil-Endpunkt", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials({ name: "Mac" }));
    renderWizard();
    fireEvent.click(screen.getByRole("radio", { name: /Mac/ }));
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    const button = await screen.findByRole("button", { name: "Profil herunterladen" });
    const form = button.closest("form");
    expect(form).toHaveAttribute("method", "post");
    expect(form).toHaveAttribute("action", "/api/public/caldav-profile");
    expect(within(form as HTMLElement).getByDisplayValue("TOKEN_abcdefghijklmnopqrstuvwxyz0123")).toHaveAttribute("type", "hidden");
  });

  it("meldet «Verbindung erkannt», sobald das Gerät abgerufen hat", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.createCalDavConnection.mockResolvedValue(credentials());
    api.fetchCalDavConnection.mockResolvedValue(connection({ last_accessed_at: "2026-11-29T10:03:00Z", last_client: "apple" }));
    const onCreated = renderWizard();
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    expect(await screen.findByText(/Warte auf das Gerät/)).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(4100);
    });
    expect(await screen.findByText(/das Gerät hat die Liste abgerufen/)).toBeInTheDocument();
    expect(onCreated).toHaveBeenLastCalledWith(expect.objectContaining({ last_accessed_at: "2026-11-29T10:03:00Z" }));
  });

  it("übernimmt Optionen aus «Mehr Optionen»", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard();
    fireEvent.click(screen.getByRole("button", { name: "Mehr Optionen" }));
    expect(screen.getByRole("button", { name: "Weniger Optionen" })).toHaveAttribute("aria-expanded", "true");
    fireEvent.change(screen.getByLabelText("Welche Pendenzen"), { target: { value: "all" } });
    fireEvent.click(screen.getByRole("switch", { name: /Abhaken in der App/ }));
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
    expect(api.createCalDavConnection.mock.calls[0][0]).toMatchObject({ todo_scope: "all", allow_complete: true });
  });
});

describe("Hinweis zweiter Faktor", () => {
  it("warnt nur bei eingeschaltetem Abhaken mit MFA und übernimmt die empfohlene Einschränkung", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard(vi.fn(), true);
    fireEvent.click(screen.getByRole("button", { name: "Mehr Optionen" }));
    fireEvent.change(screen.getByLabelText("Welche Pendenzen"), { target: { value: "all" } });
    expect(screen.queryByText(/ersetzt das Gerätepasswort/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("switch", { name: /Abhaken in der App/ }));
    expect(screen.getByText(/ersetzt das Gerätepasswort/)).toBeInTheDocument();
    const restrict = screen.getByRole("button", { name: "Empfohlene Einschränkung übernehmen" });
    fireEvent.click(restrict);
    expect(screen.getByLabelText("Welche Pendenzen")).toHaveValue("mine");
    // Bei «meine Pendenzen» bleibt der Hinweis, der Knopf verschwindet
    expect(screen.getByText(/ersetzt das Gerätepasswort/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Empfohlene Einschränkung übernehmen" })).not.toBeInTheDocument();

    // Abhaken bleibt trotz MFA erlaubt (User-Entscheid): wird so angelegt
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
    expect(api.createCalDavConnection.mock.calls[0][0]).toMatchObject({ todo_scope: "mine", allow_complete: true });
  });

  it("ohne zweiten Faktor kein Hinweis", () => {
    renderWizard(vi.fn(), false);
    fireEvent.click(screen.getByRole("button", { name: "Mehr Optionen" }));
    fireEvent.click(screen.getByRole("switch", { name: /Abhaken in der App/ }));
    expect(screen.queryByText(/ersetzt das Gerätepasswort/)).not.toBeInTheDocument();
  });
});

describe("caldav helpers", () => {
  it("erkennt Geräte (iPadOS meldet sich als Mac mit Touch)", () => {
    expect(detectDevice("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X)")).toBe("iphone");
    expect(detectDevice("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", 5)).toBe("iphone");
    expect(detectDevice("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", 0)).toBe("mac");
    expect(detectDevice("Mozilla/5.0 (Linux; Android 14)")).toBe("other");
  });

  it("liest nur gültige Tickets aus dem Fragment", () => {
    expect(tokenFromHash("#t=abcdefghijklmnopqrstuvwxyz")).toBe("abcdefghijklmnopqrstuvwxyz");
    expect(tokenFromHash("#t=<script>")).toBeNull();
    expect(tokenFromHash("#expired")).toBeNull();
  });
});
