import { describe, expect, it } from "vitest";

import { archiveAccountLabel, foldText, suggestArchiveAccount } from "./archive";

const t = (key: string) => ({ "categories.templates.material": "Material", "categories.templates.donations": "Spenden und Beiträge",
  "categories.templates.member_fees": "Mitgliederbeiträge" } as Record<string, string>)[key] ?? key;
const accounts = [
  { id: "a-mat", number: "310", name: null, template_key: "material", kind: "expense" },
  { id: "a-don", number: "410", name: null, template_key: "donations", kind: "income" },
  { id: "a-fee", number: "400", name: null, template_key: "member_fees", kind: "income" },
  { id: "a-own", number: "399", name: "Lagerhaus Miete", template_key: null, kind: "expense" },
];
const cat = (category: string, income = 0, expense = 0, suggested: string | null = null) =>
  ({ category, rows: 1, income_rappen: income, expense_rappen: expense, suggested_account_id: suggested });

describe("Finanz-Archiv: Kontovorschlag (1.19 B0)", () => {
  it("faltet wie das Backend", () => {
    expect(foldText("  Beiträge / Spenden ")).toBe("beitrage spenden");
  });

  it("schlägt mit den übersetzten Kontonamen vor", () => {
    expect(suggestArchiveAccount(cat("Material", 0, 500), accounts, t)).toBe("a-mat");
    expect(suggestArchiveAccount(cat("Spenden", 1000), accounts, t)).toBe("a-don");
    expect(suggestArchiveAccount(cat("Miete Lagerhaus", 0, 100), accounts, t)).toBe("a-own");
    expect(suggestArchiveAccount(cat("310", 0, 10), accounts, t)).toBe("a-mat");
  });

  it("fällt auf den Vorschlag des Backends oder leer zurück", () => {
    expect(suggestArchiveAccount(cat("Diverses", 0, 1, "a-own"), accounts, t)).toBe("a-own");
    expect(suggestArchiveAccount(cat("Diverses"), accounts, t)).toBeNull();
    expect(suggestArchiveAccount(cat(""), accounts, t)).toBeNull();
  });

  it("beschriftet Konten mit Nummer und Namen", () => {
    expect(archiveAccountLabel(accounts[0], t)).toBe("310 Material");
    expect(archiveAccountLabel(accounts[3], t)).toBe("399 Lagerhaus Miete");
  });
});
