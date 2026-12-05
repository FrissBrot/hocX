import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { NotificationPreferencesPanel } from "./notification-preferences-panel";

const channels = { mail_locked: false, mail_available: true, app_available: true };
const loaded = {
  preferences: [
    { category: "todo_new", enabled: true, app_enabled: true, ...channels },
    { category: "todo_reminders", enabled: true, app_enabled: true, ...channels },
    { category: "account", enabled: true, app_enabled: true, ...channels, mail_locked: true },
    { category: "storage_alerts", enabled: false, app_enabled: true, ...channels, mail_available: false },
  ],
  has_email: true,
  email_enabled: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  api.mockImplementation((_url: string, init?: { method?: string; body?: string }) =>
    Promise.resolve(init?.method === "PUT"
      ? { ...loaded, preferences: loaded.preferences.map((p) => (p.category === "todo_reminders" ? { ...p, enabled: false } : p)) }
      : loaded));
});

it("saves a mail switch immediately", async () => {
  render(<NotificationPreferencesPanel open />);
  const reminders = await screen.findByRole("switch", { name: "Erinnerungen an Aufgaben per E-Mail" });
  fireEvent.click(reminders);
  await waitFor(() => expect(reminders).not.toBeChecked());
  const put = api.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(JSON.parse(put![1].body)).toEqual({ preferences: [{ category: "todo_reminders", enabled: false }] });
});

it("saves the app channel separately", async () => {
  render(<NotificationPreferencesPanel open />);
  const app = await screen.findByRole("switch", { name: "Neue Aufgaben in hocX" });
  fireEvent.click(app);
  await waitFor(() => expect(api.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(true));
  const put = api.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(JSON.parse(put![1].body)).toEqual({ preferences: [{ category: "todo_new", app_enabled: false }] });
});

it("keeps at least one channel on", async () => {
  render(<NotificationPreferencesPanel open />);
  // Speicher nur in hocX: der einzige Kanal lässt sich nicht abschalten
  const storage = await screen.findByRole("switch", { name: "Speicher in hocX" });
  fireEvent.click(storage);
  expect(toast).toHaveBeenCalledWith("Mindestens ein Weg bleibt eingeschaltet.", "info");
  expect(api.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
});

it("shows mandatory mail as always on and admin categories as admin-only", async () => {
  render(<NotificationPreferencesPanel open />);
  expect(await screen.findByText("Konto und Sicherheit")).toBeInTheDocument();
  expect(screen.queryByRole("switch", { name: "Konto und Sicherheit per E-Mail" })).not.toBeInTheDocument();
  expect(screen.getByText("Immer")).toBeInTheDocument();
  expect(screen.getByText("Nur Admins")).toBeInTheDocument();
});

it("explains missing email and disabled platform delivery", async () => {
  api.mockResolvedValue({ ...loaded, has_email: false, email_enabled: false });
  render(<NotificationPreferencesPanel open />);
  expect(await screen.findByText(/keine E-Mail-Adresse/)).toBeInTheDocument();
  expect(screen.getByText(/noch nicht eingerichtet/)).toBeInTheDocument();
});

it("Ladefehler: Fehler mit «Erneut laden» statt endlos «Wird geladen …» (1.12.2)", async () => {
  api.mockImplementationOnce(() => Promise.reject(new Error("Server nicht erreichbar")));
  render(<NotificationPreferencesPanel open />);
  fireEvent.click(await screen.findByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("switch", { name: "Erinnerungen an Aufgaben per E-Mail" })).toBeInTheDocument();
});
