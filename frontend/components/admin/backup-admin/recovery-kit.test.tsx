import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useTranslations } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) }));
const stepUpFetchMock = vi.fn();
vi.mock("@/lib/admin-step-up", () => ({ stepUpFetch: (...args: unknown[]) => stepUpFetchMock(...args) }));
const toastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toastMock }));
const confirmMock = vi.fn(async () => true);
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirmMock }));

import type { RecoveryKitScript, RecoveryKitStatus } from "@/types/api";

import { RecoveryKit } from "./recovery-kit";

const FINGERPRINT = "a".repeat(64);

function status(overrides: Partial<RecoveryKitStatus> = {}): RecoveryKitStatus {
  return {
    confirmed_at: null, confirmed_by_email: null, confirmed_version: null, current_version: "v1.9.1", keys_changed: false,
    added_keys: [], removed_keys: [], key_fingerprint: FINGERPRINT, env_key_count: 205, secret_file_count: 35, ...overrides,
  };
}

const SCRIPT: RecoveryKitScript = {
  script: "#!/usr/bin/env bash\necho hocx\n", file_name: "hocx-notfallmappe-prod.sh", key_fingerprint: "b".repeat(64),
  generated_at: "2026-11-30T10:00:00Z", environment: "prod",
};

function Kit() {
  const t = useTranslations("adminBackups");
  return <RecoveryKit t={t} locale="de" />;
}

describe("RecoveryKit", () => {
  beforeEach(() => {
    browserApiFetchMock.mockReset();
    stepUpFetchMock.mockReset();
    toastMock.mockReset();
    confirmMock.mockClear();
  });

  it("warnt ohne bestätigte Mappe und zeigt das Skript erst nach der Passkey-Bestätigung", async () => {
    browserApiFetchMock.mockResolvedValueOnce(status());
    stepUpFetchMock.mockResolvedValueOnce(SCRIPT);
    render(<Kit />);
    expect(await screen.findByText(/noch keine Notfallmappe bestätigt/)).toBeTruthy();
    expect(screen.queryByLabelText("Skript der Notfallmappe")).toBeNull();
    // ICU: keine <…> im Text (wären Rich-Text-Tags -> MISSING/FORMATTING_ERROR)
    expect(screen.getByText(/hocx-notfallmappe-UMGEBUNG-DATUM\.yaml\.gpg/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Skript anzeigen" }));
    expect(await screen.findByLabelText("Skript der Notfallmappe")).toBeTruthy();
    expect(stepUpFetchMock).toHaveBeenCalledWith("recovery-kit", "/api/admin/backups/recovery-kit/script", { method: "POST" });
    expect(screen.getByLabelText("Skript der Notfallmappe").textContent).toContain("echo hocx");
  });

  it("kopiert das Skript in die Zwischenablage", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    browserApiFetchMock.mockResolvedValueOnce(status());
    stepUpFetchMock.mockResolvedValueOnce(SCRIPT);
    render(<Kit />);
    fireEvent.click(await screen.findByRole("button", { name: "Skript anzeigen" }));
    fireEvent.click(await screen.findByRole("button", { name: "Skript kopieren" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(SCRIPT.script));
    expect(toastMock).toHaveBeenCalledWith("Skript in die Zwischenablage kopiert.", "success");
  });

  it("bestätigt «abgelegt» mit dem Fingerabdruck des angezeigten Skripts", async () => {
    browserApiFetchMock
      .mockResolvedValueOnce(status())
      .mockResolvedValueOnce(status({ confirmed_at: "2026-11-30T11:00:00Z", confirmed_by_email: "owner@example.com", confirmed_version: "v1.9.1" }));
    stepUpFetchMock.mockResolvedValueOnce(SCRIPT);
    render(<Kit />);
    fireEvent.click(await screen.findByRole("button", { name: "Skript anzeigen" }));
    await screen.findByLabelText("Skript der Notfallmappe");
    fireEvent.click(screen.getByRole("button", { name: "Mappe erstellt und abgelegt" }));
    await waitFor(() => expect(browserApiFetchMock).toHaveBeenCalledTimes(2));
    expect(confirmMock).toHaveBeenCalled();
    expect(browserApiFetchMock).toHaveBeenLastCalledWith("/api/admin/backups/recovery-kit/confirm", {
      method: "POST", body: JSON.stringify({ key_fingerprint: SCRIPT.key_fingerprint }),
    });
    expect(await screen.findByText(/Zuletzt erstellt am .* von owner@example.com/)).toBeTruthy();
  });

  it("meldet eine veraltete Mappe mit den neuen Schlüsselnamen", async () => {
    browserApiFetchMock.mockResolvedValueOnce(status({
      confirmed_at: "2026-11-01T10:00:00Z", confirmed_by_email: "owner@example.com", confirmed_version: "v1.9.0",
      keys_changed: true, added_keys: ["DATA_ENCRYPTION_KEY", "CAMERA_SERIAL_KEY"],
    }));
    render(<Kit />);
    expect(await screen.findByText(/Liste der Schlüssel geändert/)).toBeTruthy();
    expect(screen.getByText("Neu: DATA_ENCRYPTION_KEY, CAMERA_SERIAL_KEY")).toBeTruthy();
  });

  it("ist mit der Tastatur bedienbar: echte Knöpfe, Skriptbereich fokussierbar, logische Reihenfolge", async () => {
    browserApiFetchMock.mockResolvedValueOnce(status());
    stepUpFetchMock.mockResolvedValueOnce(SCRIPT);
    const { container } = render(<Kit />);
    const show = await screen.findByRole("button", { name: "Skript anzeigen" });
    expect(show.tagName).toBe("BUTTON");
    show.focus();
    fireEvent.click(show); // Enter/Leertaste auf einem <button> lösen click aus
    const area = await screen.findByLabelText("Skript der Notfallmappe");
    const focusable = Array.from(container.querySelectorAll<HTMLElement>("button:not([disabled]), [tabindex='0']"));
    expect(focusable.map((element) => element.getAttribute("aria-label") ?? element.textContent)).toEqual([
      "Skript ausblenden", "Skript kopieren", "Mappe erstellt und abgelegt", "Skript der Notfallmappe",
    ]);
    area.focus();
    expect(document.activeElement).toBe(area);
  });
});
