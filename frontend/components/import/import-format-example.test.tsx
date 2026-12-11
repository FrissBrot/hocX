import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import { loadMessages } from "@/i18n/load-messages";

import { ImportFormatExample } from "./import-format-example";

const messages = loadMessages(`${process.cwd()}/messages`, "de");

describe("ImportFormatExample", () => {
  it("lädt Spalten und Beispielzeilen erst beim Aufklappen und zeigt Format und Pflicht", async () => {
    const loadFormat = vi.fn().mockResolvedValue({
      columns: [
        { field: "title", header: "Titel", format: "text", required: true },
        { field: "event_date", header: "Startdatum", format: "date", required: false },
      ],
      rows: [["Hock", "05.05.2027"]],
    });
    const { container } = render(
      <NextIntlClientProvider locale="de" messages={messages}>
        <ImportFormatExample loadFormat={loadFormat} describe={(column) => `Hilfe ${column.field}`} downloads={{ csv: "/x.csv", xlsx: "/x.xlsx" }} />
      </NextIntlClientProvider>
    );
    expect(loadFormat).not.toHaveBeenCalled();
    const details = container.querySelector("details")!;
    details.open = true;
    fireEvent(details, new Event("toggle"));
    await waitFor(() => expect(screen.getByText("Hock")).toBeTruthy());
    expect(loadFormat).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Hilfe title")).toBeTruthy();
    expect(screen.getByText("TT.MM.JJJJ, JJJJ-MM-TT oder Excel-Datum")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Excel" }).getAttribute("href")).toBe("/x.xlsx");
  });
});
