import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WebsiteCopyLink } from "./website-copy-link";

function mockClipboard(writeText: (text: string) => Promise<void>) {
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
}

afterEach(() => vi.restoreAllMocks());

describe("WebsiteCopyLink", () => {
  it("ist ein echter Knopf (Tastatur) und kopiert die Seitenadresse ohne Anker", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    mockClipboard(writeText);
    window.history.replaceState(null, "", "/website/security#meldungen");
    render(<WebsiteCopyLink label="Link kopieren" copiedLabel="Link kopiert." failedLabel="Fehler" />);
    const button = screen.getByRole("button", { name: "Link kopieren" });
    expect(button.getAttribute("type")).toBe("button");
    button.focus();
    expect(button).toHaveFocus();
    await act(async () => {
      fireEvent.click(button);
    });
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/website/security`);
    expect(await screen.findByText("Link kopiert.")).toBeInTheDocument();
  });

  it("meldet, wenn die Zwischenablage nicht verfügbar ist", async () => {
    mockClipboard(vi.fn().mockRejectedValue(new Error("denied")));
    render(<WebsiteCopyLink label="Link kopieren" copiedLabel="Link kopiert." failedLabel="Kopieren nicht möglich" />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Link kopieren" }));
    });
    expect(await screen.findByText("Kopieren nicht möglich")).toBeInTheDocument();
  });
});
