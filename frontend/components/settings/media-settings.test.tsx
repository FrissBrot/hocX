import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const toastMock = vi.fn();
const confirmMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import { MediaSettingsSection } from "./media-settings";

describe("MediaSettingsSection – Abspielkopien speichern", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    toastMock.mockReset();
    confirmMock.mockReset();
  });

  it("lädt den Stand und speichert den Schalter sofort per PATCH", async () => {
    browserApiFetchMock.mockImplementation((url: string, init?: { method?: string; body?: string }) =>
      Promise.resolve(init?.method === "PATCH" ? JSON.parse(init.body ?? "{}") : { video_playback_copies: true }),
    );
    render(<MediaSettingsSection />);
    const toggle = screen.getByRole("switch", { name: /Abspielkopien speichern/ });
    expect(toggle).toBeDisabled();
    await waitFor(() => expect(toggle).toBeEnabled());
    expect(toggle).toBeChecked();
    expect(screen.getByText(/zählen zum Speicherkontingent/)).toBeInTheDocument();

    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).not.toBeChecked());
    const patch = browserApiFetchMock.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(patch?.[0]).toBe("/api/media-settings");
    expect(JSON.parse(patch?.[1].body)).toEqual({ video_playback_copies: false });
    expect(toastMock).toHaveBeenCalledWith("Einstellung gespeichert.", "success");
  });

  it("zeigt die Fehlermeldung des Servers, wenn das Speichern scheitert", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string }) =>
      init?.method === "PATCH" ? Promise.reject(new Error("Keine Berechtigung")) : Promise.resolve({ video_playback_copies: true }),
    );
    render(<MediaSettingsSection />);
    const toggle = screen.getByRole("switch", { name: /Abspielkopien speichern/ });
    await waitFor(() => expect(toggle).toBeEnabled());
    fireEvent.click(toggle);
    await waitFor(() => expect(toastMock).toHaveBeenCalledWith("Keine Berechtigung", "error"));
    expect(toggle).toBeChecked();
  });

  it("fragt beim Ausschalten mit vorhandenen Kopien und löscht sie bei Ja", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string; body?: string }) =>
      Promise.resolve(
        init?.method === "PATCH"
          ? { video_playback_copies: false, copies_count: 0, copies_bytes: 0, freed_bytes: 3 * 1024 ** 2 }
          : { video_playback_copies: true, copies_count: 2, copies_bytes: 3 * 1024 ** 2 },
      ),
    );
    confirmMock.mockResolvedValue(true);
    render(<MediaSettingsSection />);
    const toggle = screen.getByRole("switch", { name: /Abspielkopien speichern/ });
    await waitFor(() => expect(toggle).toBeEnabled());
    fireEvent.click(toggle);
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(confirmMock.mock.calls[0][0]).toMatchObject({ tone: "danger", confirmLabel: "Löschen", cancelLabel: "Behalten" });
    expect(confirmMock.mock.calls[0][0].message).toMatch(/löschen und 3([.,]0)? MB freigeben\?/);
    await waitFor(() => expect(toggle).not.toBeChecked());
    const patch = browserApiFetchMock.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(JSON.parse(patch?.[1].body)).toEqual({ video_playback_copies: false, delete_existing_copies: true });
    expect(toastMock).toHaveBeenCalledWith(expect.stringMatching(/freigegeben/), "success");
  });

  it("lässt die Kopien bei Nein stehen und schaltet nur aus", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string; body?: string }) =>
      Promise.resolve(
        init?.method === "PATCH"
          ? { video_playback_copies: false, copies_count: 2, copies_bytes: 2048 }
          : { video_playback_copies: true, copies_count: 2, copies_bytes: 2048 },
      ),
    );
    confirmMock.mockResolvedValue(false);
    render(<MediaSettingsSection />);
    const toggle = screen.getByRole("switch", { name: /Abspielkopien speichern/ });
    await waitFor(() => expect(toggle).toBeEnabled());
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).not.toBeChecked());
    const patch = browserApiFetchMock.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(JSON.parse(patch?.[1].body)).toEqual({ video_playback_copies: false });
    expect(toastMock).toHaveBeenCalledWith("Einstellung gespeichert.", "success");
  });

  it("fragt beim Wiedereinschalten und reiht bestehende Videos bei Ja ein", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string; body?: string }) =>
      Promise.resolve(
        init?.method === "PATCH"
          ? { video_playback_copies: true, copies_count: 0, copies_bytes: 0, videos_without_copies: 0, requeued_videos: 3 }
          : { video_playback_copies: false, copies_count: 0, copies_bytes: 0, videos_without_copies: 3 },
      ),
    );
    confirmMock.mockResolvedValue(true);
    render(<MediaSettingsSection />);
    const toggle = screen.getByRole("switch", { name: /Abspielkopien speichern/ });
    await waitFor(() => expect(toggle).toBeEnabled());
    fireEvent.click(toggle);
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(confirmMock.mock.calls[0][0].message).toMatch(/Auch für bestehende Videos erzeugen\? 3 Videos/);
    expect(confirmMock.mock.calls[0][0]).toMatchObject({ confirmLabel: "Auch bestehende", cancelLabel: "Nur neue Uploads" });
    await waitFor(() => expect(toggle).toBeChecked());
    const patch = browserApiFetchMock.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(JSON.parse(patch?.[1].body)).toEqual({ video_playback_copies: true, regenerate_existing_copies: true });
    expect(toastMock).toHaveBeenCalledWith(expect.stringMatching(/3 Videos werden im Hintergrund nachgeholt/), "success");
  });

  it("schaltet bei «Nur neue Uploads» ohne Nachholen ein", async () => {
    browserApiFetchMock.mockImplementation((_url: string, init?: { method?: string; body?: string }) =>
      Promise.resolve(
        init?.method === "PATCH"
          ? { video_playback_copies: true, copies_count: 0, copies_bytes: 0, videos_without_copies: 2 }
          : { video_playback_copies: false, copies_count: 0, copies_bytes: 0, videos_without_copies: 2 },
      ),
    );
    confirmMock.mockResolvedValue(false);
    render(<MediaSettingsSection />);
    const toggle = screen.getByRole("switch", { name: /Abspielkopien speichern/ });
    await waitFor(() => expect(toggle).toBeEnabled());
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toBeChecked());
    const patch = browserApiFetchMock.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(JSON.parse(patch?.[1].body)).toEqual({ video_playback_copies: true });
    expect(toastMock).toHaveBeenCalledWith("Einstellung gespeichert.", "success");
  });
});
