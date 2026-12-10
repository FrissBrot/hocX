import { describe, expect, it } from "vitest";

import { bindingOptions, filterBindingOptions, nextTrigger } from "./binding-options";

// Datenfeld per «{» (Studio P3): wann die Suche öffnet/schliesst und was sie findet
describe("nextTrigger", () => {
  it("opens on a typed brace and follows the query", () => {
    const opened = nextTrigger("Hallo ", "Hallo {", 7, null);
    expect(opened).toEqual({ start: 6, query: "" });
    expect(nextTrigger("Hallo {", "Hallo {dat", 10, opened)).toEqual({ start: 6, query: "dat" });
  });

  it("closes on a line break, a closing brace, a deleted brace or a caret before it", () => {
    const open = { start: 0, query: "" };
    expect(nextTrigger("{", "{a\n", 3, open)).toBeNull();
    expect(nextTrigger("{", "{a}", 3, open)).toBeNull();
    expect(nextTrigger("{a", "a", 1, { start: 0, query: "a" })).toBeNull();
    expect(nextTrigger("{", "{", 0, open)).toBeNull();
  });

  it("does not open for text that only contains an old brace", () => {
    expect(nextTrigger("{alt", "{alte", 5, null)).toBeNull();
  });
});

describe("bindingOptions", () => {
  const t = Object.assign((key: string) => key, { has: () => true });
  const catalog = {
    document_types: [{ key: "custom", category: "general", needs_protocol: false, formats: [] }],
    bindings: [
      { path: "organization.name", type: "text", group: "organization", access: "reader", needs_protocol: false, item_fields: [] },
      { path: "finance.balance", type: "amount", group: "finance", access: "finance", needs_protocol: false, item_fields: [] },
      { path: "organization.logo", type: "image", group: "organization", access: "reader", needs_protocol: false, item_fields: [] },
    ],
  } as never;

  it("lists text-like fields, marks missing rights and searches group, label and path", () => {
    const options = bindingOptions(t, catalog, { finance_data: false, personal_data: true }, "custom", null);
    expect(options.map((item) => item.path)).toEqual(["organization.name", "finance.balance"]);
    expect(options.find((item) => item.path === "finance.balance")).toMatchObject({ restricted: true, access: "finance" });
    expect(filterBindingOptions(options, "balance").map((item) => item.path)).toEqual(["finance.balance"]);
    expect(filterBindingOptions(options, "ORGANIZATION name").map((item) => item.path)).toEqual(["organization.name"]);
  });
});
