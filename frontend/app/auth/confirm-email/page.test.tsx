import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) };
});

import { ApiError } from "@/lib/api/client";
import ConfirmEmailPage from "./page";

const PREVIEW = { purpose: "email_change", display_name: "Berta B", email: "neu@example.com", tenant_name: "Pfadi Test", email_available: true };

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/auth/confirm-email#token=abc123");
  api.mockImplementation((url: string) => {
    if (url.endsWith("/preview")) return Promise.resolve(PREVIEW);
    if (url.endsWith("/confirm")) return Promise.resolve({ purpose: "email_change", email: "neu@example.com" });
    return Promise.reject(new Error(`unerwartet: ${url}`));
  });
});

it("entfernt das Token aus der Adresse und bestätigt erst per Knopf (Tastatur)", async () => {
  render(<ConfirmEmailPage />);
  const button = await screen.findByRole("button", { name: "Bestätigen" });
  expect(window.location.hash).toBe("");
  expect(api).toHaveBeenCalledTimes(1);
  expect(api.mock.calls[0][1].body).toBe(JSON.stringify({ token: "abc123" }));
  button.focus();
  expect(document.activeElement).toBe(button);
  fireEvent.click(button);
  expect(await screen.findByRole("heading", { name: "Login-E-Mail geändert" })).toBeInTheDocument();
  expect(api).toHaveBeenLastCalledWith("/api/auth/account-link/confirm", expect.objectContaining({ method: "POST", body: JSON.stringify({ token: "abc123" }) }));
});

it("zeigt eine vergebene Adresse nur der Person mit dem Link", async () => {
  api.mockImplementation((url: string) => (url.endsWith("/preview") ? Promise.resolve({ ...PREVIEW, email_available: false }) : Promise.reject(new Error(url))));
  render(<ConfirmEmailPage />);
  expect(await screen.findByRole("heading", { name: "Diese Adresse ist schon vergeben" })).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Pfadi Test");
});

it("meldet einen Konflikt beim Bestätigen (Wettlauf) wie eine vergebene Adresse", async () => {
  api.mockImplementation((url: string) => {
    if (url.endsWith("/preview")) return Promise.resolve(PREVIEW);
    return Promise.reject(new ApiError("x", "conflict", 409, { code: "login_email_unavailable", message: "x" }));
  });
  render(<ConfirmEmailPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Bestätigen" }));
  await waitFor(() => expect(screen.getByRole("heading", { name: "Diese Adresse ist schon vergeben" })).toBeInTheDocument());
});

it("ungültiger Link", async () => {
  api.mockImplementation(() => Promise.reject(new ApiError("x", "backend", 404, { code: "link_invalid", message: "x" })));
  render(<ConfirmEmailPage />);
  expect(await screen.findByRole("heading", { name: "Link ungültig" })).toBeInTheDocument();
});

it("Konto ohne zweiten Faktor: nennt die Haltefrist statt «geändert» (1.13)", async () => {
  api.mockImplementation((url: string) => {
    if (url.endsWith("/preview")) return Promise.resolve(PREVIEW);
    return Promise.resolve({ purpose: "email_change_held", email: "neu@example.com", effective_at: "2026-12-05T10:00:00Z" });
  });
  render(<ConfirmEmailPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Bestätigen" }));
  expect(await screen.findByRole("heading", { name: "Neue Login-E-Mail bestätigt" })).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("neu@example.com");
});
