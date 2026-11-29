import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
const toastMock = vi.fn();

vi.mock("@/lib/api/client", () => ({
  browserApiBaseUrl: "",
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));

import { MediaSettingsSection } from "./media-settings";

describe("MediaSettingsSection – Abspielkopien speichern", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    toastMock.mockReset();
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
});
