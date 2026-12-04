import { describe, expect, it } from "vitest";

import { fineAccounts } from "./fine-accounts";

describe("fineAccounts", () => {
  it("lässt Fremdwährungskonten für Bussen weg", () => {
    const accounts = [{ id: "chf", is_foreign_currency: false }, { id: "eur", is_foreign_currency: true }, { id: "alt" }];
    expect(fineAccounts(accounts).map((account) => account.id)).toEqual(["chf", "alt"]);
  });
});
