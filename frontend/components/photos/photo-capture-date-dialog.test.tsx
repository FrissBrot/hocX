import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import dePhotos from "@/messages/de/photos.json";

const browserApiFetchMock = vi.fn();
const showToastMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import type { EventSummary, FileOverviewItem } from "@/types/api";

import { MAX_CAPTURE_DATE_SELECTION, PhotoCaptureDateDialog, cameraSeconds, describeOffset, noTimeShiftNote, splitOffset, wholeShiftDays } from "./photo-capture-date-dialog";

const emptyResult = { updated_ids: [], unchanged_ids: [], skipped_no_date_ids: [], invalid_ids: [], not_found_ids: [] };
const emptyPreview = {
  will_change: 0, unchanged: 0, no_date: 0, date_only_unchanged: 0, date_only_changed: 0, invalid: 0,
  not_found: 0, no_date_ids: [], samples: [], day_changes: 0, event_changes: 0, event_transitions: [],
};

function event(id: string, title: string, date: string, extra: Partial<EventSummary> = {}): EventSummary {
  return { id, title, event_date: date, event_end_date: null, start_time: null, location: null, is_cancelled: false, ...extra } as EventSummary;
}

const EVENTS = [
  event("e1", "Sommerlager 2026", "2026-07-11", { event_end_date: "2026-07-18", start_time: "14:00:00", location: "Melchsee-Frutt" }),
  event("e2", "Sommerlager 2025", "2025-07-12", { event_end_date: "2025-07-19", start_time: "13:30:00", location: "Wiesenberg" }),
  event("e3", "Gruppenstunde Glühwürmer", "2026-06-14", { start_time: "14:00:00", location: "Jublaheim" }),
  event("e4", "Elternabend", "2026-06-14", { start_time: "19:30:00" }),
  event("e5", "Abgesagt", "2026-06-14", { is_cancelled: true }),
];

/** Antworten je Endpunkt: Termine, Live-Vorschau, Speichern. */
function mockApi({ events = EVENTS, preview = (body: { file_ids: string[] }) => ({ ...emptyPreview, will_change: body.file_ids.length }), apply }: {
  events?: EventSummary[] | Error;
  preview?: (body: { file_ids: string[] }) => unknown;
  apply: (body: Record<string, unknown>) => unknown;
}) {
  browserApiFetchMock.mockImplementation((url: string, init?: { body: string }) => {
    if (url.startsWith("/api/events")) return events instanceof Error ? Promise.reject(events) : Promise.resolve(events);
    const body = init?.body ? JSON.parse(init.body) : {};
    if (url === "/api/files/bulk-capture-date/preview") return Promise.resolve(preview(body));
    if (url === "/api/files/bulk-capture-date") {
      const result = apply(body);
      return result instanceof Error ? Promise.reject(result) : Promise.resolve(result);
    }
    return Promise.resolve(null);
  });
}

function renderDialog(fileIds = ["a", "b", "c"], extra: { referenceItems?: FileOverviewItem[] } = {}) {
  const onDone = vi.fn();
  const onClose = vi.fn();
  render(<PhotoCaptureDateDialog open fileIds={fileIds} onClose={onClose} onDone={onDone} {...extra} />);
  return { onDone, onClose };
}

function posts() {
  return browserApiFetchMock.mock.calls.filter(([url]) => url === "/api/files/bulk-capture-date").map(([, init]) => JSON.parse(init.body));
}

function combo() {
  return screen.getByRole("combobox", { name: "Datum oder Termin" });
}

