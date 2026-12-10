import { describe, expect, it } from "vitest";

import {
  applyTemplate,
  initialWizardState,
  previewRequest,
  reconcileResponsible,
  stepProblem,
  windowModesFor,
  withSource,
  wizardPayload,
  wizardSlug,
  type WizardState,
} from "./wizard";
import type { SubmissionPreview } from "@/types/api";

const TODAY = "2026-12-10";

function state(values: Partial<WizardState>): WizardState {
  return { ...initialWizardState, title: "Fotos Teamanlässe", access_mode: "link", ...values };
}

function preview(sources: SubmissionPreview["responsible_sources"]): SubmissionPreview {
  return { element_count: 3, samples: [], responsible_sources: sources, people: 0, cannot_submit: 0, cannot_submit_names: [] };
}

describe("Vorlagen", () => {
  it("füllen Quelle, Zeitraum und Dateien vor; Titel, Grundsatz und Links bleiben", () => {
    const start = state({ link_ids: ["l1"], access_mode: "internal" });
    const photos = applyTemplate(start, "photos", TODAY);
    expect(photos).toMatchObject({ source_type: "events", window_mode: "around", offset_days_before: 0, offset_days_after: 14, file_groups: ["photos", "videos"], max_files_per_element: "" });
    expect(photos).toMatchObject({ title: "Fotos Teamanlässe", access_mode: "internal", link_ids: ["l1"] });
    expect(applyTemplate(start, "listDocs", TODAY)).toMatchObject({ source_type: "list", window_mode: "manual" });
    expect(applyTemplate(start, "once", TODAY)).toMatchObject({ source_type: "manual", window_mode: "deadline", deadline: "2026-12-24" });
    expect(applyTemplate(photos, "blank", TODAY)).toMatchObject({ ...initialWizardState, template: "blank", title: "Fotos Teamanlässe", access_mode: "internal", link_ids: ["l1"] });
  });

  it("Termine kennen keinen Stichtag, Listen kein «rund um den Anlass»", () => {
    expect(windowModesFor("events")).toEqual(["manual", "around"]);
    expect(windowModesFor("list")).toEqual(["manual", "deadline"]);
    expect(withSource(state({ window_mode: "around" }), "list").window_mode).toBe("manual");
    expect(withSource(state({ window_mode: "deadline", responsible_participant_source: "x" }), "manual")).toMatchObject({ window_mode: "deadline", responsible_participant_source: "" });
  });
});

describe("stepProblem", () => {
  it("verlangt Titel und Grundsatzentscheid im ersten Schritt", () => {
    expect(stepProblem(state({ title: " " }), "what")).toBe("title");
    expect(stepProblem(state({ access_mode: null }), "what")).toBe("accessMode");
    expect(stepProblem(state({}), "what")).toBeNull();
  });

  it("verlangt bei «nur intern» Verantwortliche, beim Link nicht", () => {
    expect(stepProblem(state({ tag_filter: "" }), "who")).toBe("tag");
    expect(stepProblem(state({ tag_filter: "Teamanlass" }), "who")).toBeNull();
    expect(stepProblem(state({ tag_filter: "Teamanlass", access_mode: "internal" }), "who")).toBe("responsibleSource");
    expect(stepProblem(state({ source_type: "list", access_mode: "internal", list_definition_id: "list-1", responsible_participant_source: "betreuer" }), "who")).toBeNull();
    expect(stepProblem(state({ source_type: "manual", access_mode: "internal" }), "who")).toBe("responsiblePeople");
    expect(stepProblem(state({ source_type: "manual" }), "who")).toBeNull();
    expect(stepProblem(state({ tag_filter: "T", cycle_config_id: "c1", cycle_offsets: [] }), "who")).toBe("cycle");
  });

  it("prüft Zeitfenster und Stichtag erst ab «Wann und was»", () => {
    const listState = state({ source_type: "list", list_definition_id: "l", window_mode: "deadline", deadline: "" });
    expect(stepProblem(listState, "who")).toBeNull();
    expect(stepProblem(listState, "when")).toBe("deadline");
    expect(stepProblem(state({ tag_filter: "T", window_mode: "around", offset_days_after: 99999 }), "review")).toBe("window");
  });
});

