"use client";

// Daten und Zähler des Reiters «Anwesenheit», getrennt vom Reiter selbst: der Termin-Dialog braucht
// sie sofort (Reiter-Zahl, Vorschlag Teilnehmeranzahl), lädt den Reiter (event-attendance-tab.tsx)
// aber erst nach, wenn er angezeigt wird (Bundle-Budget /events und /protocols/[id]).
import { useCallback, useEffect, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";
import type { EventAttendance } from "@/lib/attendance/api";
import { formatTimeValue } from "@/lib/utils/time";

/** Anwesenheit eines Termins laden (Reiter im Termin-Dialog). null = lädt, false = Fehler. */
export function useEventAttendance(eventId: string | null, enabled: boolean) {
  const [data, setData] = useState<EventAttendance | null | false>(null);
  const load = useCallback(() => {
    if (!eventId || !enabled) return;
    browserApiFetch<EventAttendance>(`/api/events/${eventId}/attendance`)
      .then((loaded) => setData(loaded))
      .catch(() => setData(false));
  }, [eventId, enabled]);
  useEffect(() => {
    setData(null);
    load();
  }, [load]);
  return { data, setData, reload: load };
}

/** Zahl im Reiter «Anwesenheit»: Zusagen bzw. Anwesende von Eingeladenen, «aus» ohne Erfassung. */
export function attendanceTabCount(data: EventAttendance, offLabel: string): string {
  if (!data.attendance_enabled) return offLabel;
  const done = data.closed ? data.counts.present + data.counts.late : data.counts.accepted;
  return `${done}/${data.counts.invited}`;
}

/** Vorschlag für die Teilnehmeranzahl: Anwesende (inkl. verspätet) einer abgeschlossenen Anwesenheit. */
export function attendancePresentCount(data: EventAttendance | null | false): number | null {
  if (!data || !data.attendance_enabled || !data.closed) return null;
  return data.counts.present + data.counts.late;
}

/** Beginn des Termins in Ortszeit (Datum + Beginn, sonst Tagesanfang). */
export function eventStartsAt(eventDate: string, startTime: string | null): number {
  const time = formatTimeValue(startTime) || "00:00";
  return new Date(`${eventDate}T${time}:00`).getTime();
}
