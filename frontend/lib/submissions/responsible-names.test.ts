import { describe, expect, it } from "vitest";

import { responsibleNameList } from "./responsible-names";

describe("responsibleNameList (1.12.2, A-6)", () => {
  const element = {
    responsible_participant_id: "b",
    responsible_participant_ids: ["b", "a"],
    responsible_participant_names: ["Ben Beispiel", "Anna Muster"],
  };

  it("nimmt ohne Mitgliederliste die mitgelieferten Namen", () => {
    expect(responsibleNameList(element, [])).toEqual(["Ben Beispiel", "Anna Muster"]);
  });

  it("bevorzugt die Mitgliederliste und meldet Unbekannte als null", () => {
    expect(responsibleNameList(element, [{ id: "a", display_name: "Anna M." }])).toEqual(["Ben Beispiel", "Anna M."]);
    expect(responsibleNameList({ responsible_participant_id: "x", responsible_participant_ids: [], responsible_participant_names: [] }, [])).toEqual([null]);
    expect(responsibleNameList({ responsible_participant_id: null }, [])).toEqual([]);
  });
});