describe("wizardPayload", () => {
  it("Termin-Abgabe «nur intern»: keine Links, kein persönlicher Link, Personenfeld, Zeitfenster", () => {
    const payload = wizardPayload(state({
      access_mode: "internal", tag_filter: "Teamanlass", responsible_participant_source: "leadership_ids", link_ids: ["l1"],
      window_mode: "around", offset_days_before: 0, offset_days_after: 14, file_groups: ["pdf"], deadline: "2027-01-01",
    }));
    expect(payload).toMatchObject({
      title: "Fotos Teamanlässe", public_slug: "fotos-teamanlaesse", source_type: "events", tag_filter: "Teamanlass",
      offset_days_before: 0, offset_days_after: 14, deadline: null, list_definition_id: null, cycle_config_id: null, cycle_offsets: [],
      responsible_participant_source: "leadership_ids", access_mode: "internal", link_ids: [], owner_access: "off", allowed_file_types: ["pdf"],
    });
    expect(payload).not.toHaveProperty("manual_elements");
  });

  it("Listen-Abgabe mit Link: Stichtag an der Abgabe, Links übernommen, ohne Zeitfenster", () => {
    const payload = wizardPayload(state({ source_type: "list", list_definition_id: "list-1", window_mode: "deadline", deadline: "2027-07-04", link_ids: ["l1"], offset_days_after: 3 }));
    expect(payload).toMatchObject({
      source_type: "list", list_definition_id: "list-1", deadline: "2027-07-04", tag_filter: null,
      offset_days_before: null, offset_days_after: null, link_ids: ["l1"], access_mode: "link", owner_access: "manage",
    });
  });

  it("Einmalige Sammlung: ein Abgabefeld mit Titel, Stichtag und allen Personen", () => {
    const payload = wizardPayload(state({ source_type: "manual", access_mode: "internal", responsible_participant_ids: ["p1", "p2"], window_mode: "deadline", deadline: "2027-01-31" }));
    expect(payload).toMatchObject({ source_type: "manual", deadline: null, responsible_participant_source: null, tag_filter: null, link_ids: [] });
    expect(payload.manual_elements).toEqual([{ id: null, name: "Fotos Teamanlässe", window_start: null, window_end: "2027-01-31", responsible_participant_ids: ["p1", "p2"] }]);
  });

  it("«bei Höchstzahl» ohne Höchstzahl fällt auf «nie» zurück; ohne Dateigruppe alle Typen", () => {
    const payload = wizardPayload(state({ tag_filter: "T", max_files_per_element: "", auto_close: "max_files" }));
    expect(payload).toMatchObject({ max_files_per_element: null, auto_close: "never", allowed_file_types: [] });
  });

  it("Slug aus dem Titel, sonst ein neutraler", () => {
    expect(wizardSlug("Berichte 2027!")).toBe("berichte-2027");
    expect(wizardSlug("???")).toBe("abgabe");
  });
});

describe("previewRequest", () => {
  it("wartet auf Tag bzw. Liste und schickt nur Felder der Quelle", () => {
    expect(previewRequest(state({ tag_filter: "" }))).toBeNull();
    expect(previewRequest(state({ source_type: "list" }))).toBeNull();
    expect(previewRequest(state({ tag_filter: "T", cycle_config_id: "c", cycle_offsets: [0], window_mode: "around", offset_days_before: 1, offset_days_after: 2 }))).toEqual({
      source_type: "events", tag_filter: "T", cycle_config_id: "c", cycle_offsets: [0], offset_days_before: 1, offset_days_after: 2,
      responsible_participant_source: null, access_mode: "link",
    });
    expect(previewRequest(state({ source_type: "manual", responsible_participant_ids: ["p"], access_mode: "internal" }))).toEqual({
      source_type: "manual", deadline: null, responsible_participant_ids: ["p"], access_mode: "internal",
    });
  });
});

describe("reconcileResponsible", () => {
  const sources = preview([
    { key: "organizer_ids", title: null, filled: 2 },
    { key: "leadership_ids", title: null, filled: 9 },
    { key: "spezial1_ids", title: null, filled: 0 },
  ]);

  it("wählt bei «nur intern» die Quelle mit den meisten Einträgen vor", () => {
    expect(reconcileResponsible(state({ access_mode: "internal" }), sources)).toBe("leadership_ids");
    expect(reconcileResponsible(state({ access_mode: "link" }), sources)).toBe("");
  });

  it("behält eine gefüllte Wahl und verwirft eine leere", () => {
    expect(reconcileResponsible(state({ responsible_participant_source: "organizer_ids" }), sources)).toBe("organizer_ids");
    expect(reconcileResponsible(state({ responsible_participant_source: "spezial1_ids" }), sources)).toBe("");
  });
});
