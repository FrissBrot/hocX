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

it("mit hitobito verknüpft: Login-Adresse nur lesend, Hinweis und Link zu hitobito", () => {
  const managed = {
    ...me, external_source: "jubla", external_url: "https://db.jubla.ch/people/3",
    external_managed_fields: ["first_name", "last_name", "display_name", "email", "joined_at", "left_at"],
  } as UserSummary;
  render(<ProfileEmailChange me={managed} mailOff={false} />);
  expect(screen.queryByRole("button", { name: "Ändern" })).toBeNull();
  expect(screen.getByText("Verwaltet über hitobito (jubla.db)")).toBeInTheDocument();
  const link = screen.getByRole("link", { name: /In jubla.db öffnen/ });
  expect(link).toHaveAttribute("href", "https://db.jubla.ch/people/3");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
});

it("zeigt eine Login-Adresse aus hitobito als wartend auf Bestätigung", () => {
  const managed = {
    ...me, external_source: "jubla", external_url: null, external_managed_fields: ["email"], external_pending_email: true,
    pending_email: "neu@example.org", pending_email_expires_at: null,
  } as unknown as UserSummary;
  render(<ProfileEmailChange me={managed} mailOff={false} />);
  expect(screen.getByText(/Änderung aus hitobito wartet auf Bestätigung: neu@example.org/)).toBeInTheDocument();
  expect(screen.getByText("Ändern in jubla.db")).toBeInTheDocument();
  // Die Person selbst kann eine unerwartete Änderung abbrechen
  expect(screen.getByRole("button", { name: "Änderung abbrechen" })).toBeEnabled();
});
