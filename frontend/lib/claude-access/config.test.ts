import { describe, expect, it } from "vitest";

import {
  canAddConnection,
  clampConfig,
  configAreas,
  areaHasRelease,
  configProblems,
  defaultTodoFilter,
  defaultEventFilter,
  defaultFileFilter,
  defaultExpiry,
  defaultPhotoFilter,
  defaultProtocolFilter,
  expiryChoices,
  isSafeConsentRedirect,
  needsPrepare,
  summaryFromConfig,
  toggleArea,
} from "@/lib/claude-access/config";
import type { ClaudeConnection } from "@/lib/claude-access/types";

function connection(overrides: Partial<ClaudeConnection> = {}): ClaudeConnection {
  return {
    id: "c1",
    name: "Vorstand",
    status: "active",
    effective_status: "active",
    restriction_reasons: [],
    summary: { areas: ["protocols"] },
    config: { schema_version: 1, protocols: defaultProtocolFilter() },
    created_at: "2026-11-01T10:00:00Z",
    pending_until: null,
    authorized_at: null,
    expires_at: null,
    last_used_at: null,
    revoked_at: null,
    revoke_reason: null,
    client_host: null,
    ...overrides,
  };
}

describe("claude-access config", () => {
  it("masks names by default and never offers drafts", () => {
    expect(defaultProtocolFilter()).toEqual({ template_ids: [], all_templates: false, date_from: null, date_to: null, mask_names: true });
    expect(defaultPhotoFilter().allow_originals).toBe(false);
  });

  it("toggles areas with default filters", () => {
    const on = toggleArea({ schema_version: 1 }, "photos", true);
    expect(configAreas(on)).toEqual(["photos"]);
    expect(configAreas(toggleArea(on, "photos", false))).toEqual([]);
  });

  it("clamps a connection to the organisation's limits", () => {
    const clamped = clampConfig(
      { schema_version: 1, protocols: { ...defaultProtocolFilter(), mask_names: false }, photos: { ...defaultPhotoFilter(), allow_originals: true } },
      { areas_allowed: ["protocols"], allow_photo_originals: false, force_name_masking: true },
    );
    expect(clamped.photos).toBeUndefined();
    expect(clamped.protocols?.mask_names).toBe(true);
  });

  it("reports empty areas and inverted date ranges", () => {
    expect(configProblems({ schema_version: 1 })).toEqual(["no_area"]);
    const config = { schema_version: 1 as const, protocols: { ...defaultProtocolFilter(), all_templates: true, date_from: "2026-05-01", date_to: "2026-01-01" } };
    expect(configProblems(config)).toEqual(["protocols_range"]);
  });

  it("offers expiry choices up to the organisation's limit with 90 days as default", () => {
    expect(expiryChoices(365)).toEqual([30, 90, 180, 365]);
    expect(expiryChoices(60)).toEqual([30, 60]);
    expect(defaultExpiry(365)).toBe(90);
    expect(defaultExpiry(60)).toBe(60);
  });

  it("counts pending and active connections against the maximum of three", () => {
    const list = [connection(), connection({ id: "c2", status: "pending" }), connection({ id: "c3", status: "revoked" })];
    expect(canAddConnection(list, 3)).toBe(true);
    expect(canAddConnection([...list, connection({ id: "c4" })], 3)).toBe(false);
  });

  it("offers «connect again» after the window expired or after a password change", () => {
    expect(needsPrepare(connection({ effective_status: "pending_expired" }))).toBe(true);
    expect(needsPrepare(connection({ effective_status: "limited", restriction_reasons: ["session_revoked"] }))).toBe(true);
    expect(needsPrepare(connection())).toBe(false);
  });

  it("only posts back over https to exactly the connector host", () => {
    expect(isSafeConsentRedirect("https://connect.example.ch/oauth/authorize/complete", "connect.example.ch")).toBe(true);
    expect(isSafeConsentRedirect("https://CONNECT.example.ch/oauth/authorize/complete", "connect.example.ch")).toBe(true);
    // Der Redirect-Host des Clients ist kein zulässiges Ziel mehr: dorthin leitet erst der Connector
    expect(isSafeConsentRedirect("https://claude.ai/api/mcp/auth_callback", "connect.example.ch")).toBe(false);
    expect(isSafeConsentRedirect("https://evil.example/x", "connect.example.ch")).toBe(false);
    expect(isSafeConsentRedirect("https://connect.example.ch.evil.example/x", "connect.example.ch")).toBe(false);
    expect(isSafeConsentRedirect("https://user@connect.example.ch/x", "connect.example.ch")).toBe(false);
    expect(isSafeConsentRedirect("http://connect.example.ch/oauth/authorize/complete", "connect.example.ch")).toBe(false);
    expect(isSafeConsentRedirect("javascript:alert(1)", "connect.example.ch")).toBe(false);
    // Ohne bekannten Connector-Host nie weiterleiten
    expect(isSafeConsentRedirect("https://connect.example.ch/oauth/authorize/complete", null)).toBe(false);
    expect(isSafeConsentRedirect("https://connect.example.ch/oauth/authorize/complete", "")).toBe(false);
  });

  it("summarises a configuration without object IDs", () => {
    const summary = summaryFromConfig(
      { schema_version: 1, photos: { ...defaultPhotoFilter(), album_ids: ["a1"], file_ids: ["f1", "f2"] } },
      { templates: [], albums: [{ id: "a1", name: "Sommerlager", photo_count: 3 }] },
    );
    expect(summary).toEqual({
      areas: ["photos"],
      photos: { albums: ["Sommerlager"], all_photos: false, selected_photo_count: 2, sources: [], tags_any: [], date_from: null, date_to: null, allow_originals: false, exclude_cloud_imports: true },
    });
    expect(JSON.stringify(summary)).not.toContain("f1");
  });
});

