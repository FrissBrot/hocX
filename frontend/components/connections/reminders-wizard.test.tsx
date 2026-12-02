import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  createCalDavConnection: vi.fn(),
  fetchCalDavConnection: vi.fn(),
  resetCalDavPassword: vi.fn(),
  previewCalDav: vi.fn(),
  previewCalDavEvents: vi.fn(),
}));
const showToast = vi.hoisted(() => vi.fn());

vi.mock("@/lib/caldav", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/caldav")>()), ...api }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));
// QR-Code braucht Canvas - hier reicht ein Platzhalter mit dem Inhalt als Attribut
vi.mock("@/components/security/totp-qr-code", () => ({
  TotpQrCode: ({ value, alt }: { value: string; alt?: string }) => <img data-testid="qr" data-value={value} alt={alt} />,
}));

import { RemindersWizard } from "@/components/connections/reminders-wizard";
import { detectDevice, fetchedSinceSecret, tokenFromHash, type CalDavConnection, type CalDavCredentials } from "@/lib/caldav";

function connection(overrides: Partial<CalDavConnection> = {}): CalDavConnection {
  return {
    id: "0190c0de-0000-7000-8000-000000000001",
    name: "Handy",
    list_name: "hocX – Pendenzen (Verein)",
    username: "hocx-abcdefghij",
    todo_scope: "mine",
    filter_tags: [],
    allow_complete: false,
    include_events: true,
    include_todos: true,
    event_list_name: "hocX – Termine (Verein)",
    event_filter_tags: [],
    include_holidays: false,
    write_state: "off",
    status: "active",
    created_at: "2026-11-29T10:00:00Z",
    secret_created_at: "2026-11-29T10:00:00Z",
    last_accessed_at: null,
    last_client: null,
    server_url: "https://app.example/api/caldav/",
    principal_url: "https://app.example/api/caldav/principals/0190c0de-0000-7000-8000-000000000001/",
    list_url: "https://app.example/api/caldav/calendars/0190c0de-0000-7000-8000-000000000001/todos/",
    events_url: "https://app.example/api/caldav/calendars/0190c0de-0000-7000-8000-000000000001/events/",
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

function renderWizard(onCreated = vi.fn(), mfaActive = false, onUseSubscription?: () => void, writePolicy: "allowed" | "blocked" | "no_permission" | null = null, onClose = vi.fn()) {
  render(
    <RemindersWizard
      open
      writePolicy={writePolicy}
      tenantName="Verein"
      tagOptions={["Lager", "Vorstand"]}
      eventTagOptions={["Lager", "Anlass"]}
      mfaActive={mfaActive}
      onClose={onClose}
      onCreated={onCreated}
      onUseSubscription={onUseSubscription}
    />,
  );
  return onCreated;
}

/** Gerät -> Inhalt -> Optionen (ohne Änderung) */
function toOptions() {
  fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
  fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
}

/** Bis «Einrichten» durchklicken (Standards) */
function setUpWithDefaults() {
  toOptions();
  fireEvent.click(screen.getByRole("button", { name: "Einrichten" }));
}

beforeEach(() => {
  vi.clearAllMocks();
  api.previewCalDav.mockResolvedValue({ count: 4 });
  api.previewCalDavEvents.mockResolvedValue({ count: 7 });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("RemindersWizard", () => {
  it("führt in vier Schritten mit guten Standards zum Gerät mit Terminen und Pendenzen", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard();

    // jsdom ist weder iPhone noch Mac: «Andere» vorgewählt, Gerätename vorgeschlagen
    expect(screen.getByText("Schritt 1 von 4")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Andere/ })).toBeChecked();
    expect(screen.getByLabelText(/Name des Geräts/)).toHaveValue("Handy");

    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    // Schritt 2: beide vorausgewählt, Fokus auf der Überschrift
    expect(screen.getByRole("heading", { name: "Was soll auf dem Gerät erscheinen?" })).toHaveFocus();
    expect(screen.getByRole("checkbox", { name: /^Termine/ })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /^Pendenzen/ })).toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    // Schritt 3: Optionen beider Sammlungen mit Standards
    expect(screen.getByText("Schritt 3 von 4")).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: /Ferien & Feiertage/ })).not.toBeChecked();
    expect(screen.getByRole("radio", { name: /^Nur meine Pendenzen/ })).toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Einrichten" }));
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
    expect(api.createCalDavConnection).toHaveBeenCalledWith({
      name: "Handy",
      list_name: "hocX – Pendenzen (Verein)",
      todo_scope: "mine",
      filter_tags: [],
      allow_complete: false,
      include_events: true,
      include_todos: true,
      event_list_name: "hocX – Termine (Verein)",
      event_filter_tags: [],
      include_holidays: false,
    });
    // «Andere»: Angaben zum Kopieren sind gleich offen, inkl. Passwort und beider Adressen
    expect(await screen.findByText("aaaaa-bbbbb-ccccc-ddddd-eeeee")).toBeInTheDocument();
    expect(screen.getByText("https://app.example/api/caldav/")).toBeInTheDocument();
    expect(screen.getByText(/\/events\/$/)).toBeInTheDocument();
    expect(screen.getByText(/\/todos\/$/)).toBeInTheDocument();
    expect(screen.getByText(/Das Profil enthält ein eigenes Passwort nur für dieses Gerät/)).toBeInTheDocument();
  });

  it("verlangt Termine oder Pendenzen und lässt «Zurück» zu", () => {
    renderWizard();
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    fireEvent.click(screen.getByRole("checkbox", { name: /^Termine/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /^Pendenzen/ }));
    expect(screen.getByText("Wähle mindestens Termine oder Pendenzen.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Weiter" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Zurück" }));
    expect(screen.getByLabelText(/Name des Geräts/)).toBeInTheDocument();
  });

  it("nur Termine: legt ohne Pendenzen an, Optionen nur für Termine", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials({ include_todos: false }));
    renderWizard();
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    fireEvent.click(screen.getByRole("checkbox", { name: /^Pendenzen/ }));
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.queryByRole("radio", { name: /^Nur meine Pendenzen/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: /Ferien & Feiertage/ }));
    fireEvent.click(screen.getByRole("button", { name: "Einrichten" }));
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
    expect(api.createCalDavConnection.mock.calls[0][0]).toMatchObject({ include_events: true, include_todos: false, include_holidays: true, allow_complete: false });
  });

  it("geht per Tastatur (Enter im Formular) durch die Schritte", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard();
    const form = screen.getByLabelText(/Name des Geräts/).closest("form") as HTMLFormElement;
    fireEvent.submit(form);
    expect(screen.getByRole("heading", { name: "Was soll auf dem Gerät erscheinen?" })).toHaveFocus();
    fireEvent.submit(screen.getByRole("checkbox", { name: /^Termine/ }).closest("form") as HTMLFormElement);
    expect(screen.getByRole("heading", { name: "Optionen" })).toHaveFocus();
    fireEvent.submit(screen.getByRole("heading", { name: "Optionen" }).closest("form") as HTMLFormElement);
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
  });

  it("bietet den Abo-Link als «Weitere Möglichkeiten» an", () => {
    const onUseSubscription = vi.fn();
    renderWizard(vi.fn(), false, onUseSubscription);
    expect(screen.getByText("Weitere Möglichkeiten")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Abo-Link einrichten" }));
    expect(onUseSubscription).toHaveBeenCalled();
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
    setUpWithDefaults();

    const qr = await screen.findByTestId("qr");
    const value = qr.getAttribute("data-value") ?? "";
    // Ticket nur im Fragment, nie in der Query
    expect(value).toMatch(/\/connections\/apple-profile#t=TOKEN_/);
    expect(value).not.toContain("?");
    expect(tokenFromHash(new URL(value).hash)).toBe("TOKEN_abcdefghijklmnopqrstuvwxyz0123");
    expect(screen.getByText(/eigenes Passwort nur für dieses Gerät/)).toBeInTheDocument();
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
    setUpWithDefaults();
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
    setUpWithDefaults();
    expect(await screen.findByText(/Warte auf das Gerät/)).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(4100);
    });
    expect(await screen.findByText(/das Gerät hat abgerufen/)).toBeInTheDocument();
    expect(onCreated).toHaveBeenLastCalledWith(expect.objectContaining({ last_accessed_at: "2026-11-29T10:03:00Z" }));
    // Nach dem ersten Abruf: «Weiter» zum Abschluss mit dem, was jetzt auf dem Gerät steht
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByRole("heading", { name: "Fertig eingerichtet" })).toHaveFocus();
    expect(screen.getByText("hocX – Termine (Verein)")).toBeInTheDocument();
    expect(screen.getByText("hocX – Pendenzen (Verein)")).toBeInTheDocument();
    expect(screen.getByText(/Alles ist nur zum Anschauen/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Fertig" })).toBeInTheDocument();
  });

  it("vor dem ersten Abruf: «Später fertigstellen» schliesst", async () => {
    const onClose = vi.fn();
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard(vi.fn(), false, undefined, null, onClose);
    setUpWithDefaults();
    expect(await screen.findByText(/Warte auf das Gerät/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Weiter" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Später fertigstellen" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("zeigt den Fortschritt und wie viel zurzeit passt", async () => {
    renderWizard();
    expect(screen.getByRole("progressbar", { name: "Schritt 1 von 4" })).toHaveAttribute("aria-valuenow", "1");
    fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByRole("progressbar", { name: "Schritt 2 von 4" })).toHaveAttribute("aria-valuenow", "2");
    expect(await screen.findByText("Zurzeit passen 7 Termine und 4 Pendenzen.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: /^Termine/ }));
    expect(screen.getByText("Zurzeit passen 4 Pendenzen.")).toBeInTheDocument();
  });

  it("übernimmt Optionen der Pendenzen", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard();
    toOptions();
    fireEvent.click(screen.getByRole("radio", { name: /^Alle Pendenzen, die ich sehe/ }));
    fireEvent.click(screen.getByRole("switch", { name: /Abhaken in der App/ }));
    fireEvent.click(screen.getByRole("button", { name: "Einrichten" }));
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
    expect(api.createCalDavConnection.mock.calls[0][0]).toMatchObject({ todo_scope: "all", allow_complete: true });
  });
});

describe("Abhaken je nach Berechtigung", () => {
  it("vom Verein gesperrt: Schloss statt Schalter, angelegt wird nur zum Anschauen", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard(vi.fn(), true, undefined, "blocked");
    toOptions();
    expect(screen.queryByRole("switch", { name: /Abhaken in der App/ })).not.toBeInTheDocument();
    expect(screen.getByText("Deine Organisation erlaubt kein Abhaken aus Kalender-Apps.")).toBeInTheDocument();
    expect(screen.getByText("Nur anschauen")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Einrichten" }));
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
    expect(api.createCalDavConnection.mock.calls[0][0]).toMatchObject({ allow_complete: false });
  });

  it("ohne Berechtigung: eigener Grund", () => {
    renderWizard(vi.fn(), false, undefined, "no_permission");
    toOptions();
    expect(screen.getByText("Du darfst in hocX keine Pendenzen erledigen.")).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: /Abhaken in der App/ })).not.toBeInTheDocument();
  });

  it("erlaubt: Schalter, Standard aus", () => {
    renderWizard(vi.fn(), false, undefined, "allowed");
    toOptions();
    expect(screen.getByRole("switch", { name: /Abhaken in der App/ })).not.toBeChecked();
  });
});

