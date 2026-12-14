import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast, refresh, confirm } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn(), refresh: vi.fn(), confirm: vi.fn() }));
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  }
  return { browserApiFetch: apiFetch, ApiError };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("@/components/settings/tenant-domains-manager", () => ({ useTenantDomains: () => ({ domains: [] }) }));

import { ApiError } from "@/lib/api/client";
import type { TenantSummary } from "@/types/api";

import { TenantGeneralSettings } from "./tenant-general-settings";

// Stammdaten der Organisation (Design «hocX Organisationsprofil», 1.12): Sprache der Organisation
// (der Kanton ist entfernt), verifizierter Name nur lesend, Hinweis auf ungespeicherte Änderungen.

const TENANT: TenantSummary = {
  id: "t1", name: "Pfadi Test", profile_image_path: null, profile_image_url: null, enabled_features: [], default_language: null,
};

function route(url: string, init?: RequestInit) {
  if (url === "/api/tenants/t1" && init?.method === "PATCH") return Promise.resolve({ ...TENANT, default_language: "fr" });
  return Promise.reject(new Error(`unerwartet: ${url}`));
}

function languageSelect(): HTMLSelectElement {
  return screen.getByText("Sprache der Organisation").closest("label")!.querySelector("select")!;
}

function sentForm(): FormData {
  const call = apiFetch.mock.calls.find(([url, init]) => url === "/api/tenants/t1" && init?.method === "PATCH");
  return call![1].body as FormData;
}

