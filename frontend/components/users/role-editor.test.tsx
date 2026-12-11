import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { RoleEditor, formFromRole } from "./role-editor";
import { FinesProvider } from "@/lib/fines";
import { PERMISSION_KEYS } from "@/lib/permissions.generated";
import type { RoleRead, SessionInfo } from "@/types/api";

const ALL = [...PERMISSION_KEYS];

// Eigene Rolle mit Bussen-Recht (fines.manage impliziert finances.read)
const role = {
  id: "role-cash", name: "Kasse", system_key: null, description: null,
  permissions: ["meetings.read", "finances.read", "fines.manage"], scopes: {}, user_count: 1, locked: false,
} as RoleRead;

function sessionWith(features: string[]) {
  return { current_tenant: { enabled_features: features, read_only_features: [] } } as unknown as Pick<SessionInfo, "current_tenant">;
}

function renderEditor(features: string[]) {
  return render(
    <FinesProvider session={sessionWith(features)}>
      <RoleEditor initial={formFromRole(role, true)} actorPermissions={ALL} enabledFeatures={features} onSaved={vi.fn()} onCancel={vi.fn()} />
    </FinesProvider>,
  );
}

describe("RoleEditor – Bussen ein-/ausschaltbar (1.15)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    browserApiFetchMock.mockResolvedValue({ ...role });
  });

  it("zeigt «Bussen verwalten» mit eingeschaltetem Bussen-System", () => {
    renderEditor(["finance", "fines"]);
    expect(screen.getByRole("checkbox", { name: /^Bussen verwalten/ })).toBeTruthy();
  });

  it("blendet das Bussen-Recht aus, verliert es beim Speichern aber nicht", async () => {
    renderEditor(["finance"]);
    expect(screen.queryByRole("checkbox", { name: /^Bussen verwalten/ })).toBeNull();
    // Kein Verweis auf das ausgeblendete Recht als Quelle von «Kassenbuch ansehen»
    expect(screen.queryByText(/Ergibt sich aus: Bussen verwalten/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await vi.waitFor(() => expect(browserApiFetchMock).toHaveBeenCalled());
    const [path, init] = browserApiFetchMock.mock.calls[0] as [string, { method: string; body: string }];
    expect(path).toBe("/api/roles/role-cash");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body).permissions).toContain("fines.manage");
  });
});
