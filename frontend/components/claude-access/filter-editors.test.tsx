import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const searchMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/claude-access/api", () => ({
  searchClaudePhotos: (query: string) => searchMock(query),
  searchClaudeDocuments: (query: string) => searchMock(query),
}));

import {
  EventFilterEditor,
  FileFilterEditor,
  PhotoFilterEditor,
  ProtocolFilterEditor,
  SubmissionFilterEditor,
  TodoFilterEditor,
} from "@/components/claude-access/filter-editors";
import {
  defaultEventFilter,
  defaultFileFilter,
  defaultPhotoFilter,
  defaultProtocolFilter,
  defaultSubmissionFilter,
  defaultTodoFilter,
} from "@/lib/claude-access/config";
import type { PhotoFilter, ProtocolFilter } from "@/lib/claude-access/types";

function dateField(label: string): HTMLInputElement {
  const span = screen.getByText(label, { selector: ".field-label" });
  return span.closest("label")!.querySelector("input")!;
}

const OPTIONS = {
  albums: [{ id: "a1", name: "Sommerlager", photo_count: 12 }],
  photo_sources: ["gallery_upload", "submission_upload"],
  photo_tags: ["Lager"],
};

describe("ProtocolFilterEditor", () => {
  it("says that only finalised minutes are shared and masks names by default", () => {
    const onChange = vi.fn();
    render(<ProtocolFilterEditor value={defaultProtocolFilter()} onChange={onChange} templates={[]} forceMask={false} />);
    expect(screen.getByText(/nur abgeschlossene Protokolle/)).toBeInTheDocument();
    const mask = screen.getByRole("switch", { name: /Personennamen ausblenden/ });
    expect(mask).toBeChecked();
    // Tastatur: Leertaste auf dem fokussierten Schalter löst click aus
    mask.focus();
    fireEvent.click(mask);
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ mask_names: false }));
  });

  it("shows enforced masking as locked («Immer») instead of a switch", () => {
    const value: ProtocolFilter = { ...defaultProtocolFilter(), mask_names: false };
    const onChange = vi.fn();
    render(<ProtocolFilterEditor value={value} onChange={onChange} templates={[]} forceMask count="41 Protokolle" />);
    expect(screen.queryByRole("switch", { name: /Personennamen ausblenden/ })).not.toBeInTheDocument();
    expect(screen.getByText("Personennamen ausblenden")).toBeInTheDocument();
    expect(screen.getByText("Immer")).toBeInTheDocument();
    expect(screen.getByText(/verlangt, dass Namen immer ausgeblendet/)).toBeInTheDocument();
    expect(screen.getByText(/Maskiert werden nur bekannte Namen/)).toBeInTheDocument();
    // Kein Bedienelement, mit dem sich die Maskierung abschalten liesse
    const region = screen.getByRole("region", { name: "Protokolle" });
    expect(within(region).queryByRole("checkbox", { name: /Personennamen/ })).not.toBeInTheDocument();
    expect(within(region).queryByRole("button", { name: /Personennamen|Immer/ })).not.toBeInTheDocument();
    // Kopf des Abschnitts: Bereich und Zahl aus der Vorschau
    expect(screen.getByRole("region", { name: "Protokolle" })).toHaveTextContent("41 Protokolle");
    expect(onChange).not.toHaveBeenCalled();
  });

  it("explains the limits of name masking next to the switch", () => {
    render(<ProtocolFilterEditor value={defaultProtocolFilter()} onChange={vi.fn()} templates={[]} forceMask={false} />);
    const mask = screen.getByRole("switch", { name: /Personennamen ausblenden/ });
    expect(mask).toHaveAccessibleDescription(/Maskiert werden nur bekannte Namen und erfasste Übernamen der Personen in der Organisation\. Kontaktangaben \(E-Mail, Telefon, IBAN, AHV-Nummer\) werden ebenfalls ausgeblendet\./);
  });

  it("takes typed dates as ISO values and warns about an inverted range", () => {
    const onChange = vi.fn();
    const { rerender } = render(<ProtocolFilterEditor value={defaultProtocolFilter()} onChange={onChange} templates={[]} forceMask={false} />);
    fireEvent.change(dateField("Von"), { target: { value: "01.03.2026" } });
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ date_from: "2026-03-01" }));
    rerender(
      <ProtocolFilterEditor value={{ ...defaultProtocolFilter(), date_from: "2026-03-01", date_to: "2026-01-01" }} onChange={onChange} templates={[]} forceMask={false} />,
    );
    expect(screen.getByText(/Enddatum liegt vor dem Anfangsdatum/)).toBeInTheDocument();
  });

  it("offers few templates as toggle chips (aria-pressed)", () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <ProtocolFilterEditor value={defaultProtocolFilter()} onChange={onChange} templates={[{ id: "t1", name: "Vorstandssitzung" }, { id: "t2", name: "Lager" }]} forceMask={false} />,
    );
    const group = screen.getByRole("group", { name: "Vorlagen" });
    const chip = within(group).getByRole("button", { name: "Vorstandssitzung" });
    expect(chip).toHaveAttribute("aria-pressed", "false");
    chip.focus();
    fireEvent.click(chip);
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ template_ids: ["t1"] }));
    rerender(
      <ProtocolFilterEditor value={{ ...defaultProtocolFilter(), template_ids: ["t1"] }} onChange={onChange}
        templates={[{ id: "t1", name: "Vorstandssitzung" }, { id: "t2", name: "Lager" }]} forceMask={false} />,
    );
    fireEvent.click(within(screen.getByRole("group", { name: "Vorlagen" })).getByRole("button", { name: "Vorstandssitzung" }));
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ template_ids: [] }));
  });

  it("opens a searchable list from the keyboard when there are many templates", () => {
    const templates = Array.from({ length: 15 }, (_, index) => ({ id: `t${index}`, name: `Vorlage ${index}` }));
    render(<ProtocolFilterEditor value={defaultProtocolFilter()} onChange={vi.fn()} templates={templates} forceMask={false} />);
    expect(screen.queryByRole("group", { name: "Vorlagen" })).not.toBeInTheDocument();
    const trigger = screen.getByRole("button", { name: /Vorlagen/ });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    expect(screen.getByRole("option", { name: "Vorlage 3" })).toBeInTheDocument();
  });
});

