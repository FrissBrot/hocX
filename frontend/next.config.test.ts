import { describe, expect, it } from "vitest";

// @ts-expect-error -- next.config.mjs hat keine Typdeklaration (tsconfig: allowJs false)
import nextConfig from "./next.config.mjs";

type HeaderRule = { source: string; headers: { key: string; value: string }[] };

async function loadRules(): Promise<HeaderRule[]> {
  return (nextConfig as { headers: () => Promise<HeaderRule[]> }).headers();
}

// Wie Next.js: alle passenden Regeln in Reihenfolge, spätere überschreiben gleichnamige Header.
// Es kommen nur die zwei Muster vor, die next.config.mjs verwendet.
function matches(source: string, path: string): boolean {
  if (source === "/(.*)") return true;
  const prefix = source.replace(/\/:path\*$/, "");
  return path === prefix || path.startsWith(`${prefix}/`);
}

async function headersFor(path: string): Promise<Record<string, string>> {
  const rules = await loadRules();
  const result: Record<string, string> = {};
  for (const rule of rules) {
    if (!matches(rule.source, path)) continue;
    for (const header of rule.headers) result[header.key.toLowerCase()] = header.value;
  }
  return result;
}

describe("next.config headers (Datenschutz-Audit ABG-004)", () => {
  it.each(["/share/abc123", "/share/abc123/irgendwas", "/abgabe/verwalten", "/termin"])(
    "öffentliche Token-Seite %s: noindex und kein Referrer",
    async (path) => {
      const headers = await headersFor(path);
      expect(headers["x-robots-tag"]).toBe("noindex, nofollow");
      expect(headers["referrer-policy"]).toBe("no-referrer");
      // Die allgemeinen Sicherheitsheader bleiben erhalten
      expect(headers["x-frame-options"]).toBe("DENY");
      expect(headers["x-content-type-options"]).toBe("nosniff");
    }
  );

  it.each(["/auth/set-password", "/auth/bridge"])("kontobezogene Seite %s: noindex", async (path) => {
    expect((await headersFor(path))["x-robots-tag"]).toBe("noindex, nofollow");
  });

  it.each(["/", "/login", "/photos", "/website", "/shared-links", "/sharepoint"])(
    "%s bleibt ohne X-Robots-Tag (Website-Domain soll indexierbar bleiben)",
    async (path) => {
      const headers = await headersFor(path);
      expect(headers["x-robots-tag"]).toBeUndefined();
      expect(headers["referrer-policy"]).toBe("strict-origin-when-cross-origin");
    }
  );
});
