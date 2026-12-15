// «Mein Profil» (Design «hocX Benutzerprofil»): Kopf, Bereichsnavigation, Angaben, Sprache,
// Darstellung, Abmelden mit Rückfrage und die Tastaturbedienung der Auswahlen.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const confirm = vi.hoisted(() => vi.fn());
const refresh = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: unknown) => api(url, init) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh, push: vi.fn(), replace: vi.fn() }), usePathname: () => "/profile" }));

import { ShellAccountProvider, type ShellAccount } from "@/contexts/shell-account-context";
import type { NotificationPreferences, SessionInfo, UserSummary } from "@/types/api";

import { ProfileView, profileInitials } from "./profile-view";
import { languageMatches } from "./profile-language-modal";

const session = {
  authenticated: true,
  user: { id: "u1", first_name: "Lena", last_name: "Brunner", display_name: "Lena Brunner", email: "lena@example.org", preferred_language: "de" },
  current_tenant: { id: "t1", name: "Pfadi Falkenstein", require_mfa: true },
  permissions: [],
  roles: [{ id: "r1", name: "Admin", system_key: "admin" }],
  bridge_redirect_url: null,
} as unknown as SessionInfo;

const me = {
  id: "u1",
  first_name: "Lena",
  last_name: "Brunner",
  display_name: "Lena Brunner",
  email: "lena@example.org",
  preferred_language: "de",
  is_active: true,
  joined_at: "2025-03-14",
  external_identity_json: {},
  tenant_id: "t1",
  tenant_name: "Pfadi Falkenstein",
  roles: [{ id: "r1", name: "Admin", system_key: "admin" }],
  login_enabled: true,
  mfa_enabled: false,
  created_at: "2025-03-14T08:00:00Z",
  updated_at: "2025-03-14T08:00:00Z",
} as unknown as UserSummary;

const notifications: NotificationPreferences = {
  preferences: [
    { category: "todo_new", enabled: true, app_enabled: true, mail_locked: false, mail_available: true, app_available: true },
    { category: "exports", enabled: true, app_enabled: true, mail_locked: false, mail_available: true, app_available: true },
    { category: "security_logins", enabled: false, app_enabled: true, mail_locked: false, mail_available: true, app_available: true },
  ],
  has_email: true,
  email_enabled: true,
};

function renderView(section: "profile" | "notifications" | "data" = "profile", overrides: Partial<ShellAccount> = {}, prefs = notifications) {
  const account: ShellAccount = { themePreference: "auto", themeReady: true, selectTheme: vi.fn(), logout: vi.fn(), ...overrides };
  render(
    <ShellAccountProvider value={account}>
      <ProfileView section={section} session={session} me={me} notifications={prefs} />
    </ShellAccountProvider>,
  );
  return account;
}

beforeEach(() => {
  vi.clearAllMocks();
  api.mockResolvedValue({});
});

describe("Kopf und Navigation", () => {
  it("zeigt Person, Rolle, Verein und fehlende MFA als Warnung", () => {
    renderView();
    expect(screen.getByRole("heading", { level: 1, name: "Lena Brunner" })).toBeInTheDocument();
    const hero = screen.getByRole("region", { name: "Konto" });
    expect(within(hero).getByText("lena@example.org")).toBeInTheDocument();
    expect(within(hero).getByText("Pfadi Falkenstein")).toBeInTheDocument();
    expect(within(hero).getByText("MFA fehlt")).toBeInTheDocument();
    expect(within(hero).getByText("LB")).toBeInTheDocument();
  });

  it("führt die Bereiche als Links, der aktuelle mit aria-current (Einrichtung ohne settings.manage)", () => {
    renderView("data");
    const nav = screen.getByRole("navigation", { name: "Profilbereiche" });
    const links = within(nav).getAllByRole("link").filter((link) => link.getAttribute("href")?.startsWith("/profile"));
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/profile", "/profile/notifications", "/profile/security", "/profile/connections", "/profile/data", "/profile/setup",
    ]);
    expect(within(nav).getByRole("link", { name: /Meine Daten/ })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: /^Profil/ })).not.toHaveAttribute("aria-current");
  });

  it("markiert Benachrichtigungen, wenn der E-Mail-Versand fehlt", () => {
    renderView("profile", {}, { ...notifications, email_enabled: false });
    expect(screen.getByRole("img", { name: "E-Mail-Versand nicht eingerichtet" })).toBeInTheDocument();
  });

  it("meldet erst nach der Rückfrage ab", async () => {
    confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const account = renderView();
    const button = screen.getByRole("button", { name: "Abmelden" });
    fireEvent.click(button);
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(account.logout).not.toHaveBeenCalled();
    fireEvent.click(button);
    await waitFor(() => expect(account.logout).toHaveBeenCalledTimes(1));
    expect(confirm).toHaveBeenLastCalledWith(expect.objectContaining({ title: "Abmelden?", tone: "danger" }));
  });
});

