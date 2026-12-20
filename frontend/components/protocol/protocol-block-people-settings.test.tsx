import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return { ...actual, browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args) };
});

import { PeopleSettings } from "./protocol-block-people-settings";

function options(canContacts: boolean) {
  return { lists: [{ id: "l-1", name: "Funktionen", label: "Funktion", entries: [] }], circles: [{ id: "k-1", name: "Vorstand" }], can_contact_details: canContacts };
}

beforeEach(() => browserApiFetchMock.mockReset());

it("Kontaktspalten tragen den Chip «vertraulich»; Warnung nennt die Leser aus dem Lesekreis", async () => {
  browserApiFetchMock.mockImplementation(async (path: string) => (path === "/api/people-block-options"
    ? options(true)
    : { readers: { total: 11, ready: 4, circle: "Vorstand" } }));
  render(<PeopleSettings blockId="b-1" config={{ people_source: "members", people_columns: ["address", "phone"] }} onSave={vi.fn()} />);
  await waitFor(() => expect(screen.getByRole("checkbox", { name: /Adresse/ })).toBeChecked());
  expect(screen.getAllByText("vertraulich")).toHaveLength(3);
  expect(await screen.findByText(/Das Protokoll wird jetzt «vertraulich»\. Wegen «Adresse, Telefon»\..*4 von 11 im Lesekreis «Vorstand»/)).toBeInTheDocument();
  expect(browserApiFetchMock).toHaveBeenCalledWith("/api/protocol-element-blocks/b-1/people-readers");
});

it("ohne Recht auf Kontaktdaten sind die Spalten gesperrt und erklärt; ohne Kontaktspalten keine Warnung", async () => {
  browserApiFetchMock.mockImplementation(async () => options(false));
  render(<PeopleSettings blockId="b-1" config={{ people_columns: [] }} onSave={vi.fn()} />);
  await waitFor(() => expect(screen.getByRole("checkbox", { name: /Adresse/ })).toBeDisabled());
  expect(screen.getAllByText("nur mit dem Recht «Kontaktdaten ansehen»")).toHaveLength(3);
  expect(screen.queryByText(/Das Protokoll wird jetzt/)).not.toBeInTheDocument();
  expect(browserApiFetchMock).not.toHaveBeenCalledWith(expect.stringContaining("people-readers"));
});
