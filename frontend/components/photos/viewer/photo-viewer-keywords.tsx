"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import type { StoredFileKeywords } from "@/components/files/file-keywords";
import { KeywordInput } from "@/components/ui/keyword-input";
import { LoadState } from "@/components/ui/load-state";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";

/**
 * Suchbegriffe (Keywords) in der Foto-Ansicht, eingeklappt unter den Tags: «Suchbegriffe (nur für die
 * Suche) · n». Lädt und speichert wie `FileKeywords` über /api/stored-files/{id}/keywords (Schreibrecht
 * aus der API); eigene Fassung, weil die eingeklappte Zeile die Anzahl braucht. Ohne Leserecht
 * erscheint nichts, ohne Schreibrecht nur lesend und nur, wenn es Begriffe gibt. Scheitert das Laden
 * (Netz, Server), erscheint ein Fehlerhinweis mit «Erneut laden» statt nichts (1.14).
 */
export function PhotoViewerKeywords({ fileId }: { fileId: string }) {
  const t = useTranslations("photos.viewer.keywords");
  const tKeywords = useTranslations("files.keywords");
  const regionId = useId();
  // Auf/zu bleibt beim Blättern erhalten
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<StoredFileKeywords | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  // Zähler für «Erneut laden»
  const [attempt, setAttempt] = useState(0);
  // Nur die jüngste Speicherung zählt (schnelles Tippen, Blättern)
  const saveIdRef = useRef(0);

  useEffect(() => {
    let cancelled = false;
    setState(null);
    setError(null);
    setLoadFailed(false);
    Promise.resolve()
      .then(() => browserApiFetch<StoredFileKeywords>(`/api/stored-files/${fileId}/keywords`))
      .then((data) => {
        if (cancelled) return;
        const valid = data && Array.isArray(data.keywords);
        setState(valid ? data : null);
        // Leere Antwort (null) ist kein Fehler: dann gibt es nichts anzuzeigen
        setLoadFailed(data != null && !valid);
      })
      .catch((failure: unknown) => {
        if (cancelled) return;
        setState(null);
        // Ohne Leserecht (4xx) bleibt der Bereich weg; nur Netz-/Serverfehler zeigen den Hinweis
        const status = (failure as { status?: number } | null)?.status;
        setLoadFailed(status === undefined || status >= 500);
      });
    return () => {
      cancelled = true;
    };
  }, [fileId, attempt]);

  if (!state && loadFailed) {
    return (
      <div className="photo-viewer-keywords" data-testid="file-keywords-load-failed">
        <LoadState failed={t("loadError")} onRetry={() => setAttempt((value) => value + 1)} />
      </div>
    );
  }
  if (!state) return null;
  if (!state.can_edit && state.keywords.length === 0) return null;

  async function save(next: string[]) {
    const previous = state;
    const saveId = ++saveIdRef.current;
    setState((current) => (current ? { ...current, keywords: next } : current));
    setSaving(true);
    setError(null);
    try {
      const saved = await browserApiFetch<StoredFileKeywords>(`/api/stored-files/${fileId}/keywords`, {
        method: "PATCH",
        body: JSON.stringify({ keywords: next }),
      });
      if (saved && Array.isArray(saved.keywords) && saveId === saveIdRef.current) setState(saved);
    } catch (failure) {
      if (saveId === saveIdRef.current) {
        setState(previous);
        setError(failure instanceof Error && failure.message ? failure.message : tKeywords("saveError"));
      }
    } finally {
      if (saveId === saveIdRef.current) setSaving(false);
    }
  }

  return (
    <div className="photo-viewer-keywords" data-testid="file-keywords">
      <div className="photo-viewer-keywords-head">
        <button type="button" className="photo-viewer-more" aria-expanded={open} aria-controls={regionId} onClick={() => setOpen((value) => !value)}>
          {open ? t("hide") : t("show", { count: state.keywords.length })}
        </button>
        {saving ? <span className="photo-viewer-section-status">{t("saving")}</span> : null}
      </div>
      <div id={regionId} className="photo-viewer-keywords-body" hidden={!open}>
        <KeywordInput
          value={state.keywords}
          onChange={(next) => void save(next)}
          label={t("inputLabel")}
          placeholder={t("placeholder")}
          readOnly={!state.can_edit}
        />
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <p className="photo-viewer-field-hint">{t("hint")}</p>
      </div>
    </div>
  );
}
