import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) };
});

import { ApiError } from "@/lib/api/client";
import EmailChangeVetoPage from "./page";

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/auth/email-change-veto#token=veto123");
  api.mockResolvedValue({ result: "cancelled" });
});

it("entfernt das Token, löst erst per Knopf aus und bricht ab (Tastatur)", async () => {
  render(<EmailChangeVetoPage />);
  const button = await screen.findByRole("button", { name: /Das war ich nicht/ });
  expect(window.location.hash).toBe("");
  expect(api).not.toHaveBeenCalled();
  button.focus();
  expect(document.activeElement).toBe(button);
  fireEvent.click(button);
  expect(await screen.findByRole("heading", { name: "Änderung abgebrochen" })).toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/auth/email-change/veto", expect.objectContaining({ method: "POST", body: JSON.stringify({ token: "veto123" }) }));
  expect(screen.getByRole("link", { name: "Passwort ändern" })).toHaveAttribute("href", "/auth/forgot-password");
});

it("schon wirksam: sagt das und nennt den Weg über die Organisation", async () => {
  api.mockResolvedValue({ result: "already_applied" });
  render(<EmailChangeVetoPage />);
  fireEvent.click(await screen.findByRole("button", { name: /Das war ich nicht/ }));
  expect(await screen.findByRole("heading", { name: "Änderung war schon wirksam" })).toBeInTheDocument();
});

it("ungültiger Link bzw. ohne Token", async () => {
  api.mockRejectedValue(new ApiError("x", "validation", 400, { code: "link_invalid" }));
  render(<EmailChangeVetoPage />);
  fireEvent.click(await screen.findByRole("button", { name: /Das war ich nicht/ }));
  expect(await screen.findByRole("heading", { name: "Link ungültig" })).toBeInTheDocument();
});

it("ohne Token im Fragment: direkt ungültig", async () => {
  window.history.replaceState(null, "", "/auth/email-change-veto");
  render(<EmailChangeVetoPage />);
  expect(await screen.findByRole("heading", { name: "Link ungültig" })).toBeInTheDocument();
});
