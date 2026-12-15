import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, stepUp, toast, confirm } = vi.hoisted(() => ({ apiFetch: vi.fn(), stepUp: vi.fn(), toast: vi.fn(), confirm: vi.fn() }));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: apiFetch,
  requestStepUp: stepUp,
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

import { ApiError } from "@/lib/api/client";
import { EMPTY_CONTACT } from "@/lib/contacts/contact-format";
import { PersonContactSection } from "./person-contact-section";

const contact = { ...EMPTY_CONTACT, nickname: "Flamme", street: "Bahnhofstrasse 1", zip: "8001", town: "Zürich", country: "CH", phone_mobile: "+41791234567", birthdate: "1990-04-05" };
const mfaError = () => new ApiError("Kontaktdaten nur mit zweitem Faktor", "auth", 403, { code: "contact_details_mfa_required" });

describe("Personenseite › Kontaktdaten (1.17)", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    stepUp.mockReset();
    toast.mockReset();
    confirm.mockReset();
  });

  it("zeigt ohne MFA-Sitzung einen Hinweis mit Step-up statt der Daten und lädt nach der Bestätigung", async () => {
    apiFetch.mockRejectedValueOnce(mfaError()).mockResolvedValueOnce(contact);
    stepUp.mockResolvedValue(true);
    render(<PersonContactSection personId="p-1" displayName="Anna Muster" canEdit={false} />);
    const hint = await screen.findByTestId("person-contact-mfa");
    expect(hint).toHaveTextContent("nur in einer Sitzung mit zweitem Faktor sichtbar");
    expect(screen.queryByText("Bahnhofstrasse 1")).toBeNull();
    expect(within(hint).getByRole("link", { name: "Zweiten Faktor einrichten" })).toHaveAttribute("href", "/profile/security");

    fireEvent.click(within(hint).getByRole("button", { name: "Mit zweitem Faktor bestätigen" }));
    expect(await screen.findByText("Bahnhofstrasse 1")).toBeTruthy();
    expect(stepUp).toHaveBeenCalledTimes(1);
    expect(apiFetch).toHaveBeenLastCalledWith("/api/participants/p-1/contact");
  });

  it("bleibt beim Hinweis, wenn die Bestätigung nur mit Passwort war (Sitzung ohne Faktor)", async () => {
    apiFetch.mockRejectedValueOnce(mfaError()).mockRejectedValueOnce(mfaError());
    stepUp.mockResolvedValue(true);
    render(<PersonContactSection personId="p-1" displayName="Anna Muster" canEdit />);
    fireEvent.click(await screen.findByRole("button", { name: "Mit zweitem Faktor bestätigen" }));
    expect(await screen.findByText(/noch nicht mit dem zweiten Faktor bestätigt/)).toBeTruthy();
  });

  it("zeigt Adresse, gruppierte Nummer und Datum; ohne «Teilnehmende verwalten» nur lesend", async () => {
    apiFetch.mockResolvedValueOnce(contact);
    render(<PersonContactSection personId="p-1" displayName="Anna Muster" canEdit={false} />);
    expect(await screen.findByText("8001 Zürich")).toBeTruthy();
    expect(screen.getByTestId("contact-fact-phone_mobile")).toHaveTextContent("+41 79 123 45 67");
    expect(screen.getByTestId("contact-fact-birthdate")).toHaveTextContent("05.04.1990");
    expect(screen.queryByRole("button", { name: "Bearbeiten" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Verlauf" })).toBeNull();
  });

  it("schickt beim Bearbeiten nur geänderte Felder und zeigt Prüffehler am Feld", async () => {
    apiFetch.mockResolvedValueOnce(contact);
    const onNickname = vi.fn();
    render(<PersonContactSection personId="p-1" displayName="Anna Muster" canEdit onNicknameChange={onNickname} />);
    fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
    const dialog = await screen.findByRole("dialog", { name: "Kontaktdaten von Anna Muster" });
    const mobile = within(dialog).getByRole("textbox", { name: "Mobile" }) as HTMLInputElement;
    expect(mobile.value).toBe("+41 79 123 45 67");

    apiFetch.mockRejectedValueOnce(new ApiError("Ungültiger Wert", "validation", 400, { code: "contact_phone_invalid", params: { field: "phone_mobile" } }));
    fireEvent.change(mobile, { target: { value: "12" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(mobile).toHaveAttribute("aria-invalid", "true"));
    expect(within(dialog).getByText("Mobile: Diese Telefonnummer ist ungültig.")).toBeTruthy();
    expect(apiFetch).toHaveBeenLastCalledWith("/api/participants/p-1/contact", { method: "PATCH", body: JSON.stringify({ phone_mobile: "12" }) });

    apiFetch.mockResolvedValueOnce({ ...contact, nickname: "Funke", phone_mobile: "+41797654321" });
    fireEvent.change(mobile, { target: { value: "079 765 43 21" } });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Übername" }), { target: { value: "Funke" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(JSON.parse(String(apiFetch.mock.calls.at(-1)?.[1]?.body))).toEqual({ nickname: "Funke", phone_mobile: "079 765 43 21" });
    // Die Meldung an die Seite kommt aus einem Effect nach dem Schliessen: abwarten statt sofort prüfen
    await waitFor(() => expect(screen.getByTestId("contact-fact-phone_mobile")).toHaveTextContent("+41 79 765 43 21"));
    await waitFor(() => expect(onNickname).toHaveBeenLastCalledWith("Funke"));
  });

  it("zeigt den Verlauf mit alten Werten und entfernt einen Wert samt Verlauf erst nach der Rückfrage", async () => {
    const history = [
      { field: "phone_mobile", old_value: "+41791111111", new_value: "+41791234567", source: "manual", changed_at: "2026-12-01T10:00:00Z", actor_name: "Bea Admin" },
      { field: "phone_mobile", old_value: null, new_value: "+41791111111", source: "self", changed_at: "2026-11-01T10:00:00Z", actor_name: "Anna Muster" },
    ];
    apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.endsWith("/history")) return history;
      if (path.endsWith("/erase")) return { field: JSON.parse(String(init?.body)).field, history_removed: 2 };
      return contact;
    });
    confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    render(<PersonContactSection personId="p-1" displayName="Anna Muster" canEdit />);
    fireEvent.click(await screen.findByRole("button", { name: "Verlauf" }));
    const dialog = await screen.findByRole("dialog", { name: "Verlauf der Kontaktdaten von Anna Muster" });
    expect(await within(dialog).findByText("+41 79 111 11 11", { selector: ".contact-history-old" })).toBeTruthy();
    expect(within(dialog).getByText("Bea Admin (Verwaltung)")).toBeTruthy();

    fireEvent.click(within(dialog).getByRole("button", { name: "Feld wählen" }));
    fireEvent.click(await screen.findByRole("option", { name: /^Mobile/ }));
    const erase = within(dialog).getByRole("button", { name: "Wert samt Verlauf entfernen" });
    fireEvent.click(erase);
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toMatchObject({ tone: "danger", message: expect.stringContaining("2 frühere Einträge") });
    expect(apiFetch.mock.calls.some(([path]) => String(path).endsWith("/erase"))).toBe(false);

    fireEvent.click(erase);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/participants/p-1/contact/erase", { method: "POST", body: JSON.stringify({ field: "phone_mobile" }) }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("«Mobile» und 2 Verlaufseinträge entfernt.", "success"));
  });
});
