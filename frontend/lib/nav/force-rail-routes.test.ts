import { describe, expect, it } from "vitest";

import { isForceNavRailPath } from "@/lib/nav/force-rail-routes";

describe("force-rail-routes", () => {
  it("forces the rail only in the stand-alone Document Studio", () => {
    expect(isForceNavRailPath("/documents/templates/abc-123")).toBe(true);
    expect(isForceNavRailPath("/documents/templates/abc-123/")).toBe(true);
    expect(isForceNavRailPath("/documents")).toBe(false);
    expect(isForceNavRailPath("/documents/templates")).toBe(false);
    expect(isForceNavRailPath("/templates/abc-123")).toBe(false);
  });
});
