import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const stepUpFetchMock = vi.fn();
let failWith: string | null = null;
vi.mock("@/lib/admin-step-up", () => ({
  stepUpFetch: async (...args: unknown[]) => {
    if (failWith) throw new Error(failWith);
    return stepUpFetchMock(...args);
  },
}));

vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));

import { AdminUserRemovalModal } from "./admin-user-removal-modal";

const TARGET = { id: "0193a1b2-0000-7000-8000-000000000009", displayName: "Anna Muster", email: "anna@example.org", tenantName: "Alpha Org" };

function setup() {
  const onDone = vi.fn();
  const onClose = vi.fn();
  render(
    <AdminUserRemovalModal target={TARGET} onClose={onClose} onDone={onDone} />,
  );
  return { onDone, onClose };
}

describe("AdminUserRemovalModal", () => {
  beforeEach(() => {
    stepUpFetchMock.mockReset();
    failWith = null;
  });

  it("zeigt Name, E-Mail und Organisation und entfernt den Login ohne Namenseingabe", async () => {
    stepUpFetchMock.mockResolvedValue(undefined);
    const { onDone } = setup();
    expect(screen.getByText(/anna@example\.org/)).toBeTruthy();
    expect(screen.getByText(/Alpha Org/)).toBeTruthy();
    fireEvent.click(document.querySelector<HTMLButtonElement>("button[type=submit]")!);
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("user-manage", `/api/admin/users/${TARGET.id}/remove-login`, { method: "POST" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
  });

  it("Anonymisierung verlangt den getippten Namen", async () => {
    stepUpFetchMock.mockResolvedValue(undefined);
    setup();
    fireEvent.click(document.querySelectorAll<HTMLInputElement>("input[type=radio]")[1]);
    const save = document.querySelector<HTMLButtonElement>("button[type=submit]")!;
    expect(save.disabled).toBe(true);
    fireEvent.change(document.querySelector<HTMLInputElement>("input:not([type=radio])")!, { target: { value: "Anna Muster" } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(stepUpFetchMock).toHaveBeenCalledWith("user-manage", `/api/admin/users/${TARGET.id}/erase`, { method: "POST" }));
  });

  it("zeigt den Fehler (z. B. letzter Administrator) im Dialog", async () => {
    failWith = "Der letzte Administrator eines Mandanten kann nicht entfernt oder herabgestuft werden";
    const { onDone } = setup();
    fireEvent.click(document.querySelector<HTMLButtonElement>("button[type=submit]")!);
    expect((await screen.findByRole("alert")).textContent).toContain("letzte Administrator");
    expect(onDone).not.toHaveBeenCalled();
  });
});
