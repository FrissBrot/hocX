// «Mein Profil» auf dem Smartphone (1.11, Design «hocX Profil Mobile»): Einstieg mit allen Bereichen,
// Bereiche als Bildschirme mit «‹ Profil», Angaben ohne Bearbeiten, Benachrichtigungen als
// Schalterlisten, Abmelden mit Rückfrage, Darstellung per Pfeiltaste.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const params = vi.hoisted(() => ({ value: new URLSearchParams() }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: unknown) => api(url, init) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/profile",
  useSearchParams: () => params.value,
}));

import { ShellAccountProvider, type ShellAccount } from "@/contexts/shell-account-context";
import type { NotificationPreferences, SessionInfo, UserSummary } from "@/types/api";

import { ProfileMobileView, type ProfileMobileProps } from "./profile-mobile";

const session = {
  authenticated: true,
  user: { id: "u1", first_name: "Mia", last_name: "Steiner", display_name: "Mia Steiner", email: "mia@example.org", preferred_language: "de" },
  current_tenant: { id: "t1", name: "Pfadi Falkenstein", require_mfa: false },
  permissions: ["meetings.read"],
  roles: [],
  bridge_redirect_url: null,
} as unknown as SessionInfo;

const me = {
  id: "u1",
  first_name: "Mia",
  last_name: "Steiner",
  display_name: "Mia Steiner",
  email: "mia@example.org",
  preferred_language: "de",
  joined_at: "2019-08-14",
  roles: [],
  mfa_enabled: true,
} as unknown as UserSummary;

// Form ab 1.11 (Benachrichtigungen in der App): Kanal «In hocX» und «E-Mail» je Kategorie
function pref(category: string, enabled: boolean) {
  return { category, enabled, app_enabled: true, mail_locked: false, mail_available: true, app_available: true };
}

const notifications: NotificationPreferences = {
  preferences: [
    pref("todo_new", true),
    pref("exports", false),
  ],
  has_email: true,
  email_enabled: true,
};

function renderMobile(overrides: Partial<ProfileMobileProps> = {}, account: Partial<ShellAccount> = {}) {
  const shell: ShellAccount = { themePreference: "auto", themeReady: true, selectTheme: vi.fn(), logout: vi.fn(), ...account };
  const props: ProfileMobileProps = {
    section: "profile",
    hub: true,
    session,
    me,
    notifications,
    initials: "MS",
    displayName: "Mia Steiner",
    email: "mia@example.org",
    tenantName: "Pfadi Falkenstein",
    roles: "Schreiber",
    mfaBadge: { variant: "success", label: "MFA aktiv" },
    mailOff: false,
    onLogout: vi.fn(),
    ...overrides,
  };
  render(
    <ShellAccountProvider value={shell}>
      <ProfileMobileView {...props} />
    </ShellAccountProvider>,
  );
  return { props, shell };
}

beforeEach(() => {
  vi.clearAllMocks();
  params.value = new URLSearchParams();
  api.mockImplementation((url: string) => {
    if (url === "/api/calendar-feeds") return Promise.resolve([{ kind: "events", status: "active" }]);
    if (url === "/api/caldav-connections") return Promise.resolve([{ status: "active" }, { status: "invalid" }]);
    return Promise.resolve({});
  });
});

describe("Einstieg", () => {
  it("zeigt Person, alle Bereiche als Links und die Zahl aktiver Verbindungen", async () => {
    renderMobile();
    expect(screen.getByRole("heading", { level: 1, name: "Mia Steiner" })).toBeInTheDocument();
    const hero = screen.getByRole("region", { name: "Konto" });
    expect(within(hero).getByText("MFA aktiv")).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Profilbereiche" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/profile/account",
      "/profile/notifications",
      "/profile/security",
      "/profile/connections",
      "/profile/data",
      // persönliche Einrichtungsschritte: Konto ohne settings.manage (wie am Computer)
      "/profile/setup",
    ]);
    // Kalender-Abo + ein gültiges Gerät (das ungültige zählt nicht)
    expect(await within(nav).findByText("2 aktiv")).toBeInTheDocument();
  });

  it("markiert fehlenden Mailversand bei den Benachrichtigungen", () => {
    renderMobile({ mailOff: true });
    const link = screen.getByRole("link", { name: /Benachrichtigungen/ });
    expect(within(link).getByRole("img", { name: "E-Mail-Versand nicht eingerichtet" })).toBeInTheDocument();
  });

  it("Abmelden ganz unten fragt als Blatt von unten nach", async () => {
    const { shell } = renderMobile();
    fireEvent.click(screen.getByRole("button", { name: "Abmelden" }));
    const sheet = await screen.findByRole("dialog", { name: "Abmelden?" });
    expect(sheet.closest(".modal-shell") ?? sheet).toHaveClass("modal-sheet");
    fireEvent.click(within(sheet).getByRole("button", { name: "Abmelden" }));
    await waitFor(() => expect(shell.logout).toHaveBeenCalled());
  });

  it("Abbrechen im Blatt meldet nicht ab", async () => {
    const { shell } = renderMobile();
    fireEvent.click(screen.getByRole("button", { name: "Abmelden" }));
    const sheet = await screen.findByRole("dialog", { name: "Abmelden?" });
    fireEvent.click(within(sheet).getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Abmelden?" })).not.toBeInTheDocument());
    expect(shell.logout).not.toHaveBeenCalled();
  });
});

