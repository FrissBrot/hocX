import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: apiFetch, browserApiBaseUrl: "" }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
const seen = vi.hoisted(() => vi.fn());
vi.mock("@/lib/inbox/inbox-store", () => ({ markInboxSubjectSeen: seen }));

import { TenantDataExportPanel, type TenantDataExport } from "./tenant-data-export";

const done: TenantDataExport = {
  id: "e1", status: "done", include_files: true, created_at: "2026-11-28T19:14:00Z", finished_at: "2026-11-28T19:20:00Z",
  expires_at: "2026-12-05T19:14:00Z", size_bytes: 2_400_000_000, missing_files: 3,
};

describe("TenantDataExportPanel (Gesamtexport)", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  it("listet bisherige Exporte mit Zustand und Download", () => {
    render(<TenantDataExportPanel initialExports={[done, { ...done, id: "e2", status: "failed", size_bytes: null, missing_files: 0 }]} />);
    const row = screen.getByText("Bereit").closest("tr")!;
    expect(within(row).getByText("3 Dateien fehlten")).toBeInTheDocument();
    const download = within(row).getByRole("link", { name: /Herunterladen/ });
    expect(download).toHaveAttribute("href", "/api/tenant-data-exports/e1/download");
    // Download gestartet: Benachrichtigung dazu per POST gelesen (der GET selbst bleibt ohne Seiteneffekt)
    fireEvent.click(download);
    expect(seen).toHaveBeenCalledWith("export", "e1");
    const failed = screen.getByText("Fehlgeschlagen").closest("tr")!;
    expect(within(failed).getByText("Bitte neu erstellen")).toBeInTheDocument();
    expect(within(failed).queryByRole("link")).toBeNull();
  });

  it("Passwortfelder: Hinweise ausserhalb der Feldspalten, damit beide Felder auf einer Linie liegen", () => {
    render(<TenantDataExportPanel initialExports={[]} />);
    const password = screen.getByLabelText(/Passwort für die ZIP-Datei/);
    const repeat = screen.getByLabelText(/Passwort wiederholen/);
    const pair = password.closest(".password-pair")!;
    expect(pair).not.toBeNull();
    expect(repeat.closest(".password-pair")).toBe(pair);
    // Jede Feldspalte enthält nur Label und Eingabefeld, kein Hilfetext
    for (const input of [password, repeat]) {
      const stack = input.closest(".field-stack")!;
      expect(stack.parentElement).toBe(pair);
      expect(stack.querySelector(".field-help")).toBeNull();
    }
    const help = screen.getByText(/Mindestens 12 Zeichen/);
    expect(help).toHaveClass("password-pair-help");
    expect(help.parentElement).toBe(pair);
    expect(password.getAttribute("aria-describedby")).toBe(help.id);
    expect(repeat.getAttribute("aria-describedby")).toBe(help.id);

    fireEvent.change(password, { target: { value: "ein-langes-passwort" } });
    fireEvent.change(repeat, { target: { value: "anderes-passwort" } });
    const mismatch = screen.getByText("Die Passwörter stimmen nicht überein.");
    expect(mismatch).toHaveClass("password-pair-help");
    expect(mismatch.parentElement).toBe(pair);
    expect(repeat).toHaveAttribute("aria-invalid", "true");
    expect(repeat.getAttribute("aria-describedby")).toBe(`${help.id} ${mismatch.id}`);
  });

  it("bestellt erst nach der Rückfrage und schliesst sie vor dem Senden (Step-up-Dialog kommt aus browserApiFetch)", async () => {
    apiFetch.mockImplementation(async (_path: string, init?: RequestInit) => (init?.method === "POST" ? { ...done, status: "queued" } : []));
    render(<TenantDataExportPanel initialExports={[]} />);
    const start = screen.getByRole("button", { name: "Export erstellen" });
    expect(start).toBeDisabled();

    fireEvent.click(screen.getByRole("switch", { name: "Fotos, Abgaben und Dokumente mitexportieren" }));
    expect(screen.getByText("nicht dabei")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Passwort für die ZIP-Datei/), { target: { value: "ein-langes-passwort" } });
    fireEvent.change(screen.getByLabelText(/Passwort wiederholen/), { target: { value: "ein-langes-passwort" } });
    fireEvent.click(start);

    const dialog = screen.getByRole("dialog", { name: "Export erstellen?" });
    expect(within(dialog).getByText("Tabellen und Protokoll-PDFs")).toBeInTheDocument();
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Weiter" }));

    expect(screen.queryByRole("dialog", { name: "Export erstellen?" })).toBeNull();
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/api/tenant-data-exports", { method: "POST", body: JSON.stringify({ password: "ein-langes-passwort", include_files: false }) })
    );
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.stringContaining("Export wird erstellt"), "success"));
  });

  it("sperrt eine zweite Bestellung, solange ein Export läuft", () => {
    render(<TenantDataExportPanel initialExports={[{ ...done, status: "running" }]} />);
    expect(screen.getByRole("button", { name: "Export läuft …" })).toBeDisabled();
  });
});