describe("Hinweis zweiter Faktor", () => {
  it("warnt nur bei eingeschaltetem Abhaken mit MFA und übernimmt die empfohlene Einschränkung", async () => {
    api.createCalDavConnection.mockResolvedValue(credentials());
    renderWizard(vi.fn(), true);
    toOptions();
    fireEvent.click(screen.getByRole("radio", { name: /^Alle Pendenzen, die ich sehe/ }));
    expect(screen.queryByText(/ersetzt das Gerätepasswort/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("switch", { name: /Abhaken in der App/ }));
    expect(screen.getByText(/ersetzt das Gerätepasswort/)).toBeInTheDocument();
    const restrict = screen.getByRole("button", { name: "Empfohlene Einschränkung übernehmen" });
    fireEvent.click(restrict);
    expect(screen.getByRole("radio", { name: /^Nur meine Pendenzen/ })).toBeChecked();
    // Bei «meine Pendenzen» bleibt der Hinweis, der Knopf verschwindet
    expect(screen.getByText(/ersetzt das Gerätepasswort/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Empfohlene Einschränkung übernehmen" })).not.toBeInTheDocument();

    // Abhaken bleibt trotz MFA erlaubt (User-Entscheid): wird so angelegt
    fireEvent.click(screen.getByRole("button", { name: "Einrichten" }));
    await waitFor(() => expect(api.createCalDavConnection).toHaveBeenCalled());
    expect(api.createCalDavConnection.mock.calls[0][0]).toMatchObject({ todo_scope: "mine", allow_complete: true });
  });

  it("ohne zweiten Faktor kein Hinweis", () => {
    renderWizard(vi.fn(), false);
    toOptions();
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

  it("zählt nur Abrufe mit dem aktuellen Passwort als «erkannt»", () => {
    expect(fetchedSinceSecret({ last_accessed_at: null, secret_created_at: "2026-11-29T10:00:00Z" })).toBe(false);
    expect(fetchedSinceSecret({ last_accessed_at: "2026-11-29T09:00:00Z", secret_created_at: "2026-11-29T10:00:00Z" })).toBe(false);
    expect(fetchedSinceSecret({ last_accessed_at: "2026-11-29T10:05:00Z", secret_created_at: "2026-11-29T10:00:00Z" })).toBe(true);
  });

  it("liest nur gültige Tickets aus dem Fragment", () => {
    expect(tokenFromHash("#t=abcdefghijklmnopqrstuvwxyz")).toBe("abcdefghijklmnopqrstuvwxyz");
    expect(tokenFromHash("#t=<script>")).toBeNull();
    expect(tokenFromHash("#expired")).toBeNull();
  });
});
