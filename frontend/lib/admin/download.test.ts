import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { adminDownload } from "./download";

describe("adminDownload", () => {
  const click = vi.fn();
  let anchor: { href: string; download: string; click: () => void };

  beforeEach(() => {
    click.mockReset();
    anchor = { href: "", download: "", click };
    vi.spyOn(document, "createElement").mockReturnValue(anchor as unknown as HTMLElement);
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("lädt mit Sitzungs-Cookie und nimmt den Dateinamen aus Content-Disposition", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response("a;b\r\n", { status: 200, headers: { "content-disposition": 'attachment; filename="hocx-cashflow-2026.csv"' } }),
    );
    vi.stubGlobal("fetch", fetchMock);
    await adminDownload("/api/admin/cashflow/export?year=2026", "fallback.csv");
    expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/api/admin/cashflow/export?year=2026"), { credentials: "include" });
    expect(anchor.download).toBe("hocx-cashflow-2026.csv");
    expect(click).toHaveBeenCalledTimes(1);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:x");
  });

  it("nimmt ohne Header den Rückfallnamen", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("x", { status: 200 })));
    await adminDownload("/api/admin/tenant-list/export", "hocx-mandanten.csv");
    expect(anchor.download).toBe("hocx-mandanten.csv");
  });

  it("meldet die Backend-Meldung und lädt nichts herunter (z. B. 403 für support)", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Nur für Owner" }), { status: 403 })));
    await expect(adminDownload("/api/admin/tenant-list/export", "x.csv")).rejects.toMatchObject({ message: "Nur für Owner", status: 403 });
    expect(click).not.toHaveBeenCalled();
  });
});
