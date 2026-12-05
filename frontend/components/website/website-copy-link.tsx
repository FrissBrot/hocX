"use client";

import { useState } from "react";

// «Link kopieren» der Sicherheitsseite: kopiert die Adresse der aktuellen Seite (ohne Anker) in die
// Zwischenablage. Die Rückmeldung steht in einer aria-live-Zone; Texte gibt die Seite mit.
export function WebsiteCopyLink({ label, copiedLabel, failedLabel }: Readonly<{ label: string; copiedLabel: string; failedLabel: string }>) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  async function copy() {
    try {
      const url = new URL(window.location.href);
      url.hash = "";
      await navigator.clipboard.writeText(url.toString());
      setState("copied");
    } catch {
      setState("failed");
    }
  }

  return (
    <span className="ws-sec-copy">
      <button type="button" className="ws-button ws-button-outline" onClick={() => void copy()}>
        {label}
      </button>
      <span className="ws-muted ws-sec-small" aria-live="polite">
        {state === "copied" ? copiedLabel : state === "failed" ? failedLabel : ""}
      </span>
    </span>
  );
}
