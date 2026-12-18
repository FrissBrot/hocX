"use client";

import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import type { CloseCheckController } from "@/components/protocol/close-check/use-close-check";

// Bestätigung «Auch vertrauliche Blöcke prüfen?» (Design Nr. 23), in derselben Optik wie die Assistent-Karte
// «Mit vertraulichen Inhalten fragen?» (Nr. 13). Vertrauliche Blöcke gehen nie ungefragt an die KI (Konzept
// §3/§9): sie werden standardmässig übersprungen und nur mit Bestätigung je Prüfung anonymisiert mitgeprüft.
// Die Karte erscheint nur, wenn die KI-Stufe (D3) betroffene Blöcke meldet und die Person bestätigen darf
// (Recht «assistant.data», Freigabe «vertraulich», zweiter Faktor, Opt-in der Organisation). Ohne diese
// Angaben zeigt die Oberfläche nichts davon.

type Props = { check: CloseCheckController };

export function CloseCheckConfidential({ check }: Props) {
  const t = useTranslations("protocols.editor.closeCheck.confidential");
  const result = check.state.result;
  const ai = result?.ai;
  if (!ai) return null;

  const count = ai.confidential_blocks ?? 0;

  // Nach der Bestätigung: ruhige Zeile statt Karte.
  if (ai.confidential_included) {
    return (
      <p className="close-check-confidential-done" role="status">
        <ActionIcon name="lock" />
        <span>{t("done", { count })}</span>
      </p>
    );
  }

  // Karte nur zeigen, wenn die Person bestätigen darf und wirklich Blöcke betroffen sind.
  if (!ai.can_include_confidential || count <= 0 || check.confidential.dismissed) return null;

  const busy = check.refreshing;
  return (
    <section className="close-check-confidential" aria-label={t("title")}>
      <div className="close-check-confidential-head">
        <ActionIcon name="lock" />
        <strong>{t("title")}</strong>
      </div>
      <p>{t("intro", { count })}</p>
      <p className="close-check-confidential-privacy">{t("privacy")}</p>
      {ai.confidential_expired ? (
        <p className="close-check-confidential-expired" role="status">{t("expired")}</p>
      ) : null}
      <div className="close-check-confidential-actions">
        <button type="button" className="button-secondary" disabled={busy} onClick={() => void check.includeConfidential()}>
          {t("confirm")}
        </button>
        <button type="button" className="button-ghost" disabled={busy} onClick={() => check.dismissConfidential()}>
          {t("decline")}
        </button>
      </div>
    </section>
  );
}
