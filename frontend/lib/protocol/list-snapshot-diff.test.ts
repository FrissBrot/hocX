import { describe, expect, it } from "vitest";

import { diffWholeListSnapshot } from "./list-snapshot-diff";
import type { WholeListSnapshot } from "@/types/api";

const columns = [
  { id: "c1", title: "Ämtli", value_type: "text", sort_index: 0 },
  { id: "c2", title: "Gesucht ab", value_type: "text", sort_index: 1 },
  { id: "c3", title: "Person", value_type: "participant", sort_index: 2 },
] as WholeListSnapshot["columns"];

const snapshot = (entries: Array<[string, string, string, string]>): WholeListSnapshot => ({
  synced_version: 1, columns, label_column_id: "c1", responsible_column_id: "c3", previous: null,
  entries: entries.map(([id, a, b, p], index) => ({ id, sort_index: index, values: { c1: { text_value: a }, c2: { text_value: b }, c3: { participant_id: p } } })),
});

const words = { yes: "Ja", no: "Nein" };

describe("diffWholeListSnapshot", () => {
  it("erkennt geänderte, neue und entfernte Einträge über die id", () => {
    const before = snapshot([["1", "Präsidium", "Sommer 2027", "p1"], ["2", "Lagerküche", "Juli 2027", "p1"], ["3", "Kasse", "", "p2"]]);
    const after = snapshot([["1", "Präsidium", "Sommer 2027", "p1"], ["2", "Lagerküche", "Juni 2027", "p1"], ["4", "Website", "Mai 2027", "p2"]]);
    const diff = diffWholeListSnapshot(before, after, { p1: "Anna", p2: "Beat" }, words);
    expect(diff.unchanged).toBe(1);
    expect(diff.columns.map((column) => column.id)).toEqual(["c2"]);
    expect(diff.rows.map((row) => [row.change, row.label])).toEqual([["changed", "Lagerküche"], ["added", "Website"], ["removed", "Kasse"]]);
    expect(diff.rows[0].before.c2).toBe("Juli 2027");
    expect(diff.rows[0].after.c2).toBe("Juni 2027");
  });

  it("vergleicht Personen über den Namen und zeigt ohne geänderte Spalte die Personen-Spalte", () => {
    const before = snapshot([["1", "Leitung", "", "p1"]]);
    const after = snapshot([["1", "Leitung", "", "p1"], ["2", "Kurse", "", "p2"]]);
    const diff = diffWholeListSnapshot(before, after, { p1: "Anna", p2: "Beat" }, words);
    expect(diff.columns.map((column) => column.id)).toEqual(["c3"]);
    expect(diff.rows).toHaveLength(1);
    expect(diff.rows[0].after.c3).toBe("Beat");
  });

  it("meldet keine Änderung bei gleichem Stand", () => {
    const same = snapshot([["1", "Leitung", "x", "p1"]]);
    const diff = diffWholeListSnapshot(same, same, {}, words);
    expect(diff.rows).toHaveLength(0);
    expect(diff.unchanged).toBe(1);
  });
});
