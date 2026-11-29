"use client";

import { useTranslations } from "next-intl";

import { CopyField } from "@/components/ui/copy-field";

/**
 * Zentrale Connector-URL (Entscheid 1) zum Kopieren und kurze Anleitung, wie man sie in Claude
 * einträgt. `pending`: Hinweis, dass eine neue Verbindung 30 Minuten lang verbunden werden kann.
 */
export function ConnectorHowTo({ connectorUrl, pending = false }: { connectorUrl: string | null; pending?: boolean }) {
  const t = useTranslations("claudeAccess.howTo");
  // Ohne eingerichteten Connector (connector_url null) gibt es nichts einzutragen
  if (!connectorUrl) return null;
  return (
    <div className="section-stack claude-howto">
      {pending ? <p>{t("pendingIntro")}</p> : null}
      <div className="field-stack">
        <span className="field-label">{t("urlLabel")}</span>
        <CopyField label={t("urlLabel")} value={connectorUrl} />
        <span className="field-help">{t("urlHelp")}</span>
      </div>
      <ol className="claude-howto-steps">
        <li>{t("step1")}</li>
        <li>{t("step2")}</li>
        <li>{t("step3")}</li>
        <li>{t("step4")}</li>
      </ol>
      <p className="field-help">{t("teamHint")}</p>
    </div>
  );
}
