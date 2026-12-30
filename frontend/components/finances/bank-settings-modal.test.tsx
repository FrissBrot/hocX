import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useTranslations } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import { firstNonAscendingStage, parseStageDays, stageBadgeVariant, stageKind } from "@/lib/finances/reminder-stages";
import type { BankSettings } from "@/types/api";

import { BankSettingsModal } from "./bank-settings-modal";

const base: BankSettings = {
  bank_match_mode: "suggest", reminder_mode: "suggest", reminder_after_days: [30, 45, 60],
  reminder_deadline_days: 10, reminder_fees_rappen: [0, 1000, 2000], overpayment_threshold_rappen: 500,
};

function Harness({ onSave }: { onSave: (next: BankSettings) => Promise<boolean> }) {
  const t = useTranslations("finances");
  return <BankSettingsModal open settings={base} canWrite t={t as never} onClose={vi.fn()} onSave={onSave} />;
}

describe("Mahnstufen und Gebühren (1.19 Design Nr. 113, Entscheid 30.12.)", () => {
  it("zeigt je Stufe eine Karte in Reihenfolge mit Tagen und Gebühr der Stufe", () => {
    render(<Harness onSave={vi.fn(async () => true)} />);
    const cards = within(screen.getByRole("list", { name: "Mahnstufen" })).getAllByRole("listitem");
    expect(cards.map((c) => c.getAttribute("aria-label"))).toEqual(["Zahlungserinnerung", "1. Mahnung", "Letzte Mahnung"]);
    expect(within(cards[0]).getByLabelText("Zahlungserinnerung: Tage nach Fälligkeit")).toHaveValue("30");
    expect(within(cards[0]).getByLabelText(/Zahlungserinnerung: Gebühr/)).toHaveValue("");
    expect(within(cards[1]).getByLabelText(/1. Mahnung: Gebühr/)).toHaveValue("10.00");
    expect(within(cards[2]).getByLabelText(/Letzte Mahnung: Gebühr/)).toHaveValue("20.00");
    expect(screen.getByText("Nach jedem Versand läuft eine neue Frist von 10 Tagen.")).toBeInTheDocument();
  });

  it("sortiert nicht still um: nicht aufsteigende Tage nennen die Stufe und sperren Speichern", async () => {
    const onSave = vi.fn(async () => true);
    render(<Harness onSave={onSave} />);
    fireEvent.change(screen.getByLabelText("1. Mahnung: Tage nach Fälligkeit"), { target: { value: "20" } });
    expect(screen.getByText("Muss grösser sein als bei der Stufe «Zahlungserinnerung» (30).")).toBeInTheDocument();
    expect(screen.getByLabelText("1. Mahnung: Tage nach Fälligkeit")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("1. Mahnung: Tage nach Fälligkeit"), { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const saved = onSave.mock.calls[0][0] as BankSettings;
    expect(saved.reminder_after_days).toEqual([30, 50, 60]);
    expect(saved.reminder_fees_rappen).toEqual([0, 1000, 2000]);
  });

  it("behält die Eingaben, wenn das Speichern scheitert, und bietet «Nochmals»", async () => {
    const onSave = vi.fn(async () => false);
    render(<Harness onSave={onSave} />);
    fireEvent.change(screen.getByLabelText(/Letzte Mahnung: Gebühr/), { target: { value: "25.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(await screen.findByText("Speichern fehlgeschlagen")).toBeInTheDocument();
    expect(screen.getByLabelText(/Letzte Mahnung: Gebühr/)).toHaveValue("25.00");
    fireEvent.click(screen.getByRole("button", { name: "Nochmals" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2));
    expect((onSave.mock.calls[1][0] as BankSettings).reminder_fees_rappen).toEqual([0, 1000, 2500]);
  });

  it("Hilfsfunktionen: Stufenname, Farbe, Reihenfolge, Tage", () => {
    expect([1, 2, 3].map((l) => stageKind(l, 3))).toEqual(["reminder", "dunning_first", "dunning_last"]);
    expect(stageKind(2, 2)).toBe("dunning_last");
    expect(["reminder", "dunning_first", "dunning_last"].map(stageBadgeVariant)).toEqual(["info", "warning", "danger"]);
    expect(firstNonAscendingStage([30, 45, 60])).toBe(-1);
    expect(firstNonAscendingStage([30, 30, 60])).toBe(1);
    expect(firstNonAscendingStage([30, 45, 40])).toBe(2);
    expect([parseStageDays("45"), parseStageDays("0"), parseStageDays("366"), parseStageDays("4.5"), parseStageDays("")]).toEqual([45, null, null, null, null]);
  });
});