describe("TenantGeneralSettings", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
    confirm.mockReset();
    URL.createObjectURL = vi.fn(() => "blob:logo-preview");
    URL.revokeObjectURL = vi.fn();
    apiFetch.mockImplementation(route);
  });

  it("Speicherleiste erscheint nur bei Änderungen, speichert die Sprache ohne Kanton und lässt sich verwerfen", async () => {
    render(<TenantGeneralSettings initialTenant={TENANT} />);
    expect(screen.queryByRole("button", { name: "Speichern" })).not.toBeInTheDocument();
    expect(screen.queryByText("Kanton")).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Ungespeicherte Änderungen" })).not.toBeInTheDocument();

    fireEvent.change(languageSelect(), { target: { value: "fr" } });
    expect(screen.getByRole("region", { name: "Ungespeicherte Änderungen" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Verwerfen" }));
    expect(languageSelect().value).toBe("");
    expect(screen.queryByRole("button", { name: "Speichern" })).not.toBeInTheDocument();

    fireEvent.change(languageSelect(), { target: { value: "fr" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.any(String), "success"));
    const form = sentForm();
    expect(form.get("default_language")).toBe("fr");
    expect(form.get("name")).toBe("Pfadi Test");
    expect(form.has("region_code")).toBe(false);
  });

  it("zeigt eine ältere abweichende Dokumentsprache als Ausnahme und setzt sie zurück (1.16)", async () => {
    apiFetch.mockImplementation((url: string, init?: RequestInit) =>
      url === "/api/document-settings" && init?.method === "PATCH" ? Promise.resolve({ language: "de" }) : route(url, init)
    );
    render(<TenantGeneralSettings initialTenant={{ ...TENANT, document_language: "fr" }} />);
    expect(screen.getByText("Ausnahme: Dokumente in Français.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Zurücksetzen" }));
    await waitFor(() => expect(screen.queryByText("Ausnahme: Dokumente in Français.")).not.toBeInTheDocument());
    const call = apiFetch.mock.calls.find(([url]) => url === "/api/document-settings");
    expect(JSON.parse(call![1].body as string)).toEqual({ language: null });
    expect(toast).toHaveBeenCalledWith("Dokumente folgen wieder der Sprache der Organisation.", "success");
  });

  it("zeigt ohne Ausnahme keinen Hinweis zur Dokumentsprache", () => {
    render(<TenantGeneralSettings initialTenant={TENANT} />);
    expect(screen.queryByText(/^Ausnahme: Dokumente in/)).not.toBeInTheDocument();
  });

  it("zeigt Logo, Angaben, Vorschau und Kennung als eigene Blöcke", () => {
    render(<TenantGeneralSettings initialTenant={TENANT} />);
    expect(screen.getByRole("heading", { name: "Kennung & Echtheit" })).toBeInTheDocument();
    expect(screen.getByRole("complementary")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Profilbild ändern" })).toHaveLength(2);
  });

  it("gewähltes Logo (Klick oder Ziehen) erscheint sofort in der Vorschau, ungültige Dateien werden abgelehnt", () => {
    render(<TenantGeneralSettings initialTenant={TENANT} />);
    const drop = screen.getAllByRole("button", { name: "Profilbild ändern" })[0];
    const file = new File(["x"], "logo.png", { type: "image/png" });
    fireEvent.drop(drop, { dataTransfer: { files: [file] } });
    expect(document.querySelector('.setup-pv-logo[src="blob:logo-preview"]')).not.toBeNull();
    expect(screen.getByRole("region", { name: "Ungespeicherte Änderungen" })).toBeInTheDocument();
    fireEvent.drop(drop, { dataTransfer: { files: [new File(["x"], "doc.txt", { type: "text/plain" })] } });
    expect(toast).toHaveBeenCalledWith(expect.any(String), "error");
  });

  it("Logo entfernen fragt zuerst nach", async () => {
    const withLogo = { ...TENANT, profile_image_url: "https://example.org/logo.png" };
    apiFetch.mockImplementation((url: string, init?: RequestInit) =>
      init?.method === "DELETE" ? Promise.resolve({ ...withLogo, profile_image_url: null }) : route(url, init));
    confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    render(<TenantGeneralSettings initialTenant={withLogo} />);
    fireEvent.click(screen.getByRole("button", { name: "Logo entfernen" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    // Nur das Laden der Kontakt- und Rechnungsangaben (eigener Abschnitt, 1.15), kein Entfernen
    expect(apiFetch.mock.calls.filter(([url]) => url !== "/api/organization-details")).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Logo entfernen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/tenants/t1/profile-image", { method: "DELETE" }));
  });

  it("übersetzt den Fehlercode einer unbekannten Sprache", async () => {
    apiFetch.mockImplementation((url: string, init?: RequestInit) =>
      init?.method === "PATCH"
        ? Promise.reject(new ApiError("unsupported_language", "validation", 422, { code: "unsupported_language" }))
        : route(url, init));
    render(<TenantGeneralSettings initialTenant={TENANT} />);
    fireEvent.change(languageSelect(), { target: { value: "fr" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Diese Sprache wird nicht unterstützt.", "error"));
  });

  it("verifizierter Name: nur lesend, mit Hinweis und Support-Link, Name wird nicht mitgeschickt", async () => {
    render(<TenantGeneralSettings initialTenant={{ ...TENANT, identity_verified: true }} supportEmail="support@example.org" />);
    // 1.14: Name als Text mit Abzeichen und Support-Link, kein Eingabefeld, nicht fokussierbar
    const name = screen.getByRole("group", { name: "Name der Organisation" });
    expect(name).toHaveTextContent(TENANT.name);
    expect(name).toHaveAccessibleDescription(/Verifizierter Name – Änderung nur über den Support/);
    expect(screen.queryByRole("textbox", { name: "Name der Organisation" })).toBeNull();
    expect(screen.getByText("Von hocX verifiziert")).toBeInTheDocument();
    const support = screen.getByRole("link", { name: "Support kontaktieren" });
    expect(support.getAttribute("href")).toMatch(/^mailto:support@example\.org\?subject=/);
    // Tastatur: das gesperrte Feld ist kein Tab-Halt, der Support-Link schon
    name.focus();
    expect(name).not.toHaveFocus();
    expect(name.querySelector("input, textarea, [tabindex]")).toBeNull();
    fireEvent.change(languageSelect(), { target: { value: "fr" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.any(String), "success"));
    expect(sentForm().has("name")).toBe(false);
  });

  it("zeigt die Meldung des Backends, wenn der Name inzwischen verifiziert ist (409)", async () => {
    apiFetch.mockImplementation((url: string, init?: RequestInit) =>
      init?.method === "PATCH"
        ? Promise.reject(new ApiError("locked", "conflict", 409, { code: "tenant_name_verified" }))
        : route(url, init));
    render(<TenantGeneralSettings initialTenant={TENANT} />);
    fireEvent.change(screen.getByLabelText("Name der Organisation"), { target: { value: "Pfadi Neu" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Der Name ist von hocX verifiziert und kann nur über den Support geändert werden.", "error"));
  });
});
