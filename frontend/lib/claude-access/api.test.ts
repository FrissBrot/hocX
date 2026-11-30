import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (path: string, init?: RequestInit) => fetchMock(path, init) }));
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: vi.fn() }));

import { fetchClaudeTenantUsers, searchClaudePhotos } from "@/lib/claude-access/api";

describe("fetchClaudeTenantUsers (Vertrag Abschnitt 1)", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValue({ items: [], total: 0 });
  });

  it("searches with POST and keeps the search term out of the URL", async () => {
    await fetchClaudeTenantUsers("  Anna Muster ");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [path, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/api/claude-access/tenant/users/search");
    expect(path).not.toContain("Anna");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ q: "Anna Muster", offset: 0, limit: 100 });
  });

  it("lists with GET without a search term", async () => {
    await fetchClaudeTenantUsers("   ");
    const [path, init] = fetchMock.mock.calls[0] as [string, RequestInit | undefined];
    expect(path).toBe("/api/claude-access/tenant/users?offset=0&limit=100");
    expect(path).not.toContain("q=");
    expect(init?.method ?? "GET").toBe("GET");
  });
});

describe("searchClaudePhotos", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValue([{ id: "f1", original_name: "lager.jpg", group_date: "2026-07-01" }]);
  });

  it("asks the gallery for photos only (no videos)", async () => {
    const result = await searchClaudePhotos("lager");
    const url = new URL(String(fetchMock.mock.calls[0][0]), "https://app.example.ch");
    expect(url.pathname).toBe("/api/files");
    expect(url.searchParams.get("only_images")).toBe("true");
    expect(url.searchParams.get("media_kind")).toBe("image");
    expect(result).toEqual([{ id: "f1", name: "lager.jpg", taken_at: "2026-07-01" }]);
  });
});
