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
});
