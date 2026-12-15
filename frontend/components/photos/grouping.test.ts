import { describe, expect, it } from "vitest";

import { groupEventInfo, groupPhotosByDate } from "./grouping";
import type { FileAlbumRef, FileOverviewItem } from "@/types/api";

function makeAlbum(overrides: Partial<FileAlbumRef> = {}): FileAlbumRef {
  return { id: "album-1", name: "Sommerlager 2026", kind: "cycle", is_best: false, ...overrides };
}

function makeItem(overrides: Partial<FileOverviewItem> = {}): FileOverviewItem {
  const id = overrides.id ?? `file-${Math.random().toString(36).slice(2)}`;
  return {
    id,
    original_name: "foto.jpg",
    mime_type: "image/jpeg",
    file_size_bytes: 1000,
    created_at: "2026-07-10T08:00:00Z",
    source: "gallery_upload",
    is_image: true,
    content_url: `/api/stored-files/${id}`,
    thumbnail_url: `/api/stored-files/${id}/thumbnail`,
    tags_url: `/api/stored-files/${id}/tags`,
    metadata_url: `/api/stored-files/${id}/metadata`,
    ref_label: "",
    ref_date: null,
    ref_end_date: null,
    ref_href: null,
    tags: [],
    origin_tag: "Direkt hochgeladen",
    sharpness_score: null,
    exposure_score: null,
    face_quality_score: null,
    face_analyzed_at: null,
    width: null,
    height: null,
    group_date: "2026-07-10",
    context_label: null,
    albums: [],
    is_best: null,
    ...overrides,
  };
}

describe("groupPhotosByDate", () => {
  it("groups contiguous items sharing the same group_date", () => {
    const items = [
      makeItem({ id: "a", group_date: "2026-07-10" }),
      makeItem({ id: "b", group_date: "2026-07-10" }),
      makeItem({ id: "c", group_date: "2026-07-09" }),
    ];

    const groups = groupPhotosByDate(items);

    expect(groups).toHaveLength(2);
    expect(groups[0].date).toBe("2026-07-10");
    expect(groups[0].items.map((item) => item.id)).toEqual(["a", "b"]);
    expect(groups[1].date).toBe("2026-07-09");
    expect(groups[1].items.map((item) => item.id)).toEqual(["c"]);
  });

  it("falls back to created_at's date when group_date is missing", () => {
    const items = [makeItem({ id: "a", group_date: null, created_at: "2026-01-05T12:00:00Z" })];

    const groups = groupPhotosByDate(items);

    expect(groups[0].date).toBe("2026-01-05");
  });

  it("combines a shared cycle-album name with a per-item context label", () => {
    const items = [
      makeItem({ id: "a", albums: [makeAlbum({ kind: "cycle", name: "Sommerlager 2026" })], context_label: "Tag 1" }),
      makeItem({ id: "b", albums: [makeAlbum({ kind: "cycle", name: "Sommerlager 2026" })], context_label: "Tag 1" }),
    ];

    const groups = groupPhotosByDate(items);

    expect(groups[0].contextLabel).toBe("Sommerlager 2026 · Tag 1");
  });

  it("uses only the context label when there is no cycle album", () => {
    const items = [
      makeItem({ id: "a", albums: [], context_label: "Vorstandssitzung · Bilder im Protokoll" }),
    ];

    const groups = groupPhotosByDate(items);

    expect(groups[0].contextLabel).toBe("Vorstandssitzung · Bilder im Protokoll");
  });

  it("omits a submission/manual album from the header (only cycle albums count)", () => {
    const items = [makeItem({ id: "a", albums: [makeAlbum({ kind: "submission", name: "Abgabe X" })], context_label: null })];

    const groups = groupPhotosByDate(items);

    expect(groups[0].contextLabel).toBeUndefined();
  });

  it("labels a multi-day Termin's date sections with their day index", () => {
    const items = [
      makeItem({
        id: "a",
        group_date: "2026-07-11",
        context_label: "Sommerlager",
        ref_date: "2026-07-10",
        ref_end_date: "2026-07-13",
      }),
      makeItem({
        id: "b",
        group_date: "2026-07-11",
        context_label: "Sommerlager",
        ref_date: "2026-07-10",
        ref_end_date: "2026-07-13",
      }),
    ];

    const groups = groupPhotosByDate(items);

    expect(groups[0].contextLabel).toBe("Sommerlager, Tag 2");
  });

  it("beschriftet den Tag eines mehrtägigen Termins mit der übergebenen Übersetzung", () => {
    const item = (id: string) => makeItem({ id, group_date: "2026-07-11", context_label: "Sommerlager", ref_date: "2026-07-10", ref_end_date: "2026-07-13" });

    const groups = groupPhotosByDate([item("a"), item("b")], (day) => `Day ${day}`);

    expect(groups[0].contextLabel).toBe("Sommerlager, Day 2");
  });

  it("does not add a day index for a single-day Termin", () => {
    const items = [
      makeItem({ id: "a", group_date: "2026-07-10", context_label: "Vorstandssitzung", ref_date: "2026-07-10", ref_end_date: null }),
    ];

    const groups = groupPhotosByDate(items);

    expect(groups[0].contextLabel).toBe("Vorstandssitzung");
  });

  it("preserves the input order of distinct dates", () => {
    const items = [
      makeItem({ id: "a", group_date: "2026-08-12" }),
      makeItem({ id: "b", group_date: "2026-07-10" }),
      makeItem({ id: "c", group_date: "2026-08-12" }),
    ];

    const groups = groupPhotosByDate(items);

    expect(groups.map((group) => group.date)).toEqual(["2026-08-12", "2026-07-10"]);
  });
});

describe("groupEventInfo (Ortsangabe der Zeitleiste)", () => {
  it("nennt den Anlass und den Tag im mehrtägigen Termin", () => {
    const items = [
      makeItem({ context_label: "Sommerlager 2026", ref_date: "2026-07-12", ref_end_date: "2026-07-25", group_date: "2026-07-13" }),
      makeItem({ context_label: "Sommerlager 2026", ref_date: "2026-07-12", ref_end_date: "2026-07-25", group_date: "2026-07-13" }),
    ];
    expect(groupEventInfo(items, "2026-07-13")).toEqual({ name: "Sommerlager 2026", day: 2, days: 14 });
  });

  it("nimmt sonst das Zyklus-Album und lässt den Tag bei eintägigem Anlass weg", () => {
    expect(groupEventInfo([makeItem({ albums: [makeAlbum({ name: "Herbstlager" })] })], "2026-07-10")).toEqual({ name: "Herbstlager" });
    expect(groupEventInfo([makeItem({ context_label: "HV", ref_date: "2026-03-14" })], "2026-03-14")).toEqual({ name: "HV" });
  });

  it("ohne Kontext kein Anlass, ausserhalb des Termins kein Tag", () => {
    expect(groupEventInfo([makeItem()], "2026-07-10")).toBeUndefined();
    expect(groupEventInfo([makeItem({ context_label: "Lager", ref_date: "2026-07-12", ref_end_date: "2026-07-14" })], "2026-07-20")).toEqual({ name: "Lager" });
  });
});
