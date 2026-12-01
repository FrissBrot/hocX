// Eigene Login-E-Mail ändern (1.10): ausstehend bis zur Bestätigung, abbrechbar, Tastatur.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: unknown) => api(url, init) };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import type { UserSummary } from "@/types/api";

import { ProfileEmailChange } from "./profile-email-change";

const me = { id: "u1", display_name: "Lena", email: "lena@example.org", pending_email: null, pending_email_expires_at: null } as unknown as UserSummary;

beforeEach(() => {
  vi.clearAllMocks();
});

it("sendet die neue Adresse und zeigt sie als ausstehend", async () => {
  api.mockResolvedValue({ ...me, pending_email: "neu@example.org", pending_email_expires_at: "2026-12-01T10:00:00Z" });
  render(<ProfileEmailChange me={me} mailOff={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Ändern" }));
  const input = await screen.findByLabelText(/Neue E-Mail-Adresse/);
  const submit = screen.getByRole("button", { name: "Link senden" });
  expect(submit).toBeDisabled();
  fireEvent.change(input, { target: { value: "Neu@example.org" } });
  expect(submit).toBeEnabled();
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/users/me/email-change", expect.objectContaining({ method: "POST", body: JSON.stringify({ email: "Neu@example.org" }) })));
  expect(await screen.findByText(/Ausstehend: neu@example.org/)).toBeInTheDocument();
  expect(screen.getByText("lena@example.org")).toBeInTheDocument();
});

it("bricht eine ausstehende Änderung ab", async () => {
  api.mockResolvedValue(me);
  render(<ProfileEmailChange me={{ ...me, pending_email: "neu@example.org", pending_email_expires_at: null }} mailOff={false} />);
  expect(screen.getByText(/Ausstehend: neu@example.org/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Änderung abbrechen" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/users/me/email-change", expect.objectContaining({ method: "DELETE" })));
  await waitFor(() => expect(screen.queryByText(/Ausstehend/)).toBeNull());
});

it("ohne Mailversand nicht änderbar", () => {
  render(<ProfileEmailChange me={me} mailOff />);
  expect(screen.getByRole("button", { name: "Ändern" })).toBeDisabled();
});