describe("Bereich Profil", () => {
  it("zeigt die Angaben nur zum Lesen, mit Eintrittsdatum bei der Rolle", () => {
    renderView();
    expect(screen.getByText("Persönliche Angaben")).toBeInTheDocument();
    expect(screen.getByText("Admin · Mitglied seit 14.03.2025")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("wechselt die Darstellung per Pfeiltaste und meldet das Speichern", () => {
    const account = renderView();
    const group = screen.getByRole("radiogroup", { name: "Darstellung" });
    const auto = within(group).getByRole("radio", { name: "Automatisch" });
    expect(auto).toHaveAttribute("aria-checked", "true");
    expect(auto).toHaveAttribute("tabindex", "0");
    fireEvent.keyDown(auto, { key: "ArrowLeft" });
    expect(account.selectTheme).toHaveBeenCalledWith("dark");
    expect(screen.getByRole("status")).toHaveTextContent("Automatisch gespeichert");
  });

  it("wählt die Sprache im Dialog und speichert sie erst mit «übernehmen»", async () => {
    renderView();
    fireEvent.click(screen.getByRole("button", { name: "Sprache ändern" }));
    const dialog = await screen.findByRole("dialog", { name: "Sprache wählen" });
    const radios = within(dialog).getAllByRole("radio");
    expect(radios).toHaveLength(4);
    const deutsch = within(dialog).getByRole("radio", { name: /Deutsch/ });
    expect(deutsch).toHaveAttribute("aria-checked", "true");
    expect(within(dialog).getByRole("button", { name: "Fertig" })).toBeInTheDocument();
    fireEvent.keyDown(deutsch, { key: "ArrowDown" });
    expect(within(dialog).getByRole("radio", { name: /English/ })).toHaveAttribute("aria-checked", "true");
    // Nur das Laden der eigenen Kontaktdaten (1.17), sonst nichts
    expect(api.mock.calls.filter(([url]) => url !== "/api/users/me/contact")).toEqual([]);
    fireEvent.click(within(dialog).getByRole("button", { name: "English übernehmen" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/users/me", { method: "PATCH", body: JSON.stringify({ preferred_language: "en" }) }));
    expect(refresh).toHaveBeenCalled();
  });

  it("filtert die Sprachen nach Code, Eigenname und englischem Namen", async () => {
    renderView();
    fireEvent.click(screen.getByRole("button", { name: "Sprache ändern" }));
    const dialog = await screen.findByRole("dialog", { name: "Sprache wählen" });
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "French" } });
    expect(within(dialog).getAllByRole("radio")).toHaveLength(1);
    expect(within(dialog).getByText("1 Treffer")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "xyz" } });
    expect(within(dialog).queryAllByRole("radio")).toHaveLength(0);
    expect(within(dialog).getByText("Keine Sprache gefunden.")).toBeInTheDocument();
  });
});

describe("Bereich Benachrichtigungen", () => {
  it("gruppiert die Schalter und nennt die Empfangsadresse", () => {
    renderView("notifications");
    expect(screen.getByText("E-Mails gehen an lena@example.org. Änderungen werden sofort gespeichert.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Pendenzen und Bussen" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Abgaben und Erledigtes" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Sicherheit" })).toBeInTheDocument();
    // je Kategorie «In hocX» und «E-Mail»
    expect(screen.getAllByRole("switch")).toHaveLength(6);
    // Vorgeladen: kein zusätzlicher Abruf
    // Nur das Laden der eigenen Kontaktdaten (1.17), sonst nichts
    expect(api.mock.calls.filter(([url]) => url !== "/api/users/me/contact")).toEqual([]);
  });
});

describe("Bereich Meine Daten", () => {
  it("zeigt Inhalt, Export und den Weg zur Löschung", () => {
    renderView("data");
    expect(screen.getByText("Was drin ist")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Meine Daten herunterladen" })).toBeDisabled();
    expect(screen.getByText(/Dein Konto gehört zu Pfadi Falkenstein/)).toBeInTheDocument();
  });
});

describe("Hilfsfunktionen", () => {
  it("bildet Initialen aus Vor-/Nachname, sonst aus dem Anzeigenamen", () => {
    expect(profileInitials("lena", "brunner", "x")).toBe("LB");
    expect(profileInitials(null, null, "Akela Falk")).toBe("AF");
    expect(profileInitials(null, null, "")).toBe("?");
  });

  it("findet Sprachen über Code und Namen", () => {
    expect(languageMatches("fr", "fr", "de")).toBe(true);
    expect(languageMatches("fr", "Französisch", "de")).toBe(true);
    expect(languageMatches("fr", "french", "de")).toBe(true);
    expect(languageMatches("it", "french", "de")).toBe(false);
  });
});
