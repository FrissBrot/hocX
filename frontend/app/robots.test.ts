import { headers } from "next/headers";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/headers", () => ({ headers: vi.fn() }));

// @ts-expect-error -- next.config.mjs hat keine Typdeklaration (tsconfig: allowJs false)
import nextConfig from "../next.config.mjs";
import { NOINDEX_PUBLIC_PATHS } from "@/lib/public-link-paths";

import robots from "./robots";

function requestHost(host: string) {
  const fake = { get: (name: string) => (name.toLowerCase() === "host" ? host : null) };
  vi.mocked(headers).mockResolvedValue(fake as unknown as Awaited<ReturnType<typeof headers>>);
}

type Rule = { userAgent?: string | string[]; allow?: string | string[]; disallow?: string | string[] };

async function rule(): Promise<Rule> {
  const result = await robots();
  return (Array.isArray(result.rules) ? result.rules[0] : result.rules) as Rule;
}

// Wie Google/RFC 9309: die längste passende Regel gewinnt, bei Gleichstand «Allow».
function mayFetch(rules: Rule, path: string): boolean {
  const list = (value?: string | string[]) => (value === undefined ? [] : Array.isArray(value) ? value : [value]);
  const longest = (values: string[]) => Math.max(-1, ...values.filter((prefix) => path.startsWith(prefix)).map((prefix) => prefix.length));
  return longest(list(rules.allow)) >= longest(list(rules.disallow));
}

describe("robots.txt (Datenschutz-Audit ABG-004, Security-Review N3)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.mocked(headers).mockReset();
  });

  it("App-Domain: alles gesperrt ausser den öffentlichen Link-Seiten, damit deren noindex gelesen wird", async () => {
    vi.stubEnv("TRAEFIK_WEBSITE_DOMAIN", "www.example.ch");
    requestHost("app.example.ch");

    const rules = await rule();

    expect(rules.userAgent).toBe("*");
    expect(rules.disallow).toBe("/");
    expect(rules.allow).toEqual(["/share/", "/abgabe/", "/termin", "/auslage", "/api/public/share/"]);
    for (const path of ["/share/abc123", "/abgabe/verwalten", "/termin", "/auslage", "/api/public/share/abc123/files/x/view"]) {
      expect(mayFetch(rules, path)).toBe(true);
    }
    for (const path of ["/", "/login", "/photos", "/shared-links", "/sharepoint", "/api/auth/session", "/api/public/calendar/x.ics", "/admin"]) {
      expect(mayFetch(rules, path)).toBe(false);
    }
  });

  it("jeder für Crawler geöffnete Seitenpfad trägt X-Robots-Tag noindex", async () => {
    const headerRules = (await (nextConfig as { headers: () => Promise<{ source: string; headers: { key: string; value: string }[] }[]> }).headers()).filter(
      (entry) => entry.headers.some((header) => header.key === "X-Robots-Tag" && header.value === "noindex, nofollow")
    );
    const pagePaths = NOINDEX_PUBLIC_PATHS.filter((path) => !path.startsWith("/api/"));
    expect(pagePaths).toEqual(["/share/", "/abgabe/", "/termin", "/auslage"]);
    for (const path of pagePaths) {
      expect(headerRules.map((entry) => entry.source)).toContain(path.endsWith("/") ? `${path}:path*` : path);
    }
    // /api/public/share/ beantwortet das Backend (public_share.py, NO_INDEX_HEADERS; tests/test_share_link_routes.py)
  });

  it("Website-Domain bleibt vollständig indexierbar", async () => {
    vi.stubEnv("TRAEFIK_WEBSITE_DOMAIN", "www.example.ch");
    requestHost("www.example.ch:443");

    expect(await rule()).toEqual({ userAgent: "*", allow: "/" });
  });

  it("ohne Website-Domain gilt die Sperre mit Ausnahmen", async () => {
    vi.stubEnv("TRAEFIK_WEBSITE_DOMAIN", "");
    requestHost("app.example.ch");

    expect((await rule()).disallow).toBe("/");
  });
});