describe("PhotoFilterEditor", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    searchMock.mockReset();
  });
  afterEach(() => vi.useRealTimers());

  function renderEditor(value: PhotoFilter = defaultPhotoFilter(), originalsAllowed = false) {
    const onChange = vi.fn();
    const view = render(<PhotoFilterEditor value={value} onChange={onChange} options={OPTIONS} originalsAllowed={originalsAllowed} />);
    return { onChange, ...view };
  }

  it("warns about minors; shares nothing until albums, photos or «all» are chosen, and warns about «all»", () => {
    const { onChange, rerender } = renderEditor();
    expect(screen.getByText(/Kinder und Jugendliche/)).toBeInTheDocument();
    expect(screen.getByText(/Noch nichts freigegeben/)).toBeInTheDocument();
    expect(screen.queryByText(/sieht Claude alle eigenen Fotos/)).not.toBeInTheDocument();
    const all = screen.getByRole("switch", { name: /^Alle eigenen Fotos freigeben/ });
    expect(all).not.toBeChecked();
    fireEvent.click(all);
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ all_photos: true, album_ids: [], file_ids: [] }));
    rerender(<PhotoFilterEditor value={{ ...defaultPhotoFilter(), all_photos: true }} onChange={onChange} options={OPTIONS} originalsAllowed={false} />);
    expect(screen.getByText(/sieht Claude alle eigenen Fotos/)).toBeInTheDocument();
    expect(screen.queryByText(/Noch nichts freigegeben/)).not.toBeInTheDocument();
    // Alben/Einzelauswahl sind bei «alle» nicht nötig
    expect(screen.queryByRole("group", { name: "Alben" })).not.toBeInTheDocument();
  });

  it("names the default sources when none is chosen - submission photos are not included (1.10.2)", () => {
    renderEditor();
    // 1.11: Quellen als Chips; die geltenden Standardquellen nennt der Hilfetext
    expect(screen.getByText("Ohne Auswahl: Galerie-Uploads und Bilder in Protokollen, keine Fotos aus der Abgabebox.")).toBeInTheDocument();
    expect(screen.queryByText("Alle Quellen")).not.toBeInTheDocument();
  });

  it("explains that the submission-box source only covers the chosen submissions (1.10.2)", () => {
    const value = { ...defaultPhotoFilter(), sources: ["submission_upload"] };
    const { unmount } = render(<PhotoFilterEditor value={value} onChange={vi.fn()} options={OPTIONS} originalsAllowed={false} />);
    expect(screen.getByText(/keine Abgabe gewählt – die Quelle liefert nichts/)).toBeInTheDocument();
    unmount();
    render(<PhotoFilterEditor value={value} onChange={vi.fn()} options={OPTIONS} originalsAllowed={false} submissionNames={["Lagerfotos", "Elternbriefe"]} />);
    expect(screen.getByText("Abgabebox: nur aus den unter Abgaben gewählten Abgaben: Lagerfotos, Elternbriefe")).toBeInTheDocument();
  });

  it("cloud imports are blocked by default, visibly, and released only explicitly with warnings (1.10.2)", () => {
    const { onChange, unmount } = renderEditor();
    expect(screen.getByText(/^Cloud-Importe: blockiert\./)).toBeInTheDocument();
    const toggle = screen.getByRole("switch", { name: /Cloud-Importe \(Microsoft, Dropbox, WebDAV\) freigeben – Google-Importe sind nie dabei/ });
    expect(toggle).not.toBeChecked();
    expect(screen.getByText(/Google Drive und Google Fotos gehen nie an Claude/)).toBeInTheDocument();
    expect(screen.queryByText(/Personendaten Dritter/)).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ exclude_cloud_imports: false }));
    unmount();
    renderEditor({ ...defaultPhotoFilter(), exclude_cloud_imports: false });
    expect(screen.getByText("Cloud-Importe: Microsoft, Dropbox und WebDAV freigegeben. Google-Importe sind nie dabei.")).toBeInTheDocument();
    expect(screen.getByText(/Limited Use/)).toBeInTheDocument();
    expect(screen.getByText(/Personendaten Dritter/)).toBeInTheDocument();
  });

  it("shows no submission hint without the submission-box source", () => {
    renderEditor();
    expect(screen.queryByText(/Abgabebox: /)).not.toBeInTheDocument();
  });

  it("allows originals only when the organisation does", () => {
    const { onChange, unmount } = renderEditor();
    expect(screen.queryByRole("switch", { name: /Originale in voller Auflösung/ })).not.toBeInTheDocument();
    expect(screen.getByText("Aus")).toBeInTheDocument();
    expect(screen.getByText(/erlaubt keine Originale/)).toBeInTheDocument();
    unmount();
    // Auch eine gespeicherte Freigabe wirkt nicht, solange der Verein Originale sperrt
    const stored = renderEditor({ ...defaultPhotoFilter(), allow_originals: true }, false);
    expect(screen.queryByRole("switch", { name: /Originale in voller Auflösung/ })).not.toBeInTheDocument();
    expect(screen.getByText("Aus")).toBeInTheDocument();
    expect(stored.onChange).not.toHaveBeenCalled();
    stored.unmount();
    const allowed = renderEditor(defaultPhotoFilter(), true);
    fireEvent.click(screen.getByRole("switch", { name: /Originale in voller Auflösung/ }));
    expect(allowed.onChange).toHaveBeenCalledWith(expect.objectContaining({ allow_originals: true }));
    expect(onChange).not.toHaveBeenCalled();
  });

  it("searches photos after a pause and adds a hit to the single selection", async () => {
    searchMock.mockResolvedValue([{ id: "f1", name: "IMG_0001.jpg", taken_at: "2026-07-12" }]);
    const { onChange } = renderEditor();
    fireEvent.change(screen.getByRole("textbox", { name: "Einzelne Fotos" }), { target: { value: "IMG" } });
    expect(searchMock).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(350);
    });
    expect(searchMock).toHaveBeenCalledWith("IMG");
    const results = screen.getByRole("list", { name: "Suchtreffer" });
    fireEvent.click(within(results).getByRole("checkbox", { name: "IMG_0001.jpg (12.07.2026)" }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ file_ids: ["f1"] }));
  });

  it("removes a selected photo with its own button", () => {
    const { onChange } = renderEditor({ ...defaultPhotoFilter(), file_ids: ["f9"] });
    expect(screen.getByText("1 Foto einzeln gewählt")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Gewähltes Foto entfernen" }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ file_ids: [] }));
  });
});

