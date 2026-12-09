import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EffectivePermissions, RoleChecklist, ROLE_LIST_FROM } from "./role-fields";
import type { RoleRead } from "@/types/api";

function role(index: number, patch: Partial<RoleRead> = {}): RoleRead {
  return {
    id: `r${index}`,
    name: `Rolle ${index}`,
    system_key: null,
    description: null,
    permissions: ["meetings.read"],
    scopes: {},
    locked: false,
    user_count: index,
    require_mfa: false,
    ...patch,
  } as RoleRead;
}

const ALL = ["meetings.read", "finances.read", "settings.manage"];

describe("RoleChecklist", () => {
  it("zeigt wenige Rollen als Kacheln mit Rechtezahl, Schloss und «neu»", () => {
    const roles = [role(1), role(2, { permissions: ["finances.manage"] })];
    const onChange = vi.fn();
    render(<RoleChecklist roles={roles} value={["r1"]} savedValue={[]} onChange={onChange} actorPermissions={["meetings.read"]} />);

    expect(screen.getByText("neu")).toBeTruthy();
    expect(screen.getAllByText("1 Berechtigung").length).toBe(2);
    const locked = screen.getByRole("checkbox", { name: /Rolle 2/ }) as HTMLInputElement;
    expect(locked.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: /Rolle 1/ }));
    expect(onChange).toHaveBeenCalledWith([]);
  });

  it("zeigt die MFA-Pflicht als Hinweis, sobald eine gewählte Rolle sie verlangt", () => {
    const roles = [role(1, { permissions: ["settings.manage"] }), role(2)];
    render(<RoleChecklist roles={roles} value={["r1"]} onChange={() => undefined} actorPermissions={ALL} />);
    expect(screen.getByRole("alert").textContent).toContain("MFA");
  });

  it("zeigt ab ROLE_LIST_FROM Rollen die gewählten als Liste, klappt Rechte auf und fügt per Suche hinzu", () => {
    const roles = Array.from({ length: ROLE_LIST_FROM }, (_, index) => role(index + 1, index === 2 ? { name: "Fotoverantwortung", permissions: ["finances.read"] } : {}));
    const onChange = vi.fn();
    const onEditRole = vi.fn();
    render(<RoleChecklist roles={roles} value={["r1"]} onChange={onChange} actorPermissions={ALL} onEditRole={onEditRole} />);

    expect(screen.queryAllByRole("checkbox").length).toBe(0);
    const toggle = screen.getByRole("button", { name: "Rolle 1" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Sitzungen ansehen")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Rolle «Rolle 1» bearbeiten" }));
    expect(onEditRole).toHaveBeenCalledWith(roles[0]);

    fireEvent.click(screen.getByRole("button", { name: /Rolle hinzufügen/ }));
    const panel = screen.getByRole("dialog", { name: "Rolle hinzufügen" });
    fireEvent.change(within(panel).getByPlaceholderText("Rolle suchen …"), { target: { value: "foto" } });
    fireEvent.click(within(panel).getByRole("button", { name: /Fotoverantwortung/ }));
    expect(onChange).toHaveBeenCalledWith(["r1", "r3"]);
  });
});

describe("EffectivePermissions", () => {
  it("gruppiert nach Bereich mit Zähler und nennt die Rollen, aus denen ein Recht stammt", () => {
    const roles = [role(1, { name: "Leser" }), role(2, { name: "Kassier", permissions: ["meetings.read", "finances.read"] })];
    render(<EffectivePermissions roles={roles} roleIds={["r1", "r2"]} enabledFeatures={["finance"]} />);
    expect(screen.getByText("Leser, Kassier")).toBeTruthy();
    expect(screen.getByText("Kassier")).toBeTruthy();
  });
});
