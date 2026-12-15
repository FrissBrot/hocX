import { describe, expect, it } from "vitest";

import { blockKind } from "@/lib/protocol/block-kind";
import { peopleBlockHasContacts, peopleListColumn, peopleNameGroups, type PeopleSnapshot } from "@/lib/protocol/people-block";

function snapshot(entries: { name?: string; group?: string }[], group = true): PeopleSnapshot {
  return {
    snapshot_version: 2,
    synced_version: 0,
    columns: [],
    label_column_id: "name",
    responsible_column_id: null,
    entries: entries.map((entry, index) => ({
      id: index + 1,
      sort_index: index + 1,
      values: { name: entry.name ? { text_value: entry.name } : {}, ...(group ? { group: entry.group ? { text_value: entry.group } : {} } : {}) },
    })),
    people_meta: { group_column: group ? "group" : null },
  } as unknown as PeopleSnapshot;
}

describe("Block «Personen anzeigen»", () => {
  it("erkennt den Formular-Block als people", () => {
    expect(blockKind({ element_type_code: "form", configuration_snapshot_json: { people_block: true, rows: [] } })).toBe("people");
    expect(blockKind({ element_type_code: "form", configuration_snapshot_json: { people_block: true, linked_list_id: 3, rows: [] } })).toBe("list");
  });

  it("fasst die Namensliste je Gruppe zusammen, unbesetzte ohne Namen", () => {
    const groups = peopleNameGroups(snapshot([{ name: "Anna", group: "Kassier" }, { name: "Ben", group: "Revision" }, { name: "Cla", group: "Revision" }, { group: "Aktuar" }]));
    expect(groups).toEqual([
      { group: "Kassier", names: ["Anna"] },
      { group: "Revision", names: ["Ben", "Cla"] },
      { group: "Aktuar", names: [] },
    ]);
  });

  it("ohne Gruppierung eine Zeile", () => {
    expect(peopleNameGroups(snapshot([{ name: "Anna" }, { name: "Ben" }], false))).toEqual([{ group: "", names: ["Anna", "Ben"] }]);
    expect(peopleListColumn("abc")).toBe("list:abc");
  });
});

describe("peopleBlockHasContacts", () => {
  it("erkennt Kontaktspalten in Einstellung, Momentaufnahme und Rückgängig", () => {
    expect(peopleBlockHasContacts({ people_block: true, people_columns: ["nickname"] })).toBe(false);
    expect(peopleBlockHasContacts({ people_block: true, people_columns: ["phone"] })).toBe(true);
    expect(peopleBlockHasContacts({ people_block: true, people_columns: [], list_snapshot: { columns: [{ id: "address" }] } })).toBe(true);
    expect(peopleBlockHasContacts({ people_block: true, people_columns: [], list_snapshot: { columns: [], previous: { columns: [{ id: "birthdate" }] } } })).toBe(true);
    expect(peopleBlockHasContacts({ people_columns: ["phone"] })).toBe(false);
    expect(peopleBlockHasContacts(null)).toBe(false);
  });
});
