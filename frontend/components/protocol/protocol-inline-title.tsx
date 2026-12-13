"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

type Props = {
  /** Gespeicherter Titel: Startwert des Felds, Vergleich «unverändert» */
  title: string;
  /** Bearbeiten erlaubt (Recht, Protokollstatus, keine fremde Sperre) */
  canEdit: boolean;
  editing: boolean;
  onEditingChange: (editing: boolean) => void;
  /** Speichert den neuen Titel; false = fehlgeschlagen, das Feld bleibt offen */
  onSave: (title: string) => Promise<boolean>;
  inputClassName: string;
  /** aria-label des Eingabefelds */
  inputLabel: string;
  /** aria-label des Knopfs, der das Bearbeiten startet */
  triggerLabel: string;
  /** Sichtbarer Titel (ohne Recht ohne Knopf) */
  children: ReactNode;
  /** Hülle um den Titel ausserhalb des Bearbeitens (z. B. die Überschrift); das Feld steht ohne sie */
  wrap?: (content: ReactNode) => ReactNode;
};

/**
 * Titel, der sich am Ort bearbeiten lässt (1.16): Klick, Enter oder F2 auf dem Titel öffnet das
 * Feld; Enter und Verlassen speichern, Escape bricht ab. Ein leerer oder unveränderter Titel
 * speichert nichts (der bisherige bleibt). Ohne Recht bleibt der Titel reiner Text.
 */
export function ProtocolInlineTitle({ title, canEdit, editing, onEditingChange, onSave, inputClassName, inputLabel, triggerLabel, children, wrap = (content) => content }: Props) {
  const [draft, setDraft] = useState(title);
  const [saving, setSaving] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  // Enter/Escape haben schon entschieden: das anschliessende Blur speichert nicht noch einmal
  const settledRef = useRef(false);
  // Nach Enter/Escape den Fokus zurück auf den Titel (Tastatur), nach Blur nicht
  const refocusRef = useRef(false);

  useEffect(() => {
    if (editing) {
      settledRef.current = false;
      setDraft(title);
      inputRef.current?.select();
    } else if (refocusRef.current) {
      refocusRef.current = false;
      triggerRef.current?.focus();
    }
    // Nur beim Wechsel des Modus; ein live geänderter Titel überschreibt den Entwurf nicht
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing]);

  async function commit(refocus: boolean) {
    const next = draft.trim();
    if (!next || next === title) {
      settledRef.current = true;
      refocusRef.current = refocus;
      onEditingChange(false);
      return;
    }
    setSaving(true);
    const ok = await onSave(next);
    setSaving(false);
    if (ok) {
      settledRef.current = true;
      refocusRef.current = refocus;
      onEditingChange(false);
    } else {
      // Fehler meldet der Aufrufer (Toast); das Feld bleibt mit dem Entwurf offen
      settledRef.current = false;
      if (refocus) inputRef.current?.focus();
    }
  }

  if (editing) {
    return (
      <input
        ref={inputRef}
        className={inputClassName}
        value={draft}
        maxLength={200}
        aria-label={inputLabel}
        data-inline-title=""
        disabled={saving}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={() => {
          if (!settledRef.current && !saving) void commit(false);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            settledRef.current = true;
            void commit(true);
          } else if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            settledRef.current = true;
            refocusRef.current = true;
            setDraft(title);
            onEditingChange(false);
          }
        }}
      />
    );
  }
  if (!canEdit) return <>{wrap(children)}</>;
  return <>{wrap(
    <button
      ref={triggerRef}
      type="button"
      className="protocol-inline-title"
      aria-label={triggerLabel}
      title={triggerLabel}
      onClick={() => onEditingChange(true)}
      onKeyDown={(event) => {
        if (event.key === "F2") {
          event.preventDefault();
          onEditingChange(true);
        }
      }}
    >
      {children}
    </button>
  )}</>;
}
