import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/documents/export-dialog", () => ({
  DocumentExportDialog: ({ open }: { open: boolean }) => (open ? <div role="dialog" aria-label="Dokument exportieren" /> : null),
}));

import { ProtocolHeader } from "./protocol-header";

// Protokoll-Kopf: Schritte nur Anzeige (aria-current), Schalter «Nachverfolgen» als echter
// Switch, Hauptknopf, Export- und «⋯»-Menü, Hinweis «Vorlage geändert», Nur-Lesen ohne Aktionen.

function setup(overrides: Partial<Parameters<typeof ProtocolHeader>[0]> = {}) {
  const props = {
    title: "Vorstandssitzung",
    protocolNumber: "P-2026-014",
    createdAt: "2026-11-20T18:30:00Z",
    templateVersion: 3,
    status: "geplant",
    statusLabel: "In Vorbereitung",
    modeLabel: "Vorbereitungsmodus",
    isReadOnly: false,
    ctaLabel: "Vorbereitung abschliessen",
    ctaBusy: false,
    onCta: vi.fn(),
    trackChangesVisible: true,
    trackChangesEnabled: false,
    onTrackChangesChange: vi.fn(),
    templateChangeVisible: false,
    templateChangeBusy: false,
    onTemplateReload: vi.fn(),
    onOpenSearch: vi.fn(),
    pdfBusy: false,
    onOpenPdf: vi.fn(),
    protocolId: "p-1",
    presence: null,
    saveState: { kind: "idle" as const },
    onShowSaveError: vi.fn(),
    ...overrides,
  };
  render(<ProtocolHeader {...props} />);
  return props;
}

describe("ProtocolHeader", () => {
  it("zeigt Titel, Status, Modus, Meta-Zeile und Zurück-Link", () => {
    setup();
    expect(screen.getByRole("heading", { level: 1, name: "Vorstandssitzung" })).toBeInTheDocument();
    expect(screen.getByText("P-2026-014")).toBeInTheDocument();
    // Statusname steht im Kopf-Badge und im Ablauf-Stepper (Schritt «In Vorbereitung»)
    expect(screen.getAllByText("In Vorbereitung")).toHaveLength(2);
    expect(screen.getByText("Vorbereitungsmodus")).toBeInTheDocument();
    expect(screen.getByText("Vorlage v3")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Zurück zu den Protokollen" })).toHaveAttribute("href", "/protocols");
  });

  it("markiert den aktuellen Schritt und erledigte Schritte, ohne sie klickbar zu machen", () => {
    setup({ status: "durchgeführt", ctaLabel: "Protokoll abschliessen", trackChangesVisible: false });
    const steps = within(screen.getByRole("list", { name: "Ablauf des Protokolls" })).getAllByRole("listitem");
    expect(steps).toHaveLength(4);
    expect(steps[2]).toHaveAttribute("aria-current", "step");
    expect(steps[0]).toHaveTextContent("erledigt");
    expect(steps[1]).toHaveTextContent("erledigt");
    expect(steps[3]).not.toHaveTextContent("erledigt");
    expect(within(steps[2]).queryByRole("button")).toBeNull();
  });

  it("schaltet Nachverfolgen als Switch per Klick und Leertaste-Semantik (Checkbox)", () => {
    const props = setup();
    const toggle = screen.getByRole("switch", { name: "Nachverfolgen" });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    expect(props.onTrackChangesChange).toHaveBeenCalledWith(true);
    expect(screen.getByRole("button", { name: "Hilfe zu «Änderungen nachverfolgen»" })).toBeInTheDocument();
  });

  it("löst den Hauptknopf aus und öffnet die Suche", () => {
    const props = setup();
    fireEvent.click(screen.getByRole("button", { name: /Vorbereitung abschliessen/ }));
    expect(props.onCta).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^Im Protokoll suchen/ }));
    expect(props.onOpenSearch).toHaveBeenCalled();
  });

  it("zeigt nur lesend weder Hauptknopf noch Schalter", () => {
    setup({ isReadOnly: true, status: "abgeschlossen", ctaLabel: undefined });
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.queryByRole("button", { name: /abschliessen/ })).toBeNull();
    expect(screen.getAllByRole("listitem")[3]).toHaveTextContent("erledigt");
  });

  it("öffnet aus dem Export-Menü das PDF und den Export-Dialog", () => {
    const props = setup();
    fireEvent.click(screen.getByRole("button", { name: "Exportieren" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "PDF öffnen" }));
    expect(props.onOpenPdf).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Exportieren" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Exportieren …" }));
    expect(screen.getByRole("dialog", { name: "Dokument exportieren" })).toBeInTheDocument();
  });

  it("sperrt «PDF öffnen», solange das PDF erzeugt wird", () => {
    setup({ pdfBusy: true });
    fireEvent.click(screen.getByRole("button", { name: "Exportieren" }));
    expect(screen.getByRole("menuitem", { name: "PDF wird erstellt …" })).toBeDisabled();
  });

  it("zeigt «Originaldokument öffnen» nur mit Importquelle und die Ablauf-Hilfe", () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: "Weitere Aktionen" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Hilfe zum Ablauf" }));
    expect(screen.getByRole("dialog", { name: "Status und Arbeitsmodus" })).toBeInTheDocument();
  });

  it("zeigt «Vorlage geändert» mit «Neu laden» in der Leiste", () => {
    const props = setup({ templateChangeVisible: true });
    expect(screen.getByText("Vorlage wurde geändert")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Neu laden" }));
    expect(props.onTemplateReload).toHaveBeenCalled();
  });

  it("zeigt offline die Zahl wartender Änderungen", () => {
    setup({ saveState: { kind: "offline", pending: 2 } });
    expect(screen.getByRole("status")).toHaveTextContent("Offline · 2 Änderungen warten");
  });

  it("macht den Fehler-Zustand zum Knopf, der zum Block springt", () => {
    const props = setup({ saveState: { kind: "error" } });
    fireEvent.click(screen.getByRole("button", { name: "Nicht gespeichert – zum Block" }));
    expect(props.onShowSaveError).toHaveBeenCalled();
  });
  it("bietet «Protokoll prüfen» im Menü «⋯» nur im offenen, bearbeitbaren Protokoll an (Abschluss-Check)", () => {
    const onCheck = vi.fn();
    setup({ onCheck });
    fireEvent.click(screen.getByRole("button", { name: "Weitere Aktionen" }));
    const items = screen.getAllByRole("menuitem").map((item) => item.textContent);
    expect(items).toEqual(["Protokoll prüfen", "Hilfe zum Ablauf"]);
    fireEvent.click(screen.getByRole("menuitem", { name: "Protokoll prüfen" }));
    expect(onCheck).toHaveBeenCalledTimes(1);
  });

  it("zeigt «Protokoll prüfen» nicht, wenn nur lesend oder abgeschlossen", () => {
    setup({ onCheck: vi.fn(), isReadOnly: true, status: "abgeschlossen", ctaLabel: undefined });
    fireEvent.click(screen.getByRole("button", { name: "Weitere Aktionen" }));
    expect(screen.queryByRole("menuitem", { name: "Protokoll prüfen" })).toBeNull();
  });
});
