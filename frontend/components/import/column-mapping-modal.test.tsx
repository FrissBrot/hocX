import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ColumnMappingModal, MappingPreview } from "./column-mapping-modal";

type Field = "first_name" | "email";
type Preview = MappingPreview & { rows: { n: number; name: string }[]; ok: number };

const targets = [
  { field: "first_name" as const, label: "Vorname", required: true },
  { field: "email" as const, label: "E-Mail" },
];

function renderModal(overrides: Partial<Parameters<typeof ColumnMappingModal<Field, Preview>>[0]> = {}) {
  const loadPreview = vi.fn(
    async (_file: File, map: Partial<Record<Field, string>> | null): Promise<Preview> => ({
      detected_columns: ["Prénom", "Courriel", "Notiz"],
      resolved_map: map === null ? { first_name: "Prénom", email: "Courriel" } : (Object.fromEntries(Object.entries(map).filter(([, v]) => v)) as Record<string, string>),
      rows: [{ n: 2, name: "Anna" }],
      ok: 1,
    })
  );
  const onImport = vi.fn(async () => {});
  const onClose = vi.fn();
  const utils = render(
    <ColumnMappingModal<Field, Preview>
      open
      onClose={onClose}
      title="Mitglieder importieren"
      targets={targets}
      loadPreview={loadPreview}
      onImport={onImport}
      errorMessage={() => "Fehler beim Lesen"}
      previewColumns={["Zeile", "Name"]}
      renderRows={(preview) =>
        preview.rows.map((row) => (
          <tr key={row.n}>
            <td>{row.n}</td>
            <td>{row.name}</td>
          </tr>
        ))
      }
      renderSummary={(preview) => <span>{`${preview.ok} neu`}</span>}
      canImport={(preview) => preview.ok > 0}
      importLabel={(preview) => `${preview.ok} importieren`}
      {...overrides}
    />
  );
  return { ...utils, loadPreview, onImport, onClose };
}