describe("Filter der Bereiche von 1.10", () => {
  it("Pendenzen: nur offene ist Standard, Schalter per Tastatur, Bussen nie", () => {
    const onChange = vi.fn();
    render(<TodoFilterEditor value={defaultTodoFilter()} onChange={onChange} tags={["Lager"]} forceMask={false} />);
    expect(screen.getByText(/Bussen und Pendenzen aus Protokoll-Entwürfen sind nie dabei/)).toBeInTheDocument();
    const open = screen.getByRole("switch", { name: /Nur offene Pendenzen/ });
    expect(open).toBeChecked();
    const mine = screen.getByRole("switch", { name: /Nur meine Pendenzen/ });
    mine.focus();
    expect(mine).toHaveFocus();
    fireEvent.click(mine);
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ only_mine: true }));
  });

  it("Termine: Personenlisten nie, Maskierung vom Verein erzwungen", () => {
    render(<EventFilterEditor value={{ ...defaultEventFilter(), mask_names: false }} onChange={vi.fn()} tags={[]} forceMask />);
    expect(screen.getByText(/Personenlisten .* sind nie dabei/)).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: /Personennamen ausblenden/ })).not.toBeInTheDocument();
    expect(screen.getByText("Immer")).toBeInTheDocument();
  });

  it("Dateien: nur Text, Einzelauswahl über die Dokumentsuche", async () => {
    vi.useFakeTimers();
    searchMock.mockResolvedValue([{ id: "d1", name: "bericht.pdf", taken_at: null }]);
    const onChange = vi.fn();
    render(<FileFilterEditor value={defaultFileFilter()} onChange={onChange} options={{ file_sources: ["gallery_upload"], file_tags: [] }} forceMask={false} />);
    expect(screen.getByText(/nur den Text von Dokumenten/)).toBeInTheDocument();
    expect(screen.getByText(/^Cloud-Importe: blockiert\./)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: /Cloud-Importe \(Microsoft, Dropbox, WebDAV\) freigeben – Google-Importe sind nie dabei/ }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ exclude_cloud_imports: false }));
    onChange.mockClear();
    fireEvent.change(screen.getByPlaceholderText("Dateien suchen"), { target: { value: "beri" } });
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    vi.useRealTimers();
    expect(searchMock).toHaveBeenCalledWith("beri");
    fireEvent.click(await screen.findByRole("checkbox", { name: "bericht.pdf" }));
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ file_ids: ["d1"] }));
  });

  it("Abgaben: mindestens eine Abgabe nötig, Hinweis auf Aussenstehende", () => {
    const { rerender } = render(
      <SubmissionFilterEditor value={defaultSubmissionFilter()} onChange={vi.fn()} assignments={[{ id: "a1", name: "Lagerberichte" }]} forceMask={false} />,
    );
    expect(screen.getByText(/ausserhalb/)).toBeInTheDocument();
    expect(screen.getByText("Wähle mindestens eine Abgabe.")).toBeInTheDocument();
    rerender(
      <SubmissionFilterEditor value={{ ...defaultSubmissionFilter(), assignment_ids: ["a1"] }} onChange={vi.fn()} assignments={[{ id: "a1", name: "Lagerberichte" }]} forceMask={false} />,
    );
    expect(screen.queryByText("Wähle mindestens eine Abgabe.")).not.toBeInTheDocument();
  });
});
