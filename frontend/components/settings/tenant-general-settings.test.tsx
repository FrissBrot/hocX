import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast, refresh } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn(), refresh: vi.fn() }));
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  }
  return { browserApiFetch: apiFetch, ApiError };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(async () => true) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("@/components/settings/tenant-domains-manager", () => ({ useTenantDomains: () => ({ domains: [] }) }));

import { ApiError } from "@/lib/api/client";
import type { TenantSummary } from "@/types/api";

import { TenantGeneralSettings } from "./tenant-general-settings";

// Einrichtung 1.11 (E1): Sprache der Organisation und Kanton in den Stammdaten der Organisation.

const TENANT: TenantSummary = {
  id: "t1", name: "Pfadi Test", profile_image_path: null, profile_image_url: null, enabled_features: [], default_language: null, region_code: null,
};
const OPTIONS = {
  country: "CH",
  subdivisions: [
    { code: "CH-BE", short: "BE", name: "Bern", level: 1 },
    { code: "CH-ZH", short: "ZH", name: "Zürich", level: 1 },
    { code: "CH-ZH-ZH", short: "ZH-ZH", name: "Bezirk Zürich", level: 2 },
  ],
};

function route(url: string, init?: RequestInit) {
  if (url.startsWith("/api/integrations/openholidays/options")) return Promise.resolve(OPTIONS);
  if (url === "/api/tenants/t1" && init?.method === "PATCH") return Promise.resolve({ ...TENANT, default_language: "fr", region_code: "CH-BE" });
  return Promise.reject(new Error(`unerwartet: ${url}`));
}

function languageSelect(): HTMLSelectElement {
  return screen.getByText("Sprache der Organisation").closest("label")!.querySelector("select")!;
}

function sentForm(): FormData {
  const call = apiFetch.mock.calls.find(([url, init]) => url === "/api/tenants/t1" && init?.method === "PATCH");
  return call![1].body as FormData;
}

describe("TenantGeneralSettings – Sprache und Kanton", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
    apiFetch.mockImplementation(route);
  });

  it("speichert Sprache der Organisation und Kanton mit dem Formular (per Tastatur)", async () => {
    render(<TenantGeneralSettings initialTenant={TENANT} />);
    const save = screen.getByRole("button", { name: "Speichern" });
    expect(save).toBeDisabled();

    fireEvent.change(languageSelect(), { target: { value: "fr" } });
    expect(save).toBeEnabled();

    // Kantonsliste: nur Kantone (Ebene 1), Auswahl per Tastatur
    const trigger = await screen.findByRole("button", { name: /Kanton/ });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    expect(await screen.findByRole("option", { name: "Bern" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Bezirk Zürich" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("option", { name: "Bern" }));

    fireEvent.submit(save.closest("form")!);
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.any(String), "success"));
    const form = sentForm();
    expect(form.get("default_language")).toBe("fr");
    expect(form.get("region_code")).toBe("CH-BE");
  });

  it("übersetzt den Fehlercode eines unbekannten Kantons", async () => {
    apiFetch.mockImplementation((url: string, init?: RequestInit) =>
      init?.method === "PATCH"
        ? Promise.reject(new ApiError("invalid_region", "validation", 422, { code: "invalid_region" }))
        : route(url, init));
    render(<TenantGeneralSettings initialTenant={{ ...TENANT, region_code: "CH-ZH" }} />);
    fireEvent.change(languageSelect(), { target: { value: "fr" } });
    fireEvent.submit(screen.getByRole("button", { name: "Speichern" }).closest("form")!);
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Diesen Kanton kennen wir nicht. Bitte aus der Liste wählen.", "error"));
  });

  it("zeigt den gespeicherten Kanton, wenn die Liste nicht verfügbar ist", async () => {
    apiFetch.mockImplementation((url: string) => (url.startsWith("/api/integrations/openholidays/options") ? Promise.reject(new Error("aus")) : Promise.reject(new Error(url))));
    render(<TenantGeneralSettings initialTenant={{ ...TENANT, region_code: "CH-ZH" }} />);
    expect(await screen.findByText("Die Kantonsliste ist gerade nicht verfügbar. Der gespeicherte Kanton bleibt erhalten.")).toBeInTheDocument();
    expect(screen.getByText("CH-ZH")).toBeInTheDocument();
  });
});