async function chooseFile(name = "liste.xlsx") {
  const input = document.querySelector<HTMLInputElement>('[data-testid="tabular-import-file"]')!;
  const file = new File(["x"], name, { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
  await act(async () => {
    fireEvent.change(input, { target: { files: [file] } });
  });
  return file;
}

describe("ColumnMappingModal", () => {
  it("Dateiauswahl ist ein Button, das Datei-Feld ist nie im Tab-Fluss", () => {
    renderModal();
    const input = document.querySelector<HTMLInputElement>('[data-testid="tabular-import-file"]')!;
    expect(input).toHaveAttribute("tabindex", "-1");
    expect(input.accept).toContain(".xlsx");
    const button = screen.getByRole("button", { name: "Datei wählen" });
    const click = vi.spyOn(input, "click");
    button.focus();
    fireEvent.click(button);
    expect(click).toHaveBeenCalled();
  });

  it("übernimmt den Zuordnungsvorschlag und importiert mit vollständiger Zuordnung", async () => {
    const { loadPreview, onImport } = renderModal();
    const file = await chooseFile();
    expect(loadPreview).toHaveBeenCalledWith(file, null);
    expect(await screen.findByText("1 neu")).toBeInTheDocument();
    expect(screen.getByText("Anna")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Vorname/ })).toHaveTextContent("Prénom");

    fireEvent.click(screen.getByRole("button", { name: "1 importieren" }));
    await waitFor(() => expect(onImport).toHaveBeenCalledWith(file, { first_name: "Prénom", email: "Courriel" }));
  });

  it("Zuordnung per Tastatur ändern: «nicht zuordnen» sendet ein leeres Feld und sperrt den Import bei Pflichtfeld", async () => {
    const { loadPreview } = renderModal();
    const file = await chooseFile();
    await screen.findByText("1 neu");

    const trigger = screen.getByRole("button", { name: /Vorname/ });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    const combo = screen.getByRole("combobox");
    // Erste Option ist «– nicht zuordnen –»
    fireEvent.keyDown(combo, { key: "Home" });
    await act(async () => {
      fireEvent.keyDown(combo, { key: "Enter" });
    });

    expect(loadPreview).toHaveBeenLastCalledWith(file, { first_name: "", email: "Courriel" });
    expect(await screen.findByText("Ordne zuerst alle Pflichtfelder (*) einer Spalte zu.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1 importieren" })).toBeDisabled();
  });

  it("zeigt Backend-Fehler als Hinweis und behält den Dialog offen", async () => {
    renderModal({ loadPreview: vi.fn(async () => Promise.reject(new Error("kaputt"))) });
    await chooseFile();
    const dialog = screen.getByRole("dialog");
    expect(await within(dialog).findByText("Fehler beim Lesen")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Andere Datei" })).toBeInTheDocument();
  });

  it("schlägt die Vorschau nach einer Zuordnungsänderung fehl, bleibt die Zuordnung bedienbar", async () => {
    let calls = 0;
    const loadPreview = vi.fn(async (_file: File, map: Partial<Record<Field, string>> | null): Promise<Preview> => {
      calls += 1;
      if (calls === 2) throw new Error("kurz nicht erreichbar");
      return {
        detected_columns: ["Prénom", "Courriel", "Notiz"],
        resolved_map: map === null ? { first_name: "Prénom", email: "Courriel" } : (map as Record<string, string>),
        rows: [{ n: 2, name: "Anna" }],
        ok: 1,
      };
    });
    renderModal({ loadPreview });
    await chooseFile();
    await screen.findByText("1 neu");
    const trigger = screen.getByRole("button", { name: /E-Mail/ });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    const combo = screen.getByRole("combobox");
    fireEvent.keyDown(combo, { key: "Home" });
    await act(async () => {
      fireEvent.keyDown(combo, { key: "Enter" });
    });
    expect(await screen.findByText("Fehler beim Lesen")).toBeInTheDocument();
    // Die Zuordnung darf nicht verschwinden: sonst bleibt nur «Andere Datei» (und «wird gelesen»).
    expect(screen.getByRole("button", { name: /Vorname/ })).toBeInTheDocument();
    expect(screen.queryByText(/wird gelesen|Wird gelesen/i)).toBeNull();
  });

  it("ein fehlgeschlagener Import lässt Datei und Zuordnung stehen", async () => {
    const onImport = vi.fn(async () => Promise.reject(new Error("weg")));
    renderModal({ onImport });
    await chooseFile();
    await screen.findByText("1 neu");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "1 importieren" }));
    });
    expect(onImport).toHaveBeenCalledTimes(1);
    expect(screen.getByText("liste.xlsx")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1 importieren" })).toBeEnabled();
  });

  it("lädt die Vorschau neu, wenn sich eine Option des Aufrufers ändert (refreshKey)", async () => {
    const { loadPreview, rerender } = renderModal({ refreshKey: "", options: <p>Optionen</p> });
    const file = await chooseFile();
    await screen.findByText("1 neu");
    expect(screen.getByText("Optionen")).toBeInTheDocument();
    expect(loadPreview).toHaveBeenCalledTimes(1);
    rerender(
      <ColumnMappingModal<Field, Preview>
        open
        onClose={() => undefined}
        title="Mitglieder importieren"
        targets={targets}
        loadPreview={loadPreview}
        onImport={async () => undefined}
        errorMessage={() => "Fehler beim Lesen"}
        previewColumns={["Zeile", "Name"]}
        renderRows={() => null}
        renderSummary={(preview) => <span>{`${preview.ok} neu`}</span>}
        canImport={() => true}
        importLabel={() => "importieren"}
        refreshKey="k1"
      />
    );
    await waitFor(() => expect(loadPreview).toHaveBeenCalledTimes(2));
    expect(loadPreview).toHaveBeenLastCalledWith(file, { first_name: "Prénom", email: "Courriel" });
  });
});
