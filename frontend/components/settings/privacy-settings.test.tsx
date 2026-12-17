import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast, confirm } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn(), confirm: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: apiFetch, browserApiBaseUrl: "" }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

import { defaultPrivacyTab, PrivacySettings } from "./privacy-settings";
import type { DpaState } from "./dpa-section";
import type { RetentionProposal } from "./retention-settings";

const initialState = { statistics_per_person_public: false, privacy_notice_url: null };
const policy = { submissions_months: 12, unlinked_gallery_years: null, contact_history_months: null, finance_years: 10, auto_apply: false };
const proposal = (id: string, kind: RetentionProposal["kind"] = "submission_upload"): RetentionProposal => ({
  id, kind, label: `Eintrag ${id}`, reference_date: "2025-08-31", created_at: "2026-11-30T03:00:00Z",
});
const pendingDpa: DpaState = {
  available: true,
  current: { id: "v2", version: "2.1", valid_from: "2026-10-01", title: "AVV", body_markdown: "Text", content_sha256: "a".repeat(64), published_at: null },
  accepted_current: false,
  pending: true,
  history: [],
};

describe("PrivacySettings › Datenschutzhinweise", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
  });

  function typeUrl(value: string) {
    fireEvent.change(screen.getByLabelText(/Link zu euren Datenschutzhinweisen/), { target: { value } });
  }

  it("lässt Links ohne Adresse oder mit Leerzeichen nicht speichern und sagt warum", () => {
    // Das Backend (privacy_settings._https_only) lehnt beides mit einem rohen deutschen
    // 422-Text ab («privacy_notice_url: Value error, …»), auch in en/fr/it.
    render(<PrivacySettings initialState={initialState} />);
    const save = screen.getByRole("button", { name: "Link speichern" });

    typeUrl("https://");
    expect(save).toBeDisabled();
    expect(screen.getByText(/Bitte eine vollständige Adresse/)).toBeInTheDocument();

    typeUrl("https://verein.example.ch/daten schutz");
    expect(save).toBeDisabled();

    typeUrl("https://verein.example.ch/datenschutz");
    expect(save).toBeEnabled();
    expect(screen.queryByText(/Bitte eine vollständige Adresse/)).toBeNull();
  });

  it("erlaubt das Entfernen eines gespeicherten Links (leeres Feld)", () => {
    render(<PrivacySettings initialState={{ ...initialState, privacy_notice_url: "https://verein.example.ch/ds" }} />);
    typeUrl("");
    expect(screen.getByRole("button", { name: "Link speichern" })).toBeEnabled();
  });

  it("zeigt in der Vorschau den Hinweis der Abgabebox mit dem eingegebenen Link", () => {
    render(<PrivacySettings initialState={initialState} tenantName="Pfadi Falkenstein" />);
    typeUrl("https://verein.example.ch/datenschutz");
    fireEvent.click(screen.getByRole("button", { name: "Vorschau" }));

    const dialog = screen.getByRole("dialog", { name: "So sieht es in der Abgabebox aus" });
    expect(within(dialog).getByText(/Verantwortlich für deine Dateien ist Pfadi Falkenstein/)).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Datenschutzhinweise" })).toHaveAttribute("href", "https://verein.example.ch/datenschutz");
  });
});

describe("PrivacySettings › Bereiche", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    apiFetch.mockResolvedValue([]);
    window.history.replaceState(null, "", "/tenant-settings/privacy");
  });

  it("wählt den Startbereich: Wunsch, offener Vertrag, offene Vorschläge, sonst Vertrag", () => {
    expect(defaultPrivacyTab({ requested: "export" })).toBe("export");
    expect(defaultPrivacyTab({ requested: "unbekannt", dpa: pendingDpa, proposals: [proposal("a")] })).toBe("contract");
    expect(defaultPrivacyTab({ proposals: [proposal("a")] })).toBe("retention");
    expect(defaultPrivacyTab({})).toBe("contract");
  });

  it("zeigt den Stand je Bereich in den Übersichtskarten und wechselt per Pfeiltaste (ein Tab-Halt)", () => {
    render(
      <PrivacySettings
        initialState={initialState}
        dpa={pendingDpa}
        retention={policy}
        proposals={[proposal("a"), proposal("b", "gallery_image")]}
        exports={[]}
      />
    );
    const tabs = screen.getAllByRole("tab").filter((tab) => tab.closest(".privacy-overview"));
    expect(tabs).toHaveLength(4);
    const contract = tabs[0];
    expect(contract).toHaveAttribute("aria-selected", "true");
    expect(contract).toHaveTextContent("Noch nicht angenommen");
    expect(tabs[2]).toHaveTextContent("1 von 4 Fristen aktiv");
    expect(tabs[2]).toHaveTextContent("2 Vorschläge offen");
    expect(tabs.filter((tab) => tab.tabIndex === 0)).toHaveLength(1);

    contract.focus();
    fireEvent.keyDown(contract, { key: "ArrowRight" });
    expect(tabs[1]).toHaveAttribute("aria-selected", "true");
    expect(document.activeElement).toBe(tabs[1]);
    expect(screen.getByRole("tabpanel", { name: "Sichtbarkeit" })).toBeVisible();
    expect(window.location.search).toBe("?tab=visibility");

    fireEvent.keyDown(tabs[1], { key: "End" });
    expect(tabs[3]).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("heading", { name: "Gesamtexport", level: 2 })).toBeVisible();
  });

  it("öffnet den gewünschten Bereich und blendet den Export ohne Berechtigung aus", () => {
    render(<PrivacySettings initialState={initialState} retention={policy} proposals={[]} canExport={false} initialTab="retention" />);
    const tabs = screen.getAllByRole("tab").filter((tab) => tab.closest(".privacy-overview"));
    expect(tabs.map((tab) => tab.dataset.tab)).toEqual(["contract", "visibility", "retention"]);
    expect(tabs[2]).toHaveAttribute("aria-selected", "true");
  });

  it("zeigt in der Statistik, wer welche Werte sieht, und speichert den Schalter sofort", async () => {
    apiFetch.mockResolvedValue({ ...initialState, statistics_per_person_public: true });
    render(<PrivacySettings initialState={initialState} exports={[]} initialTab="visibility" />);
    const row = screen.getByRole("cell", { name: "Leser" }).closest("tr")!;
    expect(within(row).getAllByText(/Ja|Nein/).map((cell) => cell.textContent)).toEqual(["Ja", "Nein"]);

    fireEvent.click(screen.getByRole("switch", { name: "Bussen und Anwesenheit je Person für alle sichtbar" }));
    expect(apiFetch).toHaveBeenCalledWith("/api/privacy-settings", { method: "PATCH", body: JSON.stringify({ statistics_per_person_public: true }) });
    await waitFor(() => expect(within(row).getAllByText("Ja")).toHaveLength(2));
  });
});
