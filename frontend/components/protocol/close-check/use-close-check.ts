"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { useToast } from "@/contexts/toast-context";
import { ApiError } from "@/lib/api/client";
import {
  isUnavailable, loadMuted, runCloseCheck, saveDecision, saveMuted, undoDecision,
  type CloseCheckFinding, type CloseCheckResult,
} from "@/lib/close-check/api";

// Zustand des Abschluss-Checks eines Protokolls (Dialog «Protokoll abschliessen» und Seitenbereich
// «Protokoll prüfen» teilen ihn). Der Check blockiert nie: «unavailable» (kein Recht, abgeschlossen) und
// «error» lassen den Aufrufer die Hinweise einfach weglassen. Ignorieren und Übernehmen ändern die Liste
// lokal (keine neue Prüfung, damit die Zähler nur echte Anzeigen zählen); Rückgängig rechnet neu.

export type CloseCheckState =
  | { status: "loading"; result: null }
  | { status: "unavailable" | "error"; result: null }
  | { status: "ready"; result: CloseCheckResult };

export type CloseCheckController = ReturnType<typeof useCloseCheck>;

export function useCloseCheck(protocolId: string, enabled: boolean) {
  const t = useTranslations("protocols.editor.closeCheck");
  const showToast = useToast();
  const [state, setState] = useState<CloseCheckState>({ status: "loading", result: null });
  const [refreshing, setRefreshing] = useState(false);
  const [muted, setMuted] = useState<string[]>([]);
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  // «Vertrauliche Blöcke mitprüfen?» (Nr. 23): je Prüfung, nie dauerhaft. «dismissed» blendet die Karte für
  // diesen Lauf aus; eine neue Prüfung («Nochmals prüfen») verlangt die Bestätigung wieder.
  const [confidential, setConfidential] = useState<{ dismissed: boolean }>({ dismissed: false });
  const requestRef = useRef(0);

  const run = useCallback(async (opts: { include: boolean }) => {
    const request = ++requestRef.current;
    setRefreshing(true);
    try {
      const result = await runCloseCheck(protocolId, opts.include ? { includeConfidential: true } : undefined);
      if (request === requestRef.current) setState({ status: "ready", result });
    } catch (error) {
      if (request === requestRef.current) setState({ status: isUnavailable(error) ? "unavailable" : "error", result: null });
    } finally {
      if (request === requestRef.current) setRefreshing(false);
    }
  }, [protocolId]);

  const refresh = useCallback(async () => {
    setConfidential({ dismissed: false });
    await run({ include: false });
  }, [run]);

  useEffect(() => {
    if (!enabled) return;
    setState({ status: "loading", result: null });
    setConfidential({ dismissed: false });
    void run({ include: false });
    void loadMuted().then(setMuted).catch(() => undefined);
    return () => {
      requestRef.current += 1;
    };
  }, [enabled, run]);

  function mark(key: string, on: boolean) {
    setBusy((current) => {
      const next = new Set(current);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });
  }

  function remove(key: string, decided?: { decision: "ignored" | "accepted"; finding: CloseCheckFinding }) {
    setState((current) => {
      if (current.status !== "ready") return current;
      const findings = current.result.findings.filter((item) => item.key !== key);
      const counts = {
        incomplete: findings.filter((item) => item.group === "incomplete").length,
        suggestion: findings.filter((item) => item.group === "suggestion").length,
      };
      if (!decided || decided.decision !== "ignored") return { status: "ready", result: { ...current.result, findings, counts } };
      const row = {
        key, rule: decided.finding.rule, excerpt: decided.finding.excerpt, decision: "ignored" as const, decided_by: null,
        decided_at: new Date().toISOString(), content_hash: decided.finding.content_hash,
      };
      return {
        status: "ready",
        result: { ...current.result, findings, counts, decided: [...current.result.decided, row], ignored_count: current.result.ignored_count + 1 },
      };
    });
  }

  function failure(error: unknown) {
    const detail = error instanceof ApiError ? (error.detail as { code?: string } | undefined) : undefined;
    if (detail?.code === "finding_changed" || detail?.code === "protocol_closed") {
      showToast(t("toast.changed"), "info");
      void refresh();
      return;
    }
    showToast(error instanceof Error && error.message ? error.message : t("toast.failed"), "error");
  }

  /** Hinweis ignorieren; Toast mit «Rückgängig». */
  async function ignore(finding: CloseCheckFinding) {
    if (busy.has(finding.key)) return;
    mark(finding.key, true);
    try {
      await saveDecision(protocolId, finding, "ignored");
      remove(finding.key, { decision: "ignored", finding });
      showToast(t("toast.ignored"), "info", { action: { label: t("undo"), onClick: () => void undo(finding.key) } });
    } catch (error) {
      failure(error);
    } finally {
      mark(finding.key, false);
    }
  }

  /** Entscheid zurücknehmen: der Hinweis kommt mit der neuen Prüfung zurück. */
  async function undo(key: string) {
    if (busy.has(key)) return;
    mark(key, true);
    try {
      await undoDecision(protocolId, key);
      await refresh();
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) await refresh();
      else failure(error);
    } finally {
      mark(key, false);
    }
  }

  /**
   * Hinweis übernehmen: erst als «übernommen» vermerken (solange der Hinweis noch aktuell ist), dann
   * über den vorhandenen Weg ausführen. Scheitert das Ausführen, wird der Vermerk zurückgenommen.
   * Gibt das Ergebnis von ``act`` zurück (null = nicht ausgeführt).
   */
  async function accept<T>(finding: CloseCheckFinding, act: () => Promise<T>): Promise<T | null> {
    if (busy.has(finding.key)) return null;
    mark(finding.key, true);
    try {
      try {
        await saveDecision(protocolId, finding, "accepted");
      } catch (error) {
        failure(error);
        return null;
      }
      try {
        const result = await act();
        remove(finding.key, { decision: "accepted", finding });
        return result;
      } catch (error) {
        await undoDecision(protocolId, finding.key).catch(() => undefined);
        showToast(error instanceof Error && error.message ? error.message : t("toast.failed"), "error");
        return null;
      }
    } finally {
      mark(finding.key, false);
    }
  }

  async function setMutedRules(next: string[], toastKey: "toast.muted" | null) {
    const before = muted;
    setMuted(next);
    try {
      await saveMuted(next);
      if (toastKey) showToast(t(toastKey), "info", { action: { label: t("undo"), onClick: () => void setMutedRules(before, null) } });
      await refresh();
    } catch (error) {
      setMuted(before);
      failure(error);
    }
  }

  /** Vertrauliche Blöcke mitprüfen (Nr. 23): bestätigt je Prüfung, prüft erneut inkl. vertraulicher Blöcke. */
  async function includeConfidential() {
    setConfidential({ dismissed: false });
    await run({ include: true });
  }

  /** Bestätigung ablehnen: die Karte verschwindet für diesen Lauf, die Blöcke bleiben still übersprungen. */
  function dismissConfidential() {
    setConfidential({ dismissed: true });
  }

  return {
    state, refreshing, muted, busy, confidential, refresh, ignore, undo, accept,
    includeConfidential, dismissConfidential,
    mute: (rule: string) => setMutedRules([...new Set([...muted, rule])], "toast.muted"),
    unmute: (rule: string) => setMutedRules(muted.filter((item) => item !== rule), null),
  };
}
