import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ApiError: (await importOriginal<typeof import("@/lib/api/client")>()).ApiError,
  browserApiFetch: (path: string) => api(path),
}));

import { ApiError } from "@/lib/api/client";
import { loadPostingAccounts } from "./posting-accounts";

beforeEach(() => vi.clearAllMocks());

const category = { id: "c1", kind: "income", number: "410", name: null, template_key: "member_fees", is_system: false, is_archived: false, usage_count: 0 };

it("nimmt mit Buchhaltung den Kontenplan", async () => {
  api.mockResolvedValue({ accounts: [{ id: "a1", kind: "income" }] });
  expect(await loadPostingAccounts((p) => `${p}?book=b`)).toEqual([{ id: "a1", kind: "income" }]);
  expect(api).toHaveBeenCalledWith("/api/finance/ledger-accounts?book=b");
});

it("fällt ohne Buchhaltung (403) auf die Kategorien des Buchs zurück", async () => {
  api.mockImplementation(async (path: string) => {
    if (path.startsWith("/api/finance/ledger-accounts")) throw new ApiError("forbidden", "auth", 403);
    return [category];
  });
  const accounts = await loadPostingAccounts((p) => `${p}?book=b`);
  expect(api).toHaveBeenLastCalledWith("/api/finance/categories?book=b");
  expect(accounts).toEqual([expect.objectContaining({ id: "c1", kind: "income", template_key: "member_fees", is_group: false, is_money_account: false })]);
});

it("zeigt andere Fehler statt einer leeren Liste", async () => {
  api.mockRejectedValue(new ApiError("down", "backend", 500));
  await expect(loadPostingAccounts()).rejects.toBeInstanceOf(ApiError);
});
