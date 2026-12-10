import path from "node:path";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it } from "vitest";

import { loadNamespace } from "@/i18n/load-messages";
import { BulkActionBar, SelectPageCheckbox, SelectRowCheckbox, useRowSelection } from "./bulk-selection";

const messages = loadNamespace(path.join(process.cwd(), "messages", "de"), "admin");
const ROWS = ["a", "b", "c"];

function Harness({ max = 100, pageIds = ROWS }: { max?: number; pageIds?: string[] }) {
  const selection = useRowSelection(max);
  return (
    <>
      <BulkActionBar selection={selection}>
        <button type="button">Aktion</button>
      </BulkActionBar>
      <SelectPageCheckbox pageIds={pageIds} selection={selection} />
      {pageIds.map((id) => (
        <SelectRowCheckbox key={id} id={id} label={`Verein ${id}`} selection={selection} />
      ))}
      <output data-testid="ids">{selection.ids.join(",")}</output>
    </>
  );
}

function renderHarness(props: { max?: number; pageIds?: string[] } = {}) {
  return render(
    <NextIntlClientProvider locale="de" messages={{ admin: messages }}>
      <Harness {...props} />
    </NextIntlClientProvider>,
  );
}

describe("Auswahl für Sammelaktionen", () => {
  it("echte Checkbox je Zeile (Tab/Leertaste), die Leiste erscheint erst mit Auswahl", () => {
    renderHarness();
    expect(screen.queryByRole("region", { name: "Sammelaktionen" })).toBeNull();
    const row = screen.getByRole("checkbox", { name: "Verein b auswählen" });
    // Native Checkbox: Leertaste löst im Browser einen Klick aus (Playwright prüft die Taste selbst)
    expect(row.tagName).toBe("INPUT");
    row.focus();
    expect(document.activeElement).toBe(row);
    fireEvent.click(row);
    expect(screen.getByTestId("ids").textContent).toBe("b");
    expect(screen.getByRole("region", { name: "Sammelaktionen" })).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Sammelaktionen" })).getByRole("status").textContent).toContain("1 ausgewählt");
    // Kopf-Checkbox ist gemischt
    expect((screen.getByRole("checkbox", { name: "Alle auf dieser Seite auswählen" }) as HTMLInputElement).indeterminate).toBe(true);
  });

  it("«alle auf dieser Seite» wählt und hebt auf, «Auswahl aufheben» leert", () => {
    renderHarness();
    const all = screen.getByRole("checkbox", { name: "Alle auf dieser Seite auswählen" });
    fireEvent.click(all);
    expect(screen.getByTestId("ids").textContent).toBe("a,b,c");
    fireEvent.click(all);
    expect(screen.getByTestId("ids").textContent).toBe("");
    fireEvent.click(all);
    fireEvent.click(screen.getByRole("button", { name: "Auswahl aufheben" }));
    expect(screen.getByTestId("ids").textContent).toBe("");
  });

  it("begrenzt die Auswahl auf die Obergrenze", () => {
    renderHarness({ max: 2 });
    fireEvent.click(screen.getByRole("checkbox", { name: "Alle auf dieser Seite auswählen" }));
    expect(screen.getByTestId("ids").textContent).toBe("a,b");
    expect((screen.getByRole("checkbox", { name: "Verein c auswählen" }) as HTMLInputElement).disabled).toBe(true);
    expect(within(screen.getByRole("region", { name: "Sammelaktionen" })).getByRole("status").textContent).toContain("Höchstens 2 auf einmal");
  });
});
