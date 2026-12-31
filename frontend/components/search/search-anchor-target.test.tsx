import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { requestSearchAnchor, splitAnchorHref } from "@/lib/search/anchor-request";

const showToastMock = vi.fn();
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToastMock }));

import { revealAnchor, SearchAnchorTarget } from "./search-anchor-target";

beforeEach(() => {
  vi.useFakeTimers();
  Element.prototype.scrollIntoView = vi.fn();
  window.history.replaceState(null, "", "/tenant-settings");
});

afterEach(() => {
  act(() => requestSearchAnchor(null));
  vi.useRealTimers();
});

describe("Sprung zu einer Einstellung (Ctrl+K)", () => {
  it("zerlegt Treffer-Links in Pfad und Sprungmarke", () => {
    expect(splitAnchorHref("/tenant-settings/privacy?tab=contract#privacy-notice")).toEqual({ path: "/tenant-settings/privacy", anchor: "privacy-notice" });
    expect(splitAnchorHref("/users")).toEqual({ path: "/users", anchor: null });
  });

  it("wartet auf das Feld, fokussiert es und hebt es kurz hervor", () => {
    const { rerender } = render(<SearchAnchorTarget />);
    act(() => requestSearchAnchor({ path: "/tenant-settings", anchor: "org-iban" }));
    // Feld erscheint erst später (Daten laden nach)
    rerender(
      <>
        <SearchAnchorTarget />
        <label className="field-stack">IBAN<input data-search-anchor="org-iban" /></label>
      </>,
    );
    act(() => { vi.advanceTimersByTime(300); });
    const input = screen.getByRole("textbox", { name: "IBAN" });
    expect(input).toHaveFocus();
    expect(input.closest("label")).toHaveClass("search-anchor-highlight");
    // Design Nr. 124: nach 3 Sekunden verblasst, danach entfernt
    act(() => { vi.advanceTimersByTime(2500); });
    expect(input.closest("label")).toHaveClass("search-anchor-highlight");
    act(() => { vi.advanceTimersByTime(1000); });
    expect(input.closest("label")).not.toHaveClass("search-anchor-highlight");
  });

  it("wartet, bis ein noch gesperrtes Feld (Formular lädt) frei ist, und fokussiert dann das Feld", () => {
    const field = (disabled: boolean) => (
      <>
        <SearchAnchorTarget />
        <label className="field-stack">IBAN<input data-search-anchor="org-iban" disabled={disabled} /></label>
      </>
    );
    const { rerender } = render(field(true));
    act(() => requestSearchAnchor({ path: "/tenant-settings", anchor: "org-iban" }));
    act(() => { vi.advanceTimersByTime(1000); });
    const input = screen.getByRole("textbox", { name: "IBAN" });
    expect(input.closest("label")).not.toHaveClass("search-anchor-highlight");
    rerender(field(false));
    act(() => { vi.advanceTimersByTime(300); });
    expect(input).toHaveFocus();
    expect(input.closest("label")).toHaveClass("search-anchor-highlight");
  });

  it("fokussiert ein dauerhaft gesperrtes Feld nach der Frist über die Feldzeile", () => {
    render(
      <>
        <SearchAnchorTarget />
        <label className="field-stack">IBAN<input data-search-anchor="org-iban" disabled /></label>
      </>,
    );
    act(() => requestSearchAnchor({ path: "/tenant-settings", anchor: "org-iban" }));
    act(() => { vi.advanceTimersByTime(6000); });
    expect(screen.getByRole("textbox", { name: "IBAN" }).closest("label")).toHaveFocus();
  });

  it("öffnet zuerst den Dialog über den Öffner, dann das Feld", () => {
    function Page() {
      return (
        <>
          <SearchAnchorTarget />
          <button type="button" data-search-opener="invoice-settings" onClick={() => {
            const field = document.createElement("input");
            field.setAttribute("data-search-anchor", "invoice-prefix");
            field.setAttribute("aria-label", "Präfix");
            document.body.appendChild(field);
          }}>Einstellungen</button>
        </>
      );
    }
    window.history.replaceState(null, "", "/finances/invoices");
    render(<Page />);
    act(() => requestSearchAnchor({ path: "/finances/invoices", anchor: "invoice-prefix", opener: "invoice-settings" }));
    act(() => { vi.advanceTimersByTime(500); });
    expect(screen.getByRole("textbox", { name: "Präfix" })).toHaveFocus();
  });

  it("meldet ein Feld, das es auf der Zielseite nicht mehr gibt (Design Nr. 124)", () => {
    showToastMock.mockClear();
    render(<SearchAnchorTarget />);
    act(() => requestSearchAnchor({ path: "/tenant-settings", anchor: "org-iban" }));
    act(() => { vi.advanceTimersByTime(11_000); });
    expect(showToastMock).toHaveBeenCalledWith("Dieses Feld gibt es hier nicht mehr", "info");
  });

  it("springt nicht auf einer anderen Seite", () => {
    render(
      <>
        <SearchAnchorTarget />
        <input data-search-anchor="org-iban" aria-label="IBAN" />
      </>,
    );
    act(() => requestSearchAnchor({ path: "/profile/security", anchor: "org-iban" }));
    act(() => { vi.advanceTimersByTime(500); });
    expect(screen.getByRole("textbox", { name: "IBAN" })).not.toHaveFocus();
  });

  it("fokussiert einen Abschnitt selbst und klappt zugeklappte Abschnitte auf", () => {
    render(
      <>
        <section data-search-anchor="kontakt" aria-label="Kontakt"><button type="button">Speichern</button></section>
        <details data-search-anchor="brand-fonts"><summary>Schriften</summary><input aria-label="Schrift" /></details>
      </>,
    );
    const section = screen.getByRole("region", { name: "Kontakt" });
    revealAnchor(section);
    expect(section).toHaveFocus();
    expect(section).toHaveAttribute("tabindex", "-1");
    section.blur();
    expect(section).not.toHaveAttribute("tabindex");
    const details = document.querySelector("details")!;
    revealAnchor(details);
    expect(details.open).toBe(true);
    expect(screen.getByText("Schriften")).toHaveFocus();
  });
});
