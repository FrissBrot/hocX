import { describe, expect, it } from "vitest";

import { roadmapVisible, type RoadmapData } from "./roadmap";

const draft = { published: false } as RoadmapData;

describe("roadmapVisible", () => {
  it("zeigt einen Entwurf nur auf Entwicklung und Test (fail-closed)", () => {
    expect(roadmapVisible(draft, "development")).toBe(true);
    expect(roadmapVisible(draft, "test")).toBe(true);
    for (const environment of ["production", "", "staging", "e2e"]) expect(roadmapVisible(draft, environment)).toBe(false);
  });

  it("zeigt die freigegebene Roadmap überall", () => {
    expect(roadmapVisible({ ...draft, published: true }, "production")).toBe(true);
  });
});
