import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) };
});

import { ApiError } from "@/lib/api/client";
import FactorVetoPage from "./page";

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/auth/factor-veto#token=f123");
  api.mockResolvedValue({ result: "removed" });
});

it("entfernt das Token aus der Adresse und entfernt den Faktor erst per Knopf (Tastatur)", async () => {
  render(<FactorVetoPage />);
  const button = await screen.findByRole("button", { name: /Das war ich nicht/ });
  expect(window.location.hash).toBe("");
  expect(api).not.toHaveBeenCalled();
  button.focus();
  expect(document.activeElement).toBe(button);
  fireEvent.click(button);
  expect(await screen.findByRole("heading", { name: "Faktor entfernt" })).toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/auth/factor-veto", expect.objectContaining({ method: "POST", body: JSON.stringify({ token: "f123" }) }));
});

it("ungültiger Link", async () => {
  api.mockRejectedValue(new ApiError("x", "validation", 400, { code: "link_invalid" }));
  render(<FactorVetoPage />);
  fireEvent.click(await screen.findByRole("button", { name: /Das war ich nicht/ }));
  expect(await screen.findByRole("heading", { name: "Link ungültig" })).toBeInTheDocument();
});

it("einziger Faktor: nur Sitzungen beendet, Hinweis auf die Organisation", async () => {
  api.mockResolvedValue({ result: "sessions_ended" });
  render(<FactorVetoPage />);
  fireEvent.click(await screen.findByRole("button", { name: /Das war ich nicht/ }));
  expect(await screen.findByRole("heading", { name: "Sitzungen beendet" })).toBeInTheDocument();
});
