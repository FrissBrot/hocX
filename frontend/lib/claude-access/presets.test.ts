import { describe, expect, it } from "vitest";

import { defaultProtocolFilter, defaultTodoFilter, emptyConfig } from "@/lib/claude-access/config";
import { applyPreset, availablePresets, initialPreset } from "@/lib/claude-access/presets";
import { remainingLabel } from "@/lib/claude-access/use-connection-status";
import { previewableConfig } from "@/lib/claude-access/use-live-preview";

describe("Zweck-Vorlagen", () => {
  it("bietet nur Vorlagen mit mindestens einem erlaubten Bereich an («Eigene Auswahl» immer)", () => {
    expect(availablePresets(["photos"]).map((preset) => preset.id)).toEqual(["report", "custom"]);
    expect(availablePresets([]).map((preset) => preset.id)).toEqual(["custom"]);
    expect(initialPreset(["protocols"])).toBe("summary");
    expect(initialPreset([])).toBe("custom");
  });

  it("setzt nur erlaubte Bereiche und behält bestehende Filter", () => {
    const start = { schema_version: 1 as const, protocols: { ...defaultProtocolFilter(), template_ids: ["t1"] }, photos: null };
    const next = applyPreset(start, "summary", ["protocols"]);
    expect(next).toEqual({ schema_version: 1, protocols: { ...defaultProtocolFilter(), template_ids: ["t1"] } });
    expect(applyPreset(emptyConfig(), "summary", ["protocols", "todos"])).toEqual({ schema_version: 1, protocols: defaultProtocolFilter(), todos: defaultTodoFilter() });
    expect(applyPreset(next, "custom", ["protocols"])).toEqual({ schema_version: 1 });
  });
});

describe("Live-Vorschau", () => {
  it("lässt Bereiche mit Eingabefehlern weg (das Backend würde sie ablehnen)", () => {
    const config = {
      schema_version: 1 as const,
      protocols: { ...defaultProtocolFilter(), date_from: "2026-05-01", date_to: "2026-01-01" },
      todos: defaultTodoFilter(),
      submissions: { assignment_ids: [], mask_names: true },
    };
    expect(previewableConfig(config)).toEqual({ schema_version: 1, todos: defaultTodoFilter() });
  });

  it("zeigt die Restzeit des Zeitfensters als m:ss", () => {
    const now = Date.parse("2026-12-02T10:00:00Z");
    expect(remainingLabel("2026-12-02T10:29:41Z", now)).toBe("29:41");
    expect(remainingLabel("2026-12-02T09:59:00Z", now)).toBeNull();
    expect(remainingLabel(null, now)).toBeNull();
  });
});