describe("1.11: Standard «nichts»", () => {
  it("verlangt je Bereich eine ausdrückliche Freigabe; Quelle, Tags und Zeitraum allein genügen nicht", () => {
    const narrowOnly = {
      schema_version: 1 as const,
      protocols: { ...defaultProtocolFilter(), date_from: "2026-01-01" },
      photos: { ...defaultPhotoFilter(), sources: ["gallery_upload"], tags_any: ["Lager"] },
      files: { ...defaultFileFilter(), sources: ["submission_upload"] },
      events: { ...defaultEventFilter(), date_from: "2026-01-01", date_to: "2026-12-31" },
      todos: { ...defaultTodoFilter(), only_open: true },
    };
    expect(configProblems(narrowOnly)).toEqual(["protocols_no_release", "photos_no_release", "todos_no_release", "events_no_release", "files_no_release"]);
    for (const area of ["protocols", "photos", "todos", "events", "files"] as const) expect(areaHasRelease(narrowOnly, area)).toBe(false);
    const released = {
      schema_version: 1 as const,
      protocols: { ...defaultProtocolFilter(), template_ids: ["t1"] },
      photos: { ...defaultPhotoFilter(), all_photos: true },
      files: { ...defaultFileFilter(), file_ids: ["d1"] },
      events: { ...defaultEventFilter(), tags_any: ["Lager"] },
      todos: { ...defaultTodoFilter(), all_todos: true },
    };
    expect(configProblems(released)).toEqual([]);
  });
});

describe("Bereiche von 1.10", () => {
  it("schaltet neue Bereiche mit Standardfiltern ein und prüft Abgaben", () => {
    let config = toggleArea({ schema_version: 1 }, "todos", true);
    config = toggleArea(config, "submissions", true);
    expect(config.todos).toEqual({ only_mine: false, only_open: true, tags_any: [], all_todos: false, mask_names: true });
    expect(configAreas(config)).toEqual(["submissions", "todos"]);
    expect(configProblems(config)).toEqual(["submissions_none", "todos_no_release"]);
    config = { ...config, submissions: { assignment_ids: ["a1"], mask_names: true }, todos: { ...config.todos!, only_mine: true } };
    expect(configProblems(config)).toEqual([]);
    const summary = summaryFromConfig(config, { templates: [], albums: [], assignments: [{ id: "a1", name: "Lagerberichte" }] });
    expect(summary.submissions).toEqual({ assignments: ["Lagerberichte"], mask_names: true });
  });

  it("kürzt auf die Obergrenze und erzwingt die Maskierung in allen Bereichen", () => {
    const config = {
      schema_version: 1 as const,
      todos: { only_mine: false, only_open: true, tags_any: [], mask_names: false },
      events: { date_from: null, date_to: null, tags_any: [], mask_names: false },
    };
    const clamped = clampConfig(config, { areas_allowed: ["todos"], allow_photo_originals: false, force_name_masking: true });
    expect(clamped.events).toBeUndefined();
    expect(clamped.todos?.mask_names).toBe(true);
  });
});
