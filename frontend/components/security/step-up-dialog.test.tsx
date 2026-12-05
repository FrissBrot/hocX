import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const passkeys = vi.hoisted(() => ({ supported: false }));
vi.mock("@/lib/api/client", () => ({
  ApiError: class ApiError extends Error {},
  browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init),
}));
vi.mock("@/lib/webauthn", () => ({ browserSupportsPasskeys: () => passkeys.supported, getPasskeyAssertion: vi.fn() }));

import { StepUpDialog } from "./step-up-dialog";

beforeEach(() => {
  vi.clearAllMocks();
  passkeys.supported = false;
});

it("asks for the app code and confirms the step-up", async () => {
  api.mockImplementation((url: string, init?: { method?: string }) =>
    Promise.resolve(init?.method === "POST" ? { auth_time: "2026-11-20T10:00:00Z" } : { methods: ["totp", "passkey"], auth_time: null }));
  const done = vi.fn();
  render(<StepUpDialog open onDone={done} />);
  const input = await screen.findByLabelText(/Code aus der Authenticator-App/);
  // Passkey wird ohne Browser-Unterstützung nicht angeboten - keine Auswahl
  expect(screen.queryByRole("tab", { name: "Passkey" })).not.toBeInTheDocument();
  const confirm = screen.getByRole("button", { name: "Bestätigen" });
  expect(confirm).toBeDisabled();
  fireEvent.change(input, { target: { value: "12a3456" } });
  expect(input).toHaveValue("123456");
  fireEvent.click(confirm);
  await waitFor(() => expect(done).toHaveBeenCalledWith(true));
  const post = api.mock.calls.find(([, init]) => init?.method === "POST");
  expect(post![0]).toBe("/api/auth/step-up");
  expect(JSON.parse(post![1].body)).toEqual({ method: "totp", code: "123456" });
});

it("uses the password for accounts without factor and shows errors", async () => {
  api.mockImplementation((_url: string, init?: { method?: string }) =>
    init?.method === "POST"
      ? Promise.reject(new Error("Passwort ist nicht korrekt"))
      : Promise.resolve({ methods: ["password"], auth_time: null }));
  const done = vi.fn();
  render(<StepUpDialog open onDone={done} />);
  fireEvent.change(await screen.findByLabelText(/Dein Passwort/), { target: { value: "falsch" } });
  fireEvent.click(screen.getByRole("button", { name: "Bestätigen" }));
  expect(await screen.findByText("Passwort ist nicht korrekt")).toBeInTheDocument();
  expect(done).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(done).toHaveBeenCalledWith(false);
});

it("explains when no confirmation is possible here instead of loading forever", async () => {
  // Konto nur mit Passkey, aber hier nicht nutzbar (Vereins-Domain bzw. Browser ohne Passkeys):
  // das Backend bzw. der Browserfilter lässt keine Methode übrig.
  api.mockResolvedValue({ methods: ["passkey"], auth_time: null });
  const done = vi.fn();
  render(<StepUpDialog open onDone={done} />);
  expect(await screen.findByText(/keine Bestätigung möglich/)).toBeInTheDocument();
  expect(screen.queryByText("Wird geladen …")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Bestätigen" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(done).toHaveBeenCalledWith(false);
});

it("preselects the account's default method (passkey) instead of the first one", async () => {
  passkeys.supported = true;
  api.mockResolvedValue({ methods: ["totp", "passkey"], preferred: "passkey", auth_time: null });
  render(<StepUpDialog open onDone={vi.fn()} />);
  expect(await screen.findByText(/Bestätige mit deinem Passkey/)).toBeInTheDocument();
  expect(screen.queryByLabelText(/Code aus der Authenticator-App/)).not.toBeInTheDocument();
});

it("falls back to the first method when the default is not usable here", async () => {
  api.mockResolvedValue({ methods: ["totp", "passkey"], preferred: "passkey", auth_time: null });
  render(<StepUpDialog open onDone={vi.fn()} />);
  expect(await screen.findByLabelText(/Code aus der Authenticator-App/)).toBeInTheDocument();
});

it("shows the reason of the calling action instead of the default text", async () => {
  api.mockResolvedValue({ methods: ["password"], auth_time: null });
  render(<StepUpDialog open onDone={vi.fn()} description="Eine Verbindung zu Claude gibt Daten frei." />);
  expect(await screen.findByText("Eine Verbindung zu Claude gibt Daten frei.")).toBeInTheDocument();
});

it("explains a session used from another place or network (reason location_changed)", async () => {
  api.mockImplementation(() => Promise.resolve({ methods: ["password"], auth_time: null }));
  render(<StepUpDialog open onDone={vi.fn()} description="Andere Erklärung" reason="location_changed" />);
  expect(await screen.findByText(/von einem anderen Ort oder Netz aus genutzt/)).toBeInTheDocument();
  expect(screen.queryByText("Andere Erklärung")).not.toBeInTheDocument();
});

it("binds the confirmation to the request and returns the one-time token (1.13)", async () => {
  api.mockImplementation((_url: string, init?: { method?: string }) =>
    Promise.resolve(init?.method === "POST" ? { auth_time: "2026-12-04T10:00:00Z", confirmation: "einmal" } : { methods: ["totp"], auth_time: null }));
  const done = vi.fn();
  const binding = { method: "POST", path: "/api/users/me/email-change", body_sha256: "a".repeat(64) };
  render(<StepUpDialog open onDone={done} binding={binding} />);
  expect(await screen.findByText(/genau diese Aktion/)).toBeInTheDocument();
  fireEvent.change(await screen.findByLabelText(/Code aus der Authenticator-App/), { target: { value: "123456" } });
  // Tastatur: Enter im Formular bestätigt
  fireEvent.submit(screen.getByRole("button", { name: "Bestätigen" }).closest("form")!);
  await waitFor(() => expect(done).toHaveBeenCalledWith("einmal"));
  const post = api.mock.calls.find(([, init]) => init?.method === "POST");
  expect(JSON.parse(post![1].body)).toEqual({ method: "totp", code: "123456", binding });
});

it("says when the organisation requires the passkey", async () => {
  passkeys.supported = true;
  api.mockResolvedValue({ methods: ["passkey"], passkey_required: true, auth_time: null });
  render(<StepUpDialog open onDone={vi.fn()} />);
  expect(await screen.findByText(/verlangt dafür deinen Passkey/)).toBeInTheDocument();
  expect(screen.queryByLabelText(/Code aus der Authenticator-App/)).not.toBeInTheDocument();
});
