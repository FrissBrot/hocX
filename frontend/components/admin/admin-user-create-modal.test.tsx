import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const stepUpFetchMock = vi.fn();
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: vi.fn().mockResolvedValue([]) }));

import { ToastProvider } from "@/contexts/toast-context";
import { AdminUserCreateModal } from "./admin-user-create-modal";

const TENANT = { id: "0193a1b2-0000-7000-8000-000000000001", name: "Alpha Org" };

describe("AdminUserCreateModal mit fester Organisation", () => {
  beforeEach(() => stepUpFetchMock.mockReset());

  it("zeigt die Organisation schreibgeschützt und legt über den Admin-Endpunkt mit Step-up an", async () => {
    stepUpFetchMock.mockResolvedValue({});
    const onCreated = vi.fn();
    const onClose = vi.fn();
    render(
      <ToastProvider>
        <AdminUserCreateModal open onClose={onClose} onCreated={onCreated} fixedTenant={TENANT} />
      </ToastProvider>,
    );
    const tenantInput = screen.getByDisplayValue("Alpha Org") as HTMLInputElement;
    expect(tenantInput.readOnly).toBe(true);

    const inputs = document.querySelectorAll<HTMLInputElement>(".three-col input:not([type=checkbox])");
    fireEvent.change(inputs[2], { target: { value: "Neue Person" } });
    fireEvent.click(document.querySelector<HTMLButtonElement>("[data-modal-save]")!);

    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalled());
    const [purpose, path, init] = stepUpFetchMock.mock.calls[0];
    expect(purpose).toBe("user-manage");
    expect(path).toBe("/api/admin/users");
    expect(JSON.parse(init.body)).toMatchObject({ tenant_id: TENANT.id, display_name: "Neue Person" });
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(onClose).toHaveBeenCalled();
  });
});
