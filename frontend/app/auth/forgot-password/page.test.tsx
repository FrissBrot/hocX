import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) };
});

import { ApiError } from "@/lib/api/client";
import ForgotPasswordPage from "./page";

beforeEach(() => {
  vi.clearAllMocks();
});

it("always confirms the same way, whether the account exists or not", async () => {
  api.mockImplementation((url: string) => Promise.resolve(url.endsWith("/available") ? { enabled: true } : { status: "ok" }));
  render(<ForgotPasswordPage />);
  const field = screen.getByLabelText("E-Mail");
  expect(field).toHaveFocus();
  const submit = screen.getByRole("button", { name: "Link senden" });
  expect(submit).toBeDisabled();
  fireEvent.change(field, { target: { value: "  anna@example.com " } });
  fireEvent.submit(field.closest("form")!);
  const heading = await screen.findByRole("heading", { name: "Schau in dein Postfach" });
  expect(screen.getByText("Falls es ein Konto mit anna@example.com gibt, ist ein Link unterwegs. Er gilt 60 Minuten.")).toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/auth/password-reset/request", { method: "POST", body: JSON.stringify({ email: "anna@example.com" }) });
  await waitFor(() => expect(heading).toHaveFocus());
  expect(screen.getByRole("link", { name: "Zur Anmeldung" })).toHaveAttribute("href", "/login");
});

it("shows a rate limit in the UI language and warns when email delivery is disturbed", async () => {
  api.mockImplementation((url: string) =>
    url.endsWith("/available")
      ? Promise.resolve({ enabled: true, disturbed: true })
      : Promise.reject(new ApiError("Too many", "backend", 429, { code: "rate_limited", message: "Too many" })));
  render(<ForgotPasswordPage />);
  expect(await screen.findByText(/E-Mail-Versand ist zurzeit gestört/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("E-Mail"), { target: { value: "anna@example.com" } });
  fireEvent.click(screen.getByRole("button", { name: "Link senden" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Zu viele Versuche."));
  expect(screen.getByRole("link", { name: /Zurück/ })).toHaveAttribute("href", "/login");
});
