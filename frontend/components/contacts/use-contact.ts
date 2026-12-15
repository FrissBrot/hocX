"use client";

import { useCallback, useEffect, useState } from "react";

import { browserApiFetch } from "@/lib/api/client";
import { isContactMfaError, type PersonContact } from "@/lib/contacts/contact-format";

export type ContactLoad =
  | { state: "loading" }
  | { state: "ready"; contact: PersonContact }
  | { state: "mfa" }
  | { state: "failed" };

/**
 * Kontaktdaten laden (GET `basePath`): `/api/participants/{id}/contact` (Recht
 * participants.contact_details und MFA-Nachweis der Sitzung) bzw. `/api/users/me/contact` (eigene).
 * 403 `contact_details_mfa_required` ergibt den Zustand «mfa» (Hinweis mit Step-up statt Daten);
 * ohne `enabled` wird nichts geladen (kein Aufruf ohne Recht).
 */
export function useContact(basePath: string, enabled = true) {
  const [load, setLoad] = useState<ContactLoad>({ state: "loading" });

  const reload = useCallback(async () => {
    try {
      const contact = await browserApiFetch<PersonContact>(basePath);
      setLoad({ state: "ready", contact });
      return true;
    } catch (error) {
      setLoad(isContactMfaError(error) ? { state: "mfa" } : { state: "failed" });
      return false;
    }
  }, [basePath]);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    browserApiFetch<PersonContact>(basePath)
      .then((contact) => { if (!cancelled) setLoad({ state: "ready", contact }); })
      .catch((error: unknown) => { if (!cancelled) setLoad(isContactMfaError(error) ? { state: "mfa" } : { state: "failed" }); });
    return () => { cancelled = true; };
  }, [basePath, enabled]);

  const set = useCallback((contact: PersonContact) => setLoad({ state: "ready", contact }), []);

  return { load, reload, set };
}
