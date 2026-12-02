import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({ getAll: () => [] })),
  headers: vi.fn(async () => new Headers({ host: "admin.example.ch", "x-hocx-admin-gate": "gate" }))
}));
vi.mock("next/navigation", () => ({
  redirect: vi.fn(() => {
    throw new Error("NEXT_REDIRECT");
  })
}));
// cache() aus react hält das Ergebnis je Request - im Test jedes Mal neu abfragen
vi.mock("react", async (original) => ({ ...(await original<typeof import("react")>()), cache: <T,>(fn: T) => fn }));

import { ADMIN_SESSION_REJECTED_DIGEST } from "@/lib/admin-gate";

import { requireAdminSession } from "./admin-server";

describe("requireAdminSession (1.10.2)", () => {
  afterEach(() => vi.restoreAllMocks());

  it("Backend lehnt ab (z. B. 404 vom Admin-Gate): eigener digest statt «Verbindung unterbrochen»", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response('{"detail":"Not Found"}', { status: 404 }));
    await expect(requireAdminSession()).rejects.toMatchObject({ digest: ADMIN_SESSION_REJECTED_DIGEST });
    expect(vi.mocked(headers)).toHaveBeenCalled();
  });

  it("Backend nicht erreichbar: gewöhnlicher Fehler ohne eigenen digest", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fetch failed"));
    const error = await requireAdminSession().catch((err: Error & { digest?: string }) => err);
    expect(error).toBeInstanceOf(Error);
    expect((error as { digest?: string }).digest).toBeUndefined();
  });

  it("nicht angemeldet: Weiterleitung zur Anmeldung", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response('{"authenticated":false}', { status: 200 }));
    await expect(requireAdminSession()).rejects.toThrow("NEXT_REDIRECT");
    expect(vi.mocked(redirect)).toHaveBeenCalledWith("/admin/login");
  });
});
