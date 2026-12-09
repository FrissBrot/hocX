import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));

import { ApiError } from "@/lib/api/client";
import { AccessPreviewModal } from "./access-preview-modal";
import type { AccessPreview } from "@/types/api";

const ROLE = { id: "r1", name: "Prüfer", system_key: null };

const PREVIEW: AccessPreview = {
  user_id: "u1",
  display_name: "Prüfer Paula",
  is_active: true,
  login_enabled: true,
  roles: [ROLE],
  permissions: [
    { key: "meetings.read", scope: null, feature_access: "full", effective: true, granted_by: [ROLE] },
    { key: "submissions.read", scope: "assigned", feature_access: "full", effective: true, granted_by: [ROLE] },
    { key: "submissions.review", scope: "assigned", feature_access: "full", effective: true, granted_by: [ROLE] },
  ],
  enabled_features: ["abgabebox"],
  read_only_features: [],
  mfa_required: true,
  mfa_active: false,
  submissions: { scope: "assigned", visible_count: 1, assigned: [{ id: "a1", title: "Berichte" }] },
};

describe("AccessPreviewModal («Ansehen als …», Phase 7)", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
  });

  it("lädt nur die Vorschau-Route und zeigt Menüpunkte, Reichweite, MFA und Abgaben", async () => {
    browserApiFetchMock.mockResolvedValue(PREVIEW);
    render(<AccessPreviewModal open onClose={() => undefined} userId="u1" name="Prüfer Paula" />);

    expect(await screen.findByText("Berichte")).toBeTruthy();
    expect(browserApiFetchMock).toHaveBeenCalledTimes(1);
    expect(browserApiFetchMock.mock.calls[0]).toEqual(["/api/users/u1/access-preview"]);
    // Navigation aus buildNav: Abgaben (submissions.read) und Kalender (meetings.read)
    expect(screen.getByText("Kalender")).toBeTruthy();
    expect(screen.getAllByText("Nur zugewiesene").length).toBe(3);
    expect(screen.getByText("Pflicht · nicht eingerichtet")).toBeTruthy();
    expect(screen.getByText("Zweiter Faktor fehlt: Für dieses Konto ist ein zweiter Faktor Pflicht, aber noch keiner eingerichtet.")).toBeTruthy();
    expect(screen.getByText("Freigeschaltet")).toBeTruthy();
    expect(screen.getByText("Nur zugewiesene Abgabe-Aufträge: 1")).toBeTruthy();
    // Keine Finanzen ohne Recht
    expect(screen.queryByText("Kassenbuch ansehen")).toBeNull();
  });

  it("zeigt je Recht die Rolle, den Zähler je Bereich und blendet Fehlendes durchgestrichen ein", async () => {
    browserApiFetchMock.mockResolvedValue(PREVIEW);
    render(<AccessPreviewModal open onClose={() => undefined} userId="u1" name="Prüfer Paula" />);

    await screen.findByText("Berichte");
    expect(screen.getAllByTitle("kommt aus Rolle Prüfer").length).toBe(3);
    // Abgabebox: 2 von 3 Rechten wirken
    expect(screen.getByText("2 von 3")).toBeTruthy();
    expect(screen.queryByText("Abgaben verwalten")).toBeNull();

    fireEvent.click(screen.getByRole("switch", { name: "Auch zeigen, was fehlt" }));
    const missing = screen.getByText("Abgaben verwalten");
    expect(missing.className).toContain("permission-row-label");
    expect(missing.closest("li")?.className).toContain("permission-row-missing");
  });

  it("trennt deaktiviertes Konto und nicht freigeschaltete Anmeldung", async () => {
    browserApiFetchMock.mockResolvedValue({ ...PREVIEW, is_active: false });
    const { unmount } = render(<AccessPreviewModal open onClose={() => undefined} userId="u1" name="Prüfer Paula" />);
    expect(await screen.findByText("Konto deaktiviert")).toBeTruthy();
    unmount();

    browserApiFetchMock.mockResolvedValue({ ...PREVIEW, login_enabled: false });
    render(<AccessPreviewModal open onClose={() => undefined} userId="u1" name="Prüfer Paula" />);
    expect(await screen.findByText("Nicht freigeschaltet")).toBeTruthy();
    expect(screen.getByText("Freischalten ↗")).toBeTruthy();
  });

  it("zeigt bei 403 permission_not_held einen verständlichen Zustand statt eines Fehlerbanners", async () => {
    browserApiFetchMock.mockImplementation(() => Promise.reject(new ApiError("Forbidden", "backend", 403, { code: "permission_not_held" })));
    render(<AccessPreviewModal open onClose={() => undefined} userId="u1" name="Nico Bär" />);

    expect(await screen.findByText("Diese Vorschau ist für dich nicht möglich")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("verlinkt den Verlauf nur mit activity.read", async () => {
    browserApiFetchMock.mockResolvedValue(PREVIEW);
    const { unmount } = render(<AccessPreviewModal open onClose={() => undefined} userId="u1" name="Prüfer Paula" />);
    await screen.findByText("Berichte");
    expect(screen.queryByText("Verlauf ↗")).toBeNull();
    unmount();
    render(<AccessPreviewModal open onClose={() => undefined} userId="u1" name="Prüfer Paula" canViewHistory />);
    const link = await screen.findByText("Verlauf ↗");
    expect(link.getAttribute("href")).toBe("/tenant-settings/activity?action=user.access_previewed");
  });
});
