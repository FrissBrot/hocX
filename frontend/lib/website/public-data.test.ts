import { afterEach, describe, expect, it, vi } from "vitest";

const fetchMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ backendFetch: fetchMock }));

import { clearWebsitePublicData, PUBLIC_DATA_TTL_MS, websiteCustomers } from "./public-data";

afterEach(() => {
  clearWebsitePublicData();
  fetchMock.mockReset();
  vi.useRealTimers();
});

describe("website public data", () => {
  it("fragt das Backend höchstens einmal je Minute ab und speichert keine Fehlschläge", async () => {
    vi.useFakeTimers();
    fetchMock.mockResolvedValueOnce(null).mockResolvedValue([{ name: "Verein", logo: null }]);
    expect(await websiteCustomers()).toBeNull();
    expect(await websiteCustomers()).toEqual([{ name: "Verein", logo: null }]);
    await websiteCustomers();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(PUBLIC_DATA_TTL_MS + 1);
    await websiteCustomers();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});
