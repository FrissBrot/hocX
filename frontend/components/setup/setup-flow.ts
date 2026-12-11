"use client";

import { useCallback, useMemo, useRef, useState } from "react";

import { ApiError, browserApiFetch } from "@/lib/api/client";
import type { SetupGroup, SetupState, SetupStep, SetupStepKey, SetupStepStatus } from "@/types/api";

/**
 * Ablauf des Einrichtungs-Assistenten (Desktop und mobil teilen ihn): welcher Schritt offen ist,
 * Schritt setzen (PUT /api/setup/steps/{key}), weiter zum nächsten offenen Schritt. Der Katalog
 * und die Zustände kommen ausschliesslich vom Backend (GET /api/setup), das Frontend hält keinen
 * eigenen Katalog.
 */

export const SETUP_GROUPS: SetupGroup[] = ["org", "people", "meet", "files", "modules", "safe", "me"];

export type SetupView = "welcome" | "step" | "done";

/** Schritte, deren Kurzbeschreibung Bussen nennt: ohne Bussen-System (1.15) die Variante «descNoFines». */
const FINES_DESC_STEPS = new Set<SetupStepKey>(["finance", "kasse"]);

/** Übersetzungs-Key der Kurzbeschreibung eines Schritts (Namensraum «setup»). */
export function setupStepDescKey(key: SetupStepKey, showsFines: boolean): string {
  return !showsFines && FINES_DESC_STEPS.has(key) ? `steps.${key}.descNoFines` : `steps.${key}.desc`;
}

/** Code eines Backend-Fehlers ({detail: {code}}), sonst null. */
export function apiErrorCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = error.detail as { code?: unknown } | undefined;
  return detail && typeof detail.code === "string" ? detail.code : null;
}

/** Schritte in Anzeige-Reihenfolge (Gruppen wie im Katalog), ohne gesperrte (nicht im Abo). */
export function actionableSteps(state: SetupState): SetupStep[] {
  const order = new Map(SETUP_GROUPS.map((group, index) => [group, index]));
  return state.steps
    .map((step, index) => ({ step, index }))
    .filter(({ step }) => step.feature_state !== "locked")
    .sort((a, b) => (order.get(a.step.group) ?? 99) - (order.get(b.step.group) ?? 99) || a.index - b.index)
    .map(({ step }) => step);
}

export function lockedSteps(state: SetupState): SetupStep[] {
  return state.steps.filter((step) => step.feature_state === "locked");
}

/** Nächster offener Schritt NACH `current` (kein Umlauf: am Ende folgt der Abschluss). */
export function nextOpenKey(steps: SetupStep[], current: SetupStepKey | null): SetupStepKey | null {
  const start = current ? steps.findIndex((step) => step.key === current) + 1 : 0;
  return steps.slice(start).find((step) => step.status === "open")?.key ?? null;
}

/** Erster offener oder übersprungener Schritt (Abschluss: «Übersprungenes jetzt erledigen»). */
export function firstUnfinishedKey(steps: SetupStep[]): SetupStepKey | null {
  return steps.find((step) => step.status === "open" || step.status === "skipped")?.key ?? null;
}

export function initialView(state: SetupState, requested: SetupStepKey | null): { view: SetupView; key: SetupStepKey | null } {
  const steps = actionableSteps(state);
  if (requested && steps.some((step) => step.key === requested)) return { view: "step", key: requested };
  if (state.welcome_pending) return { view: "welcome", key: nextOpenKey(steps, null) };
  const key = nextOpenKey(steps, null);
  return key ? { view: "step", key } : { view: "done", key: null };
}

export function useSetupFlow(initialState: SetupState, requestedStep: SetupStepKey | null) {
  const [state, setState] = useState(initialState);
  const start = useMemo(() => initialView(initialState, requestedStep), [initialState, requestedStep]);
  const [view, setView] = useState<SetupView>(start.view);
  const [currentKey, setCurrentKey] = useState<SetupStepKey | null>(start.key);
  const [history, setHistory] = useState<SetupStepKey[]>([]);
  const welcomeMarked = useRef(!initialState.welcome_pending);
  const finishMarked = useRef(false);

  const steps = useMemo(() => actionableSteps(state), [state]);
  const current = steps.find((step) => step.key === currentKey) ?? null;

  const refresh = useCallback(async () => {
    const next = await browserApiFetch<SetupState>("/api/setup");
    setState(next);
    return next;
  }, []);

  const markWelcomeSeen = useCallback(async () => {
    if (welcomeMarked.current) return;
    welcomeMarked.current = true;
    try {
      await browserApiFetch("/api/setup/welcome-seen", { method: "POST" });
    } catch {
      welcomeMarked.current = false;
    }
  }, []);

  const finish = useCallback(async () => {
    setView("done");
    setCurrentKey(null);
    if (finishMarked.current) return;
    finishMarked.current = true;
    try {
      await browserApiFetch("/api/setup/finish", { method: "POST" });
    } catch {
      finishMarked.current = false;
    }
  }, []);

  const goTo = useCallback(
    (key: SetupStepKey) => {
      void markWelcomeSeen();
      setHistory((previous) => (currentKey && currentKey !== key ? [...previous, currentKey] : previous));
      setCurrentKey(key);
      setView("step");
    },
    [currentKey, markWelcomeSeen]
  );

  /** Ohne Schreiben weiter (Zustand neu laden, nächster offener Schritt oder Abschluss). */
  const advance = useCallback(async () => {
    let fresh = state;
    try {
      fresh = await refresh();
    } catch {
      // Weiter mit dem bekannten Stand; der nächste Aufruf lädt neu.
    }
    const nextKey = nextOpenKey(actionableSteps(fresh), currentKey);
    if (nextKey) goTo(nextKey);
    else await finish();
  }, [currentKey, finish, goTo, refresh, state]);

  /** Schritt setzen (erledigt/übersprungen) und weiter. Wirft bei Fehlern (Aufrufer zeigt Toast). */
  const complete = useCallback(
    async (status: Exclude<SetupStepStatus, "open" | "not_needed"> = "done") => {
      if (!current) return;
      // Aus den Daten erledigt: nichts von Hand setzen («erledigt» bleibt erledigt)
      if (!(status === "done" && current.status === "done")) {
        await browserApiFetch(`/api/setup/steps/${current.key}`, { method: "PUT", body: JSON.stringify({ status }) });
      }
      await advance();
    },
    [advance, current]
  );

  const back = useCallback(() => {
    setHistory((previous) => {
      const last = previous[previous.length - 1];
      if (last) {
        setCurrentKey(last);
        setView("step");
      } else {
        setView("welcome");
      }
      return previous.slice(0, -1);
    });
  }, []);

  const startWizard = useCallback(() => {
    void markWelcomeSeen();
    const key = nextOpenKey(steps, null) ?? steps[0]?.key ?? null;
    if (key) {
      setCurrentKey(key);
      setView("step");
    } else {
      void finish();
    }
  }, [finish, markWelcomeSeen, steps]);

  return {
    state,
    steps,
    locked: lockedSteps(state),
    view,
    current,
    canGoBack: view === "step",
    refresh,
    goTo,
    advance,
    complete,
    back,
    finish,
    startWizard,
    markWelcomeSeen,
  };
}

export type SetupFlow = ReturnType<typeof useSetupFlow>;
