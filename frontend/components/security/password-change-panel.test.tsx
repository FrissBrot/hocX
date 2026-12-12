import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (url: string, init?: unknown) => api(url, init) };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { PasswordChangePanel } from "./password-change-panel";

const store = vi.fn().mockResolvedValue(undefined);
class FakePasswordCredential {
  constructor(public data: { id: string; password: string; name?: string }) {}
}

beforeEach(() => {
  vi.clearAllMocks();
  api.mockResolvedValue({});
  (window as unknown as { PasswordCredential: unknown }).PasswordCredential = FakePasswordCredential;
  Object.defineProperty(navigator, "credentials", { value: { store }, configurable: true });
});
afterEach(() => {
  delete (window as unknown as { PasswordCredential?: unknown }).PasswordCredential;
  Object.defineProperty(navigator, "credentials", { value: undefined, configurable: true });
});

it("benennt die Felder für Passwort-Manager und bietet nach der Änderung «Speichern?» an", async () => {
  const { container } = render(<PasswordChangePanel email="ich@example.com" displayName="Ich" />);
  expect(container.querySelector('input[name="username"]')).toHaveAttribute("autocomplete", "username");
  const current = container.querySelector('input[name="current-password"]') as HTMLInputElement;
  const fields = container.querySelectorAll('input[name="new-password"], input[name="confirm-password"]');
  expect(current).toHaveAttribute("autocomplete", "current-password");
  expect(fields).toHaveLength(2);
  fireEvent.change(current, { target: { value: "Altes-Passwort-2026" } });
  fields.forEach((field) => fireEvent.change(field, { target: { value: "Tanne-Kiesel-Wolke-7" } }));
  fireEvent.submit(current.form as HTMLFormElement);
  await waitFor(() => expect(store).toHaveBeenCalledTimes(1));
  expect(store.mock.calls[0][0]).toMatchObject({ data: { id: "ich@example.com", password: "Tanne-Kiesel-Wolke-7", name: "Ich" } });
});
