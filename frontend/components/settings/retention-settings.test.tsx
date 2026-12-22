import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast, confirm } = vi.hoisted(() => ({ apiFetch: vi.fn(), toast: vi.fn(), confirm: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ browserApiFetch: apiFetch }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));
vi.mock("@/contexts/confirm-context", () => ({ useConfirm: () => confirm }));

import { RetentionSettings, type RetentionProposal } from "./retention-settings";

const policy = { submissions_months: 12, unlinked_gallery_years: null, contact_history_months: null, finance_years: 10, auto_apply: false };
const proposal = (id: string, kind: RetentionProposal["kind"] = "submission_upload"): RetentionProposal => ({
  id, kind, label: `Eintrag ${id}`, reference_date: "2025-08-31", created_at: "2026-11-30T03:00:00Z",
});

describe("RetentionSettings › Fristen", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
    confirm.mockReset();
    apiFetch.mockImplementation(async (path: string, init?: RequestInit) => (init?.method === "PUT" ? JSON.parse(String(init.body)) : []));
  });

  it("lässt das Zahlenfeld leeren, ohne sofort 1 einzusetzen (sonst wird aus «24» beim Tippen «124»)", async () => {
    render(<RetentionSettings initialPolicy={policy} />);
    const months = screen.getByLabelText("Monate") as HTMLInputElement;
    const save = screen.getByRole("button", { name: "Speichern" });
    expect(save).toBeDisabled(); // nichts geändert

    fireEvent.change(months, { target: { value: "" } });
    expect(months.value).toBe("");
    expect(save).toBeDisabled();

    fireEvent.change(months, { target: { value: "24" } });
    expect(months.value).toBe("24");
    fireEvent.click(save);
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/api/retention/policy", expect.objectContaining({ method: "PUT", body: JSON.stringify({ ...policy, submissions_months: 24 }) }))
    );
  });

  it("speichert keine Frist ausserhalb des erlaubten Bereichs", () => {
    render(<RetentionSettings initialPolicy={policy} />);
    const months = screen.getByLabelText("Monate") as HTMLInputElement;
    fireEvent.change(months, { target: { value: "0" } });
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();
    fireEvent.change(months, { target: { value: "241" } });
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();
  });

  it("schaltet eine Frist per Schalter ein und meldet die gespeicherte Regel", async () => {
    const onPolicyChange = vi.fn();
    render(<RetentionSettings initialPolicy={policy} onPolicyChange={onPolicyChange} />);
    fireEvent.click(screen.getByRole("switch", { name: "Alte Galeriebilder ohne Album und Termin vorschlagen" }));
    expect((screen.getByLabelText("Jahre") as HTMLInputElement).value).toBe("5");
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onPolicyChange).toHaveBeenCalledWith({ ...policy, unlinked_gallery_years: 5 }));
  });

  it("Verlauf alter Kontaktwerte (1.17): ab Werk unbegrenzt, eingeschaltet 24 Monate", async () => {
    const onPolicyChange = vi.fn();
    render(<RetentionSettings initialPolicy={policy} onPolicyChange={onPolicyChange} />);
    const rule = screen.getByRole("switch", { name: "Verlauf alter Kontaktwerte begrenzen" });
    expect(rule).not.toBeChecked();
    expect(screen.getByText(/bleiben unbegrenzt im Verlauf \(Standard\)/)).toBeTruthy();
    fireEvent.click(rule);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(onPolicyChange).toHaveBeenCalledWith({ ...policy, contact_history_months: 24 }));
    expect(apiFetch).toHaveBeenCalledWith("/api/retention/policy", expect.objectContaining({ body: JSON.stringify({ ...policy, contact_history_months: 24 }) }));
  });
});

describe("RetentionSettings › Vorschläge", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    toast.mockReset();
    confirm.mockReset();
  });

  it("filtert nach Art, wählt alle und setzt erst nach der Rückfrage mit Anzahl je Art um", async () => {
    const proposals = [proposal("s1"), proposal("s2"), proposal("g1", "gallery_image")];
    apiFetch.mockImplementation(async (path: string) => (path.endsWith("/decide") ? { applied: 3, dismissed: 0, failed: 0, missing: 0 } : []));
    confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    render(<RetentionSettings initialPolicy={policy} initialProposals={proposals} />);
    expect(apiFetch).not.toHaveBeenCalled(); // vom Server mitgeliefert

    fireEvent.click(screen.getByRole("tab", { name: /Galeriebilder/ }));
    expect(screen.queryByText("Eintrag s1")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: /Alle/ }));

    fireEvent.click(screen.getByRole("button", { name: "Alle 3 auswählen" }));
    const bulk = screen.getByRole("group", { name: "Ausgewählte Vorschläge" });
    expect(within(bulk).getByText("3 ausgewählt")).toBeInTheDocument();

    fireEvent.click(within(bulk).getByRole("button", { name: "Umsetzen" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    const ask = confirm.mock.calls[0][0];
    expect(ask).toMatchObject({ title: "3 Vorschläge umsetzen?", tone: "danger", confirmLabel: "Endgültig löschen" });
    expect(ask.message).toContain("2 Einreichungen");
    expect(ask.message).toContain("1 Galeriebild wird endgültig gelöscht");
    expect(apiFetch).not.toHaveBeenCalled();

    fireEvent.click(within(bulk).getByRole("button", { name: "Umsetzen" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/api/retention/proposals/decide", { method: "POST", body: JSON.stringify({ ids: ["s1", "s2", "g1"], action: "apply" }) })
    );
  });

  it("Finanzjahr-Vorschläge werden in der Rückfrage als Finanzdaten genannt, nicht als Galeriebilder", async () => {
    apiFetch.mockImplementation(async (path: string) => (path.endsWith("/decide") ? { applied: 1, dismissed: 0, failed: 0, missing: 0 } : []));
    confirm.mockResolvedValueOnce(true);
    render(<RetentionSettings initialPolicy={policy} initialProposals={[proposal("f1", "finance_year")]} />);
    fireEvent.click(screen.getByRole("button", { name: "Alle 1 auswählen" }));
    fireEvent.click(within(screen.getByRole("group", { name: "Ausgewählte Vorschläge" })).getByRole("button", { name: "Umsetzen" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    const message = String(confirm.mock.calls[0][0].message);
    expect(message).not.toContain("Galeriebild");
    expect(message).toContain("Geschäftsjahr");
  });

  it("wählt einzelne Einträge per Checkbox mit sprechendem Namen und verwirft sie nach Rückfrage", async () => {
    apiFetch.mockImplementation(async (path: string) => (path.endsWith("/decide") ? { applied: 0, dismissed: 1, failed: 0, missing: 0 } : []));
    confirm.mockResolvedValue(true);
    render(<RetentionSettings initialPolicy={policy} initialProposals={[proposal("s1")]} />);
    fireEvent.click(screen.getByRole("checkbox", { name: "Eintrag s1 auswählen" }));
    fireEvent.click(screen.getByRole("button", { name: "Verwerfen" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ title: "Einen Vorschlag verwerfen?" })));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/api/retention/proposals/decide", { method: "POST", body: JSON.stringify({ ids: ["s1"], action: "dismiss" }) })
    );
  });
});
