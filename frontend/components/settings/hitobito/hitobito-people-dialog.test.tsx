// Verknüpfte/nicht übernommene hitobito-Personen (1.12): Aufheben mit Rückfrage, wieder verknüpfen
// mit dem bisherigen Mitglied, neu zuordnen.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, confirm } = vi.hoisted(() => ({ apiFetch: vi.fn(), confirm: vi.fn() }));
vi.mock("@/lib/api/client", () => {
  class ApiError extends Error {
    constructor(message: string, public readonly kind: string, public readonly status?: number, public readonly detail?: unknown) {
      super(message);
    }
  }
  return { browserApiFetch: apiFetch, ApiError };
});
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

import type { ExternalConnection } from "../external-sources-shared";
import { HitobitoPeopleDialog } from "./hitobito-people-dialog";

const CONNECTION = {
  id: "c1", provider: "hitobito", display_name: "Jungwacht Muster", status: "active", auth_mode: "token", instance_host: "db.jubla.ch",
  sources: [], people: { instance: "jubla", linked: 1, ignored: 1, pending: 0, conflicts: 0 },
} as unknown as ExternalConnection;
const LINKED = { items: [{ id: "l1", state: "linked", external_id: "2", person: { id: "p2", display_name: "Tim Berger", has_login: false }, url: "https://db.jubla.ch/people/2", updated_at: "2026-12-01T10:00:00Z" }], total: 1 };
const IGNORED = { items: [{ id: "l3", state: "ignored", external_id: "3", person: { id: "p3", display_name: "Pia Keller", has_login: true }, url: "https://db.jubla.ch/people/3", updated_at: "2026-12-01T10:00:00Z" }], total: 1 };

beforeEach(() => {
  apiFetch.mockReset();
  confirm.mockReset();
  apiFetch.mockImplementation(async (path: string) => {
    if (path.includes("state=linked")) return LINKED;
    if (path.includes("state=ignored")) return IGNORED;
    if (path.startsWith("/api/participants")) return [{ id: "p3", display_name: "Pia Keller" }];
    return { result: "ok", connection: CONNECTION };
  });
});

describe("HitobitoPeopleDialog", () => {
  it("hebt eine Verknüpfung erst nach der Rückfrage auf", async () => {
    confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    render(<HitobitoPeopleDialog connection={CONNECTION} onClose={() => undefined} onChanged={() => undefined} />);
    const button = await screen.findByRole("button", { name: "Verknüpfung von Tim Berger aufheben" });
    expect(screen.getByRole("link", { name: /jubla.db-Nr. 2/ })).toHaveAttribute("href", "https://db.jubla.ch/people/2");
    fireEvent.click(button);
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(apiFetch).not.toHaveBeenCalledWith(expect.stringContaining("/unlink"), expect.anything());
    fireEvent.click(button);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith("/api/integrations/hitobito/connections/c1/people/l1/unlink", expect.objectContaining({ method: "POST" })));
    expect(confirm.mock.calls[0][0].message).toContain("Tim Berger");
  });

  it("verknüpft eine ignorierte Person wieder mit dem bisherigen Mitglied oder ordnet sie neu zu", async () => {
    render(<HitobitoPeopleDialog connection={CONNECTION} onClose={() => undefined} onChanged={() => undefined} />);
    await screen.findByRole("button", { name: /Verknüpfung von Tim Berger aufheben/ });
    // Ansichtsumschalter ist eine Radiogruppe (Pfeiltasten)
    const linked = screen.getByRole("radio", { name: /Verknüpft/ });
    fireEvent.keyDown(linked, { key: "ArrowRight" });
    const relink = await screen.findByRole("button", { name: "Wieder verknüpfen" });
    await waitFor(() => expect(relink).toBeEnabled());
    fireEvent.click(relink);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith(
      "/api/integrations/hitobito/connections/c1/people/l3/relink",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ action: "link", participant_id: "p3" }) }),
    ));
    fireEvent.click(await screen.findByRole("button", { name: "Neu zuordnen" }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledWith(
      "/api/integrations/hitobito/connections/c1/people/l3/relink",
      expect.objectContaining({ body: JSON.stringify({ action: "reevaluate" }) }),
    ));
  });

  it("Ladefehler: Fehler an Stelle der Liste mit «Erneut laden», kein doppeltes «Wird geladen …» (1.12.2)", async () => {
    apiFetch.mockImplementationOnce(async () => { throw new Error("Server nicht erreichbar"); });
    render(<HitobitoPeopleDialog connection={CONNECTION} onClose={() => undefined} onChanged={() => undefined} />);
    const retry = await screen.findByRole("button", { name: "Erneut laden" });
    fireEvent.click(retry);
    expect(await screen.findByRole("button", { name: "Verknüpfung von Tim Berger aufheben" })).toBeInTheDocument();
  });
});