describe("Bildschirme", () => {
  it("Angaben: Zurück zum Profil, Werte ohne Bearbeiten, Sprache und Darstellung", () => {
    const { shell } = renderMobile({ hub: false });
    expect(screen.getByRole("link", { name: "Profil" })).toHaveAttribute("href", "/profile");
    expect(screen.getByRole("heading", { level: 1, name: "Angaben" })).toBeInTheDocument();
    const personal = screen.getByRole("region", { name: "Persönliche Angaben" });
    expect(within(personal).getByText("Steiner")).toBeInTheDocument();
    expect(within(personal).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Deutsch/ })).toBeInTheDocument();
    // Darstellung: Pfeiltaste wählt (Radiogruppe)
    const group = screen.getByRole("radiogroup", { name: "Darstellung" });
    const checked = within(group).getByRole("radio", { checked: true });
    checked.focus();
    fireEvent.keyDown(checked, { key: "ArrowRight" });
    expect(shell.selectTheme).toHaveBeenCalledWith("light");
  });

  it("Benachrichtigungen: Schalter je Art und Kanal, speichert sofort, Sicherheit immer", async () => {
    api.mockResolvedValue({ ...notifications, preferences: [pref("todo_new", false), pref("exports", false)] });
    renderMobile({ hub: false, section: "notifications" });
    expect(screen.getByText("Immer")).toBeInTheDocument();
    // je Zeile «In hocX», dann «E-Mail»: E-Mail für neue Pendenzen ausschalten («In hocX» bleibt an)
    const toggle = screen.getAllByRole("switch")[1];
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/users/me/notification-preferences", expect.objectContaining({ method: "PUT" })));
  });

  it("Verbindungen mit Unteransicht: der Bereichskopf weicht dem Kopf der Unteransicht", () => {
    params.value = new URLSearchParams("view=calendar");
    renderMobile({ hub: false, section: "connections", children: <p>Inhalt</p> });
    expect(screen.queryByRole("link", { name: "Profil" })).not.toBeInTheDocument();
    expect(screen.getByText("Inhalt")).toBeInTheDocument();
  });

  it("Sicherheit: Faktoren und Geräte als Liste, anderes Gerät abmelden nach Rückfrage als Blatt", async () => {
    api.mockImplementation((url: string, init?: { method?: string }) => {
      if (url === "/api/users/me/mfa")
        return Promise.resolve({ required: true, has_factors: true, can_add_passkey_here: true, preferred_factor_type: "totp", factors: [{ id: "f1", factor_type: "totp", label: null, created_at: "2026-05-12T08:00:00Z", last_used_at: null }] });
      if (url === "/api/users/me/sessions")
        return Promise.resolve({ legacy_session: false, sessions: [
          { id: "s1", current: true, user_agent_family: "iPhone · Safari", host: null, created_at: "2026-12-01T08:00:00Z", last_seen_at: "2026-12-02T08:00:00Z", mfa: true, via_bridge: false },
          { id: "s2", current: false, user_agent_family: "MacBook · Chrome", host: null, created_at: "2026-11-01T08:00:00Z", last_seen_at: "2026-12-01T08:00:00Z", mfa: true, via_bridge: false },
        ] });
      if (url === "/api/users/me/devices") return Promise.resolve([]);
      if (url === "/api/users/me/sessions/s2" && init?.method === "DELETE") return Promise.resolve({});
      return Promise.resolve([]);
    });
    renderMobile({ hub: false, section: "security" });
    expect(await screen.findByText("iPhone · Safari")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Passwort ändern/ })).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    const other = screen.getByRole("button", { name: /MacBook · Chrome/ });
    fireEvent.click(other);
    const sheet = await screen.findByRole("dialog");
    expect(sheet.closest(".modal-shell") ?? sheet).toHaveClass("modal-sheet");
    fireEvent.click(within(sheet).getAllByRole("button").find((button) => button.classList.contains("button-danger")) as HTMLElement);
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/users/me/sessions/s2", expect.objectContaining({ method: "DELETE" })));
  });

  it("Meine Daten: Inhalt des Exports und Hinweis zum Löschen", () => {
    renderMobile({ hub: false, section: "data" });
    expect(screen.getByText("Konto und Profil")).toBeInTheDocument();
    expect(screen.getAllByText(/Pfadi Falkenstein/).length).toBeGreaterThan(0);
  });
});
