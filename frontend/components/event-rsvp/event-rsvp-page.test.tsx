import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.fn();
const showToast = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  browserApiFetch: (...args: unknown[]) => apiFetch(...args),
}));
vi.mock("@/contexts/toast-context", () => ({ useToast: () => showToast }));

import { ApiError } from "@/lib/api/client";

import { EventRsvpPage, type EventRsvpView } from "./event-rsvp-page";

function view(overrides: Partial<EventRsvpView> = {}): EventRsvpView {
  return {
    tenant_name: "Organisation Muster",
    first_name: "Anna",
    title: "Höck Leitungsteam",
    event_date: "2999-03-19",
    event_end_date: null,
    start_time: "19:30:00",
    end_time: null,
    location: "Pfarreiheim",
    state: "open",
    deadline_at: null,
    rsvp: null,
    rsvp_late: false,
    reason_category: null,
    ...overrides,
  };
}


beforeEach(() => {
  apiFetch.mockReset();
  showToast.mockReset();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/termin");
});

describe("EventRsvpPage", () => {
  it("liest den Link aus dem Fragment, entfernt ihn aus der Adresse und ändert beim Öffnen nichts", async () => {
    window.history.replaceState(null, "", "/termin#token=abc123abc123&answer=yes");
    apiFetch.mockResolvedValue(view());
    await act(async () => {
      render(<EventRsvpPage />);
    });
    expect(window.location.hash).toBe("");
    expect(apiFetch).toHaveBeenCalledTimes(1);
    expect(apiFetch).toHaveBeenCalledWith("/api/public/event-rsvp/view", { method: "POST", body: JSON.stringify({ token: "abc123abc123" }) });
    expect(screen.getByText("Hallo Anna")).toBeInTheDocument();
    expect(screen.getByText("Höck Leitungsteam")).toBeInTheDocument();
    // Vorgewählt aus der Mail, aber erst die Bestätigung schreibt
    expect(screen.getByRole("button", { name: "Ich komme" })).toHaveAttribute("aria-pressed", "true");
    apiFetch.mockResolvedValue(view({ rsvp: "accepted" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Zusage bestätigen" }));
    });
    expect(apiFetch).toHaveBeenLastCalledWith("/api/public/event-rsvp/answer", { method: "POST", body: JSON.stringify({ token: "abc123abc123", rsvp: "accepted" }) });
    expect(screen.getByText("Du bist angemeldet.")).toBeInTheDocument();
  });

  it("Absage mit Grund aus der Auswahl, ohne Notizfeld", async () => {
    window.history.replaceState(null, "", "/termin#token=abc123abc123");
    apiFetch.mockResolvedValue(view());
    await act(async () => {
      render(<EventRsvpPage />);
    });
    fireEvent.click(screen.getByRole("button", { name: "Ich komme nicht" }));
    expect(screen.queryByRole("textbox")).toBeNull();
    fireEvent.change(screen.getByLabelText("Grund (freiwillig)"), { target: { value: "work" } });
    apiFetch.mockResolvedValue(view({ rsvp: "declined", reason_category: "work" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Absage bestätigen" }));
    });
    expect(apiFetch).toHaveBeenLastCalledWith("/api/public/event-rsvp/answer", {
      method: "POST", body: JSON.stringify({ token: "abc123abc123", rsvp: "declined", reason_category: "work" }),
    });
    expect(screen.getByText("Du bist abgemeldet.")).toBeInTheDocument();
    expect(screen.getByText("Grund: Beruf/Schule")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Antwort ändern" })).toBeInTheDocument();
  });

  it("ungültiger Link: neutrale Meldung", async () => {
    window.history.replaceState(null, "", "/termin#token=abc123abc123");
    apiFetch.mockRejectedValue(new ApiError("invalid", "backend", 404, { code: "link_invalid", message: "x" }));
    await act(async () => {
      render(<EventRsvpPage />);
    });
    expect(screen.getByText("Dieser Link ist nicht mehr gültig.")).toBeInTheDocument();
    // Neutral: weder Organisation noch Termin
    expect(screen.queryByText("Organisation Muster")).toBeNull();
  });

  it("abgesagter Termin: Hinweis ohne Knöpfe", async () => {
    window.history.replaceState(null, "", "/termin#token=abc123abc123");
    apiFetch.mockResolvedValue(view({ state: "cancelled" }));
    await act(async () => {
      render(<EventRsvpPage />);
    });
    expect(screen.getByText("Dieser Termin wurde abgesagt.")).toBeInTheDocument();
    expect(screen.getByText("Du musst nichts tun.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ich komme" })).toBeNull();
  });

  it("ohne Token: ungültig, ohne Anfrage", async () => {
    await act(async () => {
      render(<EventRsvpPage />);
    });
    expect(apiFetch).not.toHaveBeenCalled();
    expect(screen.getByText("Dieser Link ist nicht mehr gültig.")).toBeInTheDocument();
  });

  it("nach dem Anmeldeschluss: Hinweis, keine Knöpfe", async () => {
    window.history.replaceState(null, "", "/termin#token=abc123abc123");
    apiFetch.mockResolvedValue(view({ state: "deadline", deadline_at: "2999-03-18T12:00:00+01:00", rsvp: "accepted" }));
    await act(async () => {
      render(<EventRsvpPage />);
    });
    expect(screen.getByText(/Rückmeldung nicht mehr möglich/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ich komme" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Antwort ändern" })).toBeNull();
    expect(screen.getByText("Du bist angemeldet.")).toBeInTheDocument();
  });

  it("zu viele Abrufe beim Öffnen: Meldung statt endlosem «Lädt»", async () => {
    window.history.replaceState(null, "", "/termin#token=abc123abc123");
    apiFetch.mockRejectedValue(new ApiError("limit", "backend", 429, { code: "rate_limited", message: "x" }));
    await act(async () => {
      render(<EventRsvpPage />);
    });
    expect(screen.queryByText("Termin wird geladen …")).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/Zu viele Versuche\.\s*Bitte warte ein paar Minuten\./);
  });
});
