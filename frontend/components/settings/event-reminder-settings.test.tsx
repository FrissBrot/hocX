import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", () => ({ browserApiFetch: (url: string, init?: { method?: string; body?: string }) => api(url, init) }));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => toast }));

import { TemplateAttendanceDefaultsFields } from "@/components/attendance/template-attendance-defaults";

import { EventReminderSettings, MAX_REMINDER_TIMES, REMINDER_DAY_OPTIONS, normalizeReminderDays } from "./event-reminder-settings";

const settings = { enabled: true, days: [2], audience: "invited", email_enabled: true };
const preview = { subject: "Pfadi: Erinnerung an einen Termin", html: "<p>Ich komme</p>", has_links: true, confidential: false, sample: false };

beforeEach(() => {
  vi.clearAllMocks();
  api.mockImplementation((url: string, init?: { method?: string; body?: string }) => {
    if (url.startsWith("/api/event-reminder-settings/preview")) return Promise.resolve(preview);
    if (init?.method === "PUT") return Promise.resolve({ ...settings, ...JSON.parse(init.body ?? "{}") });
    return Promise.resolve(settings);
  });
});

describe("Erinnerungen an Sitzungen (1.19 D2)", () => {
  it("ordnet Zeitpunkte absteigend, ohne Doppel, höchstens drei", () => {
    expect(normalizeReminderDays([1, 7, 2, 7])).toEqual([7, 2, 1]);
    expect(normalizeReminderDays([1, 2, 3, 4])).toHaveLength(MAX_REMINDER_TIMES);
  });

  it("Zeitpunkt hinzufügen: erst Knopf, dann Tage wählen und übernehmen; Zeile mit «ab 07:00 Uhr»", async () => {
    render(<EventReminderSettings />);
    expect(await screen.findByText("2 Tage vorher")).toBeInTheDocument();
    expect(screen.getByText("ab 07:00 Uhr")).toBeInTheDocument();
    expect(screen.getByText(/hocX erinnert alle Eingeladenen ausser Abgemeldeten/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Zeitpunkt hinzufügen" }));
    fireEvent.change(screen.getByLabelText("Tage vorher"), { target: { value: "7" } });
    fireEvent.click(screen.getByRole("button", { name: "Hinzufügen" }));
    expect(screen.getByText("7 Tage vorher")).toBeInTheDocument();
    expect(screen.queryByLabelText("Tage vorher")).toBeNull();
    expect(screen.getByRole("button", { name: "7 Tage vorher entfernen" })).toBeEnabled();
  });

  it("bietet nur Tage zwischen 1 und 30 an", () => {
    expect(REMINDER_DAY_OPTIONS.every((day) => day >= 1 && day <= 30)).toBe(true);
  });

  it("speichert «An wen» und zeigt die Vorschau im abgeschotteten Rahmen", async () => {
    render(<EventReminderSettings />);
    const audience = await screen.findByLabelText("An wen");
    expect((audience as HTMLSelectElement).value).toBe("invited");
    fireEvent.change(audience, { target: { value: "unanswered" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(api.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(true));
    const put = api.mock.calls.find(([, init]) => init?.method === "PUT")!;
    expect(JSON.parse(put[1].body)).toEqual({ enabled: true, days: [2], audience: "unanswered" });
    const frame = (await screen.findByTitle("Vorschau der Erinnerung")) as HTMLIFrameElement;
    expect(frame.getAttribute("sandbox")).toBe("");
    expect(frame.getAttribute("srcdoc")).toContain("Ich komme");
    expect(screen.getByText("Betreff: Pfadi: Erinnerung an einen Termin")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Benachrichtigungen" }).getAttribute("href")).toBe("/profile/notifications");
  });
});

describe("Übersteuerung je Sitzungsvorlage", () => {
  const base = { attendance_enabled_default: false, default_invitation_circle_id: null, rsvp_deadline_hours: null };

  it("wechselt zwischen Vorgabe der Organisation und eigenen Zeitpunkten", () => {
    const onChange = vi.fn();
    const { rerender } = render(<TemplateAttendanceDefaultsFields value={{ ...base, reminder: null }} circles={[]} onChange={onChange} />);
    const mode = screen.getByLabelText("Erinnerungen dieser Vorlage") as HTMLSelectElement;
    expect(mode.value).toBe("org");
    fireEvent.change(mode, { target: { value: "own" } });
    expect(onChange).toHaveBeenCalledWith({ ...base, reminder: { days: [2], audience: null } });

    rerender(<TemplateAttendanceDefaultsFields value={{ ...base, reminder: { days: [7], audience: "accepted" } }} circles={[]} onChange={onChange} />);
    expect((screen.getByLabelText("Erinnerungen dieser Vorlage") as HTMLSelectElement).value).toBe("own");
    fireEvent.change(screen.getByLabelText("An wen"), { target: { value: "" } });
    expect(onChange).toHaveBeenLastCalledWith({ ...base, reminder: { days: [7], audience: null } });
    fireEvent.change(mode, { target: { value: "org" } });
    expect(onChange).toHaveBeenLastCalledWith({ ...base, reminder: null });
  });
});