describe("PhotoCaptureDateDialog (Mehrfachauswahl «Aufnahmedatum ändern», Design 2bcd3836c55a)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    showToastMock.mockReset();
  });

  it("setzt ein getipptes Datum mit Uhrzeit (TimeInput korrigiert 1430) - ohne Rückfrage, mit Live-Vorschau", async () => {
    mockApi({ apply: () => ({ ...emptyResult, updated_ids: ["a", "b"], not_found_ids: ["c"] }) });
    const { onDone, onClose } = renderDialog();
    expect(screen.getByText("Gilt für 3 ausgewählte Bilder")).toBeInTheDocument();
    const apply = screen.getByRole("button", { name: "3 Bilder ändern" });
    expect(apply).toBeDisabled(); // Datum fehlt
    expect(screen.getByText("Noch nichts gewählt")).toBeInTheDocument();

    fireEvent.focus(combo());
    fireEvent.change(combo(), { target: { value: "01.08.2024" } });
    // Vorschlag «Datum» ist markiert, Enter übernimmt
    expect(screen.getByRole("option", { name: /01\.08\.2024/ })).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(combo(), { key: "Enter" });
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(screen.getByText(/01\.08\.2024/, { selector: ".capture-date-chosen" })).toBeInTheDocument();

    const time = screen.getByLabelText("Uhrzeit (optional)");
    fireEvent.change(time, { target: { value: "1430" } });
    fireEvent.blur(time);
    expect(time).toHaveValue("14:30");
    expect(await screen.findByText("3 Bilder werden geändert.")).toBeInTheDocument();
    expect(browserApiFetchMock).toHaveBeenCalledWith("/api/files/bulk-capture-date/preview", expect.objectContaining({ method: "POST" }));

    fireEvent.click(apply);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(posts()[0]).toEqual({ file_ids: ["a", "b", "c"], mode: "set", corrected_date: "2024-08-01", corrected_time: "14:30" });
    expect(showToastMock).toHaveBeenCalledWith("Aufnahmedatum von 2 Bildern geändert.", "success");
    expect(showToastMock).toHaveBeenCalledWith(expect.stringContaining("1 Bild nicht gefunden oder nicht änderbar"), "info");
    expect(onClose).toHaveBeenCalled();
  });

  it("sucht Termine per Name (Tastatur), übernimmt Datum und Uhrzeit und fragt bei mehrtägigen Terminen nach dem Tag", async () => {
    mockApi({ apply: () => ({ ...emptyResult, updated_ids: ["a"], batch_id: "b-1" }) });
    renderDialog(["a"]);
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/events?skip=0&limit=500"));
    fireEvent.focus(combo());
    expect(await screen.findByText("Letzte Termine")).toBeInTheDocument();
    fireEvent.change(combo(), { target: { value: "sommerl" } });
    const options = screen.getAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual([
      expect.stringContaining("Sommerlager 2026"),
      expect.stringContaining("Sommerlager 2025"),
    ]);
    expect(options[1]).toHaveTextContent("8 Tage");
    fireEvent.keyDown(combo(), { key: "ArrowDown" });
    expect(options[1]).toHaveAttribute("aria-selected", "true");
    expect(combo()).toHaveAttribute("aria-activedescendant", options[1].id);
    fireEvent.keyDown(combo(), { key: "Enter" });

    expect(combo()).toHaveValue("Sommerlager 2025");
    expect(screen.getByText("Termin", { selector: ".badge" })).toBeInTheDocument();
    expect(screen.getByLabelText("Uhrzeit (optional)")).toHaveValue("13:30");
    expect(screen.getByText("Vom Termin übernommen.")).toBeInTheDocument();
    const days = within(screen.getByRole("group", { name: "Tag im Termin" })).getAllByRole("button");
    expect(days).toHaveLength(8);
    expect(days[0]).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(days[2]);
    expect(days[2]).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("Uhrzeit (optional)")).toHaveValue(""); // Uhrzeit gilt nur für den ersten Tag

    fireEvent.click(screen.getByRole("button", { name: "1 Bild ändern" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0]).toEqual({ file_ids: ["a"], mode: "set", corrected_date: "2025-07-14", corrected_time: null });
  });

  it("zeigt zu einem Datum die Termine an diesem Tag und sperrt Daten in der Zukunft", async () => {
    mockApi({ apply: () => emptyResult });
    renderDialog(["a"]);
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/events?skip=0&limit=500"));
    fireEvent.focus(combo());
    fireEvent.change(combo(), { target: { value: "14.06.2026" } });
    expect(await screen.findByText("Termine an diesem Tag")).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /Gruppenstunde Glühwürmer/ })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /Elternabend/ })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Abgesagt/ })).not.toBeInTheDocument();

    fireEvent.change(combo(), { target: { value: "01.01.2099" } });
    const future = screen.getByRole("option", { name: /01\.01\.2099/ });
    expect(future).toBeDisabled();
    expect(future).toHaveTextContent("Liegt in der Zukunft und ist nicht möglich.");
    fireEvent.keyDown(combo(), { key: "Enter" });
    expect(screen.getByText("Noch nichts gewählt")).toBeInTheDocument();

    fireEvent.change(combo(), { target: { value: "Skilager" } });
    expect(screen.getByText("Kein Termin gefunden für «Skilager». Tippe ein Datum wie 14.06.2026 oder einen anderen Namen.")).toBeInTheDocument();
    // Escape schliesst nur die Liste
    fireEvent.keyDown(combo(), { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("listbox")).not.toBeInTheDocument());
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("bleibt ohne Termine (z. B. ohne Leserecht) als Datumsfeld nutzbar", async () => {
    mockApi({ events: new Error("Forbidden"), apply: () => ({ ...emptyResult, updated_ids: ["a"] }) });
    renderDialog(["a"]);
    fireEvent.focus(combo());
    fireEvent.change(combo(), { target: { value: "02.05.2026" } });
    fireEvent.keyDown(combo(), { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "1 Bild ändern" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0].corrected_date).toBe("2026-05-02");
  });

  it("zeigt im Kopf Vorschaubilder und das gemeinsame aktuelle Datum", () => {
    mockApi({ apply: () => emptyResult });
    const item = (id: string) => ({ id, original_name: `${id}.jpg`, thumbnail_url: `/t/${id}`, group_date: "2026-01-03" }) as FileOverviewItem;
    renderDialog(["a", "b"], { referenceItems: [item("a"), item("b")] });
    expect(screen.getByText("Gilt für 2 ausgewählte Bilder · jetzt 03.01.2026")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Aufnahmedatum ändern" })).toBeInTheDocument();
  });

  it("öffnet aus dem Upload-Vorgang im Modus «Verschieben», hängt den Vorgang an und meldet Dokumente", async () => {
    mockApi({ apply: () => ({ ...emptyResult, updated_ids: ["a"], skipped_not_image_ids: ["d"], batch_id: "batch-1" }) });
    const onDone = vi.fn();
    render(<PhotoCaptureDateDialog open fileIds={["a", "d"]} uploadJobId="job-1" initialMode="shift" onClose={vi.fn()} onDone={onDone} />);
    expect(screen.getByLabelText("Tage")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Auf Datum setzen" }));
    fireEvent.focus(combo());
    fireEvent.change(combo(), { target: { value: "02.05.2026" } });
    fireEvent.keyDown(combo(), { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "2 Bilder ändern" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(posts()[0]).toEqual({ file_ids: ["a", "d"], mode: "set", corrected_date: "2026-05-02", corrected_time: null, upload_job_id: "job-1" });
    expect(showToastMock).toHaveBeenCalledWith("Aufnahmedatum von 1 Bild geändert.", "success", expect.objectContaining({ action: expect.any(Object) }));
    expect(showToastMock).toHaveBeenCalledWith(expect.stringContaining("1 Dokument hat kein Aufnahmedatum und bleibt unverändert."), "info");
  });

  it("verschiebt früher um Tage, Stunden und Minuten (Stepper) und meldet übersprungene Bilder ohne Datum", async () => {
    mockApi({ apply: () => ({ ...emptyResult, updated_ids: ["a", "b"], skipped_no_date_ids: ["c"], batch_id: "batch-1" }) });
    renderDialog();
    fireEvent.click(screen.getByRole("tab", { name: "Verschieben" }));
    fireEvent.click(screen.getByRole("tab", { name: "Früher" }));
    fireEvent.click(screen.getByRole("button", { name: "Tage mehr" }));
    expect(screen.getByLabelText("Tage")).toHaveValue(1);
    fireEvent.click(screen.getByRole("button", { name: "Stunden mehr" }));
    fireEvent.click(screen.getByRole("button", { name: "Stunden mehr" }));
    fireEvent.click(screen.getByRole("button", { name: "Stunden mehr" }));
    fireEvent.click(screen.getByRole("button", { name: "Stunden weniger" }));
    fireEvent.change(screen.getByLabelText("Minuten"), { target: { value: "15" } });
    expect(screen.getByRole("button", { name: "Minuten weniger" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "3 Bilder ändern" }));

    await waitFor(() => expect(posts()[0]).toEqual({ file_ids: ["a", "b", "c"], mode: "shift", shift_days: -1, shift_hours: -2, shift_minutes: -15 }));
    expect(showToastMock).toHaveBeenCalledWith("1 Bild ohne Aufnahmedatum übersprungen.", "info");
    const success = showToastMock.mock.calls.find(([text]) => text === "Aufnahmedatum von 2 Bildern geändert.");
    expect(success?.[2]?.action?.label).toBe("Rückgängig");
    browserApiFetchMock.mockResolvedValue({ restored_ids: ["a", "b"], conflict_ids: [], not_found_ids: [] });
    success?.[2]?.action?.onClick();
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/capture-changes/batch-1/undo", { method: "POST" }));
  });

  it("weist bei Stunden darauf hin, dass bei Bildern ohne Uhrzeit nur ganze Tage wirken, und meldet sie", async () => {
    mockApi({ apply: () => ({ ...emptyResult, updated_ids: ["a"], no_time_unchanged_ids: ["b", "c"] }) });
    renderDialog();
    fireEvent.click(screen.getByRole("tab", { name: "Verschieben" }));
    fireEvent.change(screen.getByLabelText("Tage"), { target: { value: "2" } });
    expect(screen.queryByText(/Bilder ohne Uhrzeit/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Tage"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("tab", { name: "Früher" }));
    fireEvent.change(screen.getByLabelText("Stunden"), { target: { value: "13" } });
    expect(screen.getByText("Bilder ohne Uhrzeit bleiben unverändert: bei ihnen wirken nur ganze Tage.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "3 Bilder ändern" }));
    await waitFor(() => expect(posts()[0]).toEqual({ file_ids: ["a", "b", "c"], mode: "shift", shift_days: 0, shift_hours: -13 }));
    expect(showToastMock).toHaveBeenCalledWith("2 Bilder unverändert – keine Uhrzeit.", "info");
  });

  it("meldet Bilder ohne Uhrzeit, die nur um ganze Tage verschoben wurden", async () => {
    mockApi({ apply: () => ({ ...emptyResult, updated_ids: ["a", "b"], date_only_ids: ["b"] }) });
    renderDialog(["a", "b"]);
    fireEvent.click(screen.getByRole("tab", { name: "Verschieben" }));
    fireEvent.click(screen.getByRole("tab", { name: "Früher" }));
    fireEvent.change(screen.getByLabelText("Tage"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Stunden"), { target: { value: "5" } });
    expect(screen.getByText("Bilder ohne Uhrzeit werden nur um 1 Tag verschoben: bei ihnen wirken nur ganze Tage.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "2 Bilder ändern" }));
    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("1 Bild ohne Uhrzeit nur um ganze Tage verschoben.", "info"));
  });

  it("verlangt beim Verschieben einen Versatz und nur nicht negative Ganzzahlen", () => {
    mockApi({ apply: () => emptyResult });
    renderDialog();
    fireEvent.click(screen.getByRole("tab", { name: "Verschieben" }));
    const apply = screen.getByRole("button", { name: "3 Bilder ändern" });
    expect(apply).toBeDisabled();
    expect(screen.getByRole("button", { name: "Stunden weniger" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Stunden"), { target: { value: "1.5" } });
    expect(apply).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Stunden"), { target: { value: "-1" } });
    expect(apply).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Stunden"), { target: { value: "1" } });
    expect(apply).toBeEnabled();
  });

  it("rechnet die Vorschau live und stückelt grosse Auswahlen mit derselben Korrektur", async () => {
    const ids = Array.from({ length: 501 }, (_, index) => `id-${index}`);
    mockApi({
      preview: (body) => ({
        ...emptyPreview, will_change: body.file_ids.length, day_changes: 2,
        samples: [{ id: body.file_ids[0], name: `${body.file_ids[0]}.jpg`, thumbnail_url: "/t", before: "2026-01-03T10:12:00", before_has_time: true, before_source: "exif", after: "2026-01-03T11:27:00", after_has_time: true }],
        event_transitions: [{ from_event: null, to_event: { title: "Sommerlager", date: "2026-07-11" }, count: 1 }],
      }),
      apply: (body) => ({ ...emptyResult, updated_ids: body.file_ids, batch_id: "b-7" }),
    });
    renderDialog(ids);
    fireEvent.click(screen.getByRole("tab", { name: "Verschieben" }));
    fireEvent.change(screen.getByLabelText("Minuten"), { target: { value: "75" } });
    expect(await screen.findByText("501 Bilder werden geändert.")).toBeInTheDocument();
    expect(screen.getByText("4 Bilder wechseln den Kalendertag.")).toBeInTheDocument(); // je Stück 2
    expect(screen.getAllByText("03.01.2026 11:27")).toHaveLength(2);
    expect(screen.getAllByText("1 Bild: kein Termin → Sommerlager (11.07.2026)").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "501 Bilder ändern" }));
    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("Aufnahmedatum von 501 Bildern geändert.", "success", expect.anything()));
    expect(posts().map((post) => post.file_ids.length)).toEqual([500, 1]);
    expect(posts()[0].batch_id).toBeUndefined();
    expect(posts()[1].batch_id).toBe("b-7");
    expect(posts()[0].shift_minutes).toBe(15);
    expect(posts()[0].shift_hours).toBe(1);
  });

  it("stellt das Original wieder her", async () => {
    mockApi({ apply: () => ({ ...emptyResult, updated_ids: ["a"], unchanged_ids: ["b"] }) });
    renderDialog(["a", "b"]);
    fireEvent.click(screen.getByRole("tab", { name: "Original" }));
    expect(screen.getByText(/Entfernt die Korrektur/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Wiederherstellen" }));
    await waitFor(() => expect(posts()[0]).toEqual({ file_ids: ["a", "b"], mode: "reset" }));
  });

  it("sperrt mehr als 10 000 Bilder", () => {
    mockApi({ apply: () => emptyResult });
    renderDialog(Array.from({ length: MAX_CAPTURE_DATE_SELECTION + 1 }, (_, index) => `id-${index}`));
    expect(screen.getByText(/Bitte höchstens 10.000 Bilder auswählen/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Original" }));
    expect(screen.getByRole("button", { name: "Wiederherstellen" })).toBeDisabled();
  });

  it("zeigt Fehler aus dem Backend", async () => {
    mockApi({ apply: () => new Error("Bitte 1 bis 500 Bilder auswählen") });
    renderDialog();
    fireEvent.click(screen.getByRole("tab", { name: "Original" }));
    fireEvent.click(screen.getByRole("button", { name: "Wiederherstellen" }));
    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("Bitte 1 bis 500 Bilder auswählen", "error"));
  });
});

describe("describeOffset", () => {
  const t = createTranslator({ locale: "de", messages: { photos: dePhotos }, namespace: "photos.captureCorrection" });

  it("verrechnet gemischte Vorzeichen und beschreibt die Richtung", () => {
    expect(describeOffset(1, -2, t)).toEqual({ offset: "22 Stunden", direction: "later" });
    expect(describeOffset(-2, 0, t)).toEqual({ offset: "2 Tage", direction: "earlier" });
    expect(describeOffset(0, 25, t)).toEqual({ offset: "1 Tag und 1 Stunde", direction: "later" });
    expect(describeOffset(0, -1, t, -15)).toEqual({ offset: "1 Stunde und 15 Minuten", direction: "earlier" });
  });

  it("zerlegt Sekunden des Referenzfoto-Modus mit einheitlichem Vorzeichen", () => {
    expect(splitOffset(-(3600 + 15 * 60 + 7))).toEqual({ days: 0, hours: -1, minutes: -15, seconds: -7 });
    expect(splitOffset(86_400 + 60)).toEqual({ days: 1, hours: 0, minutes: 1, seconds: 0 });
  });

  it("liest die Kamerazeit aus der Korrektur bzw. dem EXIF-Datum", () => {
    expect(cameraSeconds({ capture_corrected_at: null, exif_taken_at: "2026-05-02T10:00:30+00:00" })).toBe(Date.UTC(2026, 4, 2, 10, 0, 30) / 1000);
    expect(cameraSeconds({ capture_corrected_at: "2026-05-02T12:00:00+00:00", capture_corrected_has_time: false, exif_taken_at: null })).toBeNull();
  });
});

describe("wholeShiftDays / noTimeShiftNote (wie image_metadata_service.whole_shift_days)", () => {
  const t = createTranslator({ locale: "de", messages: { photos: dePhotos }, namespace: "photos.captureCorrection" });

  it("rundet den Gesamtversatz gegen null auf ganze Tage", () => {
    expect(wholeShiftDays(0, -13)).toBe(0);
    expect(wholeShiftDays(0, 13)).toBe(0);
    expect(wholeShiftDays(1, -2)).toBe(0);
    expect(wholeShiftDays(0, -30)).toBe(-1);
    expect(wholeShiftDays(-2, -5)).toBe(-2);
    expect(wholeShiftDays(3, 0)).toBe(3);
  });

  it("hat nur bei Stundenanteil einen Hinweis", () => {
    expect(noTimeShiftNote(2, 0, t)).toBeNull();
    expect(noTimeShiftNote(0, 48, t)).toBeNull();
    expect(noTimeShiftNote(0, -13, t)).toContain("bleiben unverändert");
    expect(noTimeShiftNote(3, 4, t)).toContain("nur um 3 Tage");
  });
});
