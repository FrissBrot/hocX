import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  }
  return { browserApiFetch: apiFetch, ApiError };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { ApiError } from "@/lib/api/client";
import { addressLines, bankLine } from "@/lib/organization-details";

import { OrganizationDetailsSection } from "./organization-details-section";

// Stammdaten der Organisation (1.15): nur Daten erfassen (keine Anzeige-Schalter), Adresse in Teilen,
// Fehler des Backends am Feld.

const STORED = {
  street: "Sagengässli", house_number: "4A", address_extra: "", postal_code: "6072", city: "Sachseln", country: "CH",
  phone: "", email: "", website: "", bank_name: "", iban: "", uid: "", footer_note: "",
};

describe("OrganizationDetailsSection", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  it("zeigt die Adresse in Teilen ohne Checkboxen und speichert nur Änderungen", async () => {
    apiFetch.mockImplementation((url: string, init?: { method?: string; body?: string }) =>
      init?.method === "PUT" ? Promise.resolve(JSON.parse(init.body!)) : Promise.resolve(STORED));
    render(<OrganizationDetailsSection />);
    const street = await screen.findByRole("textbox", { name: "Strasse" });
    await waitFor(() => expect((street as HTMLInputElement).value).toBe("Sagengässli"));
    expect((screen.getByRole("textbox", { name: "Nr." }) as HTMLInputElement).value).toBe("4A");
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(screen.queryAllByRole("switch")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Speichern" })).toBeNull();

    fireEvent.change(screen.getByRole("textbox", { name: "IBAN" }), { target: { value: "CH93 0076 2011 6238 5295 7" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/organization-details", expect.objectContaining({ method: "PUT" })));
    const body = JSON.parse(apiFetch.mock.calls.find(([, init]) => init?.method === "PUT")![1].body);
    expect(body).toMatchObject({ street: "Sagengässli", postal_code: "6072", iban: "CH93 0076 2011 6238 5295 7" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Speichern" })).toBeNull());
  });

  it("markiert das Feld mit dem Fehler des Backends", async () => {
    apiFetch.mockImplementation((_url: string, init?: { method?: string }) =>
      init?.method === "PUT" ? Promise.reject(new ApiError("ungültig", "validation", 422, { field: "iban", code: "iban_invalid" })) : Promise.resolve(STORED));
    render(<OrganizationDetailsSection />);
    const iban = await screen.findByRole("textbox", { name: "IBAN" });
    await waitFor(() => expect(iban).not.toBeDisabled());
    fireEvent.change(iban, { target: { value: "CH00" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(iban.getAttribute("aria-invalid")).toBe("true"));
    expect(screen.getAllByText("Die IBAN ist ungültig. Bitte Länge und Prüfziffer kontrollieren.").length).toBeGreaterThan(0);
  });

  it("setzt Adresse und Bank wie die Fusszeile zusammen", () => {
    expect(addressLines(STORED)).toEqual(["Sagengässli 4A", "6072 Sachseln"]);
    expect(addressLines({ ...STORED, country: "LI", postal_code: "9490", city: "Vaduz", address_extra: "c/o Muster" })).toEqual(["c/o Muster", "Sagengässli 4A", "LI-9490 Vaduz"]);
    expect(bankLine({ bank_name: "Musterbank", iban: "CH9300762011623852957" })).toBe("Musterbank · IBAN CH93 0076 2011 6238 5295 7");
  });
});
