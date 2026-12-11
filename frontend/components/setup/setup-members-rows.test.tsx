import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const browserApiFetchMock = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (...args: unknown[]) => browserApiFetchMock(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => vi.fn() }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => vi.fn(async () => true) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }) }));

import { SetupWizard } from "./setup-wizard";
import { normalizeHandRows } from "./steps/people-steps";
import { testSession, testState, testStep, testTenant } from "./setup-test-data";

const row = (first = "", last = "") => ({ first, last });

describe("normalizeHandRows", () => {
  it("startet mit einer leeren Zeile und hängt nach dem Ausfüllen eine an", () => {
    expect(normalizeHandRows([row()])).toEqual([row()]);
    expect(normalizeHandRows([row("Anna"), row()])).toEqual([row("Anna"), row()]);
    expect(normalizeHandRows([row("Anna")])).toEqual([row("Anna"), row()]);
  });

  it("entfernt überzählige leere Zeilen am Ende, ausser der fokussierten", () => {
    expect(normalizeHandRows([row("Anna"), row(), row(), row()])).toEqual([row("Anna"), row()]);
    expect(normalizeHandRows([row("Anna"), row(), row(), row()], 2)).toEqual([row("Anna"), row(), row()]);
    expect(normalizeHandRows([row(), row("Bea"), row()], 0)).toEqual([row(), row("Bea"), row()]);
  });
});

describe("Schritt «Mitglieder», manuell erfassen", () => {
  beforeEach(() => browserApiFetchMock.mockReset());

  it("wächst beim Tippen, schrumpft beim Leeren und speichert nur ausgefüllte Zeilen", async () => {
    browserApiFetchMock.mockResolvedValue(undefined);
    render(
      <SetupWizard
        data={{
          initialState: testState([testStep("members", { group: "people" }), testStep("roles")]),
          session: testSession,
          tenant: testTenant,
          dpa: null,
          requestedStep: null,
        }}
      />
    );
    fireEvent.click(await screen.findByRole("radio", { name: /von Hand/i }));
    expect(screen.getAllByLabelText("Vorname")).toHaveLength(1);

    fireEvent.change(screen.getAllByLabelText("Vorname")[0], { target: { value: "Anna" } });
    expect(screen.getAllByLabelText("Vorname")).toHaveLength(2);

    fireEvent.change(screen.getAllByLabelText("Nachname")[1], { target: { value: "Muster" } });
    expect(screen.getAllByLabelText("Vorname")).toHaveLength(3);

    // erste Zeile leeren: Zeile mit Fokus bleibt, hinten wird nach dem Verlassen aufgeräumt
    fireEvent.change(screen.getAllByLabelText("Vorname")[0], { target: { value: "" } });
    expect(screen.getAllByLabelText("Vorname")).toHaveLength(3);
    fireEvent.change(screen.getAllByLabelText("Nachname")[1], { target: { value: "" } });
    expect(screen.getAllByLabelText("Vorname")).toHaveLength(2);
    fireEvent.blur(screen.getAllByLabelText("Vorname")[0]);
    expect(screen.getAllByLabelText("Vorname")).toHaveLength(1);
  });
});
