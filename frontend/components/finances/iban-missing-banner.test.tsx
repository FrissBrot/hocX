import { fireEvent, render, screen } from "@testing-library/react";
import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { describe, expect, it, vi } from "vitest";

vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const path = await import("node:path");
  const messages = loadCatalog(path.join(process.cwd(), "messages"), "de");
  return {
    ...actual,
    useTranslations: (namespace?: string) => actual.createTranslator({ locale: "de", messages, namespace }),
  };
});

import { IbanMissingBanner } from "./iban-missing-banner";

describe("IbanMissingBanner", () => {
  it("zeigt mit Bearbeitungsrecht den Knopf «IBAN erfassen» und ruft onCapture", () => {
    const onCapture = vi.fn();
    render(<IbanMissingBanner canWrite onCapture={onCapture} />);
    expect(screen.getByText(/IBAN fehlt in den Organisationsangaben/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "IBAN erfassen" }));
    expect(onCapture).toHaveBeenCalledTimes(1);
  });

  it("zeigt ohne Recht keinen Knopf, sondern den Hinweis, wer die IBAN erfassen kann", () => {
    render(<IbanMissingBanner canWrite={false} onCapture={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "IBAN erfassen" })).toBeNull();
    expect(screen.getByText(/nur Personen mit Bearbeitungsrecht/i)).toBeTruthy();
  });

  it("zeigt bei ungültiger IBAN die Meldung statt «fehlt»", () => {
    render(<IbanMissingBanner canWrite error="IBAN-Prüfziffer ist ungültig." onCapture={vi.fn()} />);
    expect(screen.getByText("IBAN ungültig")).toBeTruthy();
    expect(screen.getByText("IBAN-Prüfziffer ist ungültig.")).toBeTruthy();
    expect(screen.queryByText(/IBAN fehlt/)).toBeNull();
  });

  it("ist mit Recht eine Warnung mit Titel und ohne Recht eine Auskunft (Design 1.19 «Hinweise in Finanz-Formularen»)", () => {
    const { unmount } = render(<IbanMissingBanner canWrite onCapture={vi.fn()} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Ausstellen geht, sobald die IBAN erfasst ist.");
    unmount();
    render(<IbanMissingBanner canWrite={false} onCapture={vi.fn()} />);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText(/Dein Entwurf bleibt gespeichert/)).toBeTruthy();
  });

  it("bleibt kurz und ohne Knopf, solange die Einstellungen zum Erfassen offen sind", () => {
    render(<IbanMissingBanner canWrite capturing onCapture={vi.fn()} />);
    expect(screen.getByText("Ohne IBAN kann hocX keinen QR-Zahlteil erstellen.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "IBAN erfassen" })).toBeNull();
  });
});
