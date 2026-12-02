"use client";

import { useEffect } from "react";

import { markInboxSubjectSeen } from "@/lib/inbox/inbox-store";

/** Seite zeigt ein Subjekt (direkt oder über einen Link aus einer Benachrichtigung bzw. Mail, z. B.
 * /fines?fine=<id>): eigene ungelesene Benachrichtigungen dazu gelesen (1.11). Rendert nichts.
 * `fromQuery`: die ID steht im Query-Parameter; ohne ihn passiert nichts (die Liste allein zählt
 * nicht als geöffnet). */
export function InboxSubjectSeen({ type, subjectRef, fromQuery }: { type: string; subjectRef?: string; fromQuery?: string }) {
  useEffect(() => {
    const ref = fromQuery ? new URLSearchParams(window.location.search).get(fromQuery) : subjectRef;
    if (ref) markInboxSubjectSeen(type, ref);
  }, [type, subjectRef, fromQuery]);
  return null;
}
