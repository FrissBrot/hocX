import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api/client")>()), browserApiFetch: apiFetch }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn() }));

import { ApiError } from "@/lib/api/client";
import { EMPTY_CONTACT } from "@/lib/contacts/contact-format";
import { ProfileContactSection } from "./profile-contact-section";

describe("Mein Profil › Kontaktdaten (1.17, Selbstbearbeitung)", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  it("bearbeitet die eigenen Angaben nur über /users/me (ohne Personen-ID)", async () => {
    apiFetch.mockResolvedValueOnce(EMPTY_CONTACT);
    const onSaved = vi.fn();
    render(<ProfileContactSection onSaved={onSaved} />);
    fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
    const dialog = await screen.findByRole("dialog", { name: "Meine Kontaktdaten" });
    expect(within(dialog).getByRole("button", { name: "Speichern" })).toBeDisabled();
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Strasse und Nr." }), { target: { value: "Dorfweg 3" } });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "PLZ" }), { target: { value: "3000" } });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Ort" }), { target: { value: "Bern" } });
    apiFetch.mockResolvedValueOnce({ ...EMPTY_CONTACT, street: "Dorfweg 3", zip: "3000", town: "Bern", country: "CH" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(apiFetch).toHaveBeenLastCalledWith("/api/users/me/contact", { method: "PATCH", body: JSON.stringify({ street: "Dorfweg 3", zip: "3000", town: "Bern" }) });
    expect(screen.getByText("3000 Bern")).toBeTruthy();
    expect(onSaved).toHaveBeenCalledWith("Kontaktdaten gespeichert.");
  });

  it("zeigt den eigenen Verlauf", async () => {
    apiFetch.mockImplementation(async (path: string) => path.endsWith("/history")
      ? [{ field: "town", old_value: "Thun", new_value: "Bern", source: "self", changed_at: "2026-12-01T10:00:00Z", actor_name: "Anna Muster" }]
      : { ...EMPTY_CONTACT, town: "Bern" });
    render(<ProfileContactSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Mein Verlauf" }));
    const dialog = await screen.findByRole("dialog", { name: "Verlauf meiner Kontaktdaten" });
    expect(await within(dialog).findByText("Thun")).toBeTruthy();
    expect(within(dialog).getByText("Anna Muster (selbst)")).toBeTruthy();
    expect(apiFetch).toHaveBeenCalledWith("/api/users/me/contact/history");
  });

  it("zeigt Titel und Hinweis der eigenen Sicht, leere Felder als Strich", async () => {
    apiFetch.mockResolvedValueOnce(EMPTY_CONTACT);
    render(<ProfileContactSection />);
    expect(await screen.findByText("Du siehst nur deine eigenen Angaben. Änderungen stehen mit dem alten Wert im Verlauf.")).toBeTruthy();
    expect(screen.getByText("Meine Kontaktdaten")).toBeTruthy();
    expect(screen.getAllByText("–").length).toBeGreaterThan(0);
  });

  it("ohne zweiten Faktor: Hinweis mit Bestätigung statt eines Fehlers", async () => {
    apiFetch.mockRejectedValueOnce(new ApiError("mfa", "auth", 403, { code: "contact_details_mfa_required" }));
    render(<ProfileContactSection />);
    expect(await screen.findByText(/Geschützt mit zweitem Faktor\. Deine Kontaktdaten zeigt hocX erst nach der Bestätigung/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Mit zweitem Faktor bestätigen" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Erneut versuchen" })).toBeNull();
  });
});
