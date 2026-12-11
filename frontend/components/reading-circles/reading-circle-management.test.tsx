import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.hoisted(() => vi.fn());
const showToastMock = vi.hoisted(() => vi.fn());
const confirmMock = vi.hoisted(() => vi.fn(async () => true));
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) };
});
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { ApiError } from "@/lib/api/client";
import { ReadingCircleManagement } from "./reading-circle-management";
import type { CircleRead, RoleRead } from "@/types/api";

const ROLES = [
  { id: "r-admin", name: null, system_key: "admin", permissions: [], user_count: 1, locked: true },
  { id: "r-board", name: "Vorstand", system_key: null, permissions: [], user_count: 3, locked: false },
] as unknown as RoleRead[];
const PEOPLE = [{ id: "p-1", display_name: "Anna Muster" }];
const CIRCLE: CircleRead = {
  id: "c-1",
  name: "Vorstandskreis",
  description: null,
  archived: false,
  members: [
    { kind: "role", id: "r-board", label: "Vorstand", system_key: null, lacks_read: false },
    { kind: "user", id: "p-1", label: "Anna Muster", system_key: null, lacks_read: true },
  ],
  protocol_count: 2,
  template_count: 1,
};
const ARCHIVED: CircleRead = { ...CIRCLE, id: "c-2", name: "Alter Kreis", archived: true, members: [] };

beforeEach(() => {
  browserApiFetchMock.mockReset();
  showToastMock.mockReset();
  confirmMock.mockReset();
  confirmMock.mockResolvedValue(true);
});

it("zeigt Mitglieder, Verwendung und Hinweis ohne «Sitzungen ansehen»; Archivierte erst auf Wunsch", () => {
  render(<ReadingCircleManagement initialCircles={[CIRCLE, ARCHIVED]} roles={ROLES} people={PEOPLE} />);
  expect(screen.getByText("Vorstand, Anna Muster")).toBeInTheDocument();
  expect(screen.getByText("2 Protokolle, 1 Vorlage")).toBeInTheDocument();
  expect(screen.getByText("1 Mitglied ohne «Sitzungen ansehen»")).toBeInTheDocument();
  expect(screen.queryByText("Alter Kreis")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("checkbox", { name: "Archivierte anzeigen" }));
  expect(screen.getByText("Alter Kreis")).toBeInTheDocument();
  expect(screen.getByText("Archiviert")).toBeInTheDocument();
});

it("legt einen Lesekreis über den Dialog an (Tastatur: Name fokussiert, Speichern erst mit Namen)", async () => {
  browserApiFetchMock.mockResolvedValue({ ...CIRCLE, id: "c-new", name: "Revision", members: [] });
  render(<ReadingCircleManagement initialCircles={[]} roles={ROLES} people={PEOPLE} />);
  expect(screen.getByText("Noch keine Lesekreise.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Neuer Lesekreis" }));
  const name = screen.getByRole("textbox", { name: "Name" });
  expect(document.activeElement).toBe(name);
  const create = screen.getByRole("button", { name: "Anlegen" });
  expect(create).toBeDisabled();
  fireEvent.change(name, { target: { value: "Revision" } });
  expect(create).toBeEnabled();
  fireEvent.click(create);
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles", expect.objectContaining({
    method: "POST",
    body: JSON.stringify({ name: "Revision", description: null, members: [] }),
  })));
  expect(await screen.findByText("Revision")).toBeInTheDocument();
  expect(showToastMock).toHaveBeenCalledWith("Lesekreis angelegt", "success");
});

it("bearbeiten speichert Name und Mitglieder und zeigt den Hinweis zu fehlendem Leserecht", async () => {
  browserApiFetchMock.mockResolvedValue(CIRCLE);
  render(<ReadingCircleManagement initialCircles={[CIRCLE]} roles={ROLES} people={PEOPLE} />);
  fireEvent.click(screen.getByRole("button", { name: "Vorstandskreis" }));
  expect(screen.getByText(/liest das Protokoll erst mit diesem Recht: Anna Muster/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/c-1/members", expect.objectContaining({
    method: "PUT",
    body: JSON.stringify({ members: [{ kind: "role", id: "r-board" }, { kind: "user", id: "p-1" }] }),
  })));
  expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/c-1", expect.objectContaining({ method: "PATCH" }));
});

it("bietet beim Löschen eines verwendeten Lesekreises das Archivieren an", async () => {
  browserApiFetchMock.mockImplementation(async (_path: string, init?: RequestInit) => {
    if (init?.method === "DELETE") throw new ApiError("in use", "conflict", 409, { code: "circle_in_use", message: "in use" });
    return { ...CIRCLE, archived: true };
  });
  render(<ReadingCircleManagement initialCircles={[CIRCLE]} roles={ROLES} people={PEOPLE} />);
  fireEvent.click(screen.getByRole("button", { name: "Aktionen für «Vorstandskreis»" }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Löschen" }));
  await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledWith("/api/reading-circles/c-1", expect.objectContaining({
    method: "PATCH",
    body: JSON.stringify({ archived: true }),
  })));
  expect(confirmMock).toHaveBeenCalledTimes(2);
  expect(confirmMock.mock.calls[1][0]).toMatchObject({ confirmLabel: "Archivieren" });
  expect(showToastMock).toHaveBeenCalledWith("Lesekreis archiviert", "success");
});
