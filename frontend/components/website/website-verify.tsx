import { useTranslations } from "next-intl";

import type { FeatureAvailability } from "@/lib/website/facts";

// Abschnitt «Echtheitsprüfung». Fakten (docs-site/docs/technik/dokument-engine.md, Abschnitt
// «Echtheitsprüfung», abgabebox-frontend/messages/*/abgabebox.json verify.*):
// - Jedes exportierte PDF bekommt vorab eine Dokument-ID; hocX speichert den SHA-256 der
//   ausgelieferten Datei im Dokumentenregister. Prüfvermerk mit Link, Kurz-ID und QR-Code am Ende
//   (Standard an, im Brand-Profil abschaltbar - prüfbar bleibt das PDF trotzdem).
// - Prüfseite /verify (DOCUMENT_VERIFY_BASE_URL): der Browser berechnet den Fingerabdruck, die Datei
//   wird nicht hochgeladen; weder Hash noch IP werden gespeichert.
// - Ergebnisse: Original, neu gespeichert (Text unverändert), verändert (Seiten), nicht gefunden,
//   neuere Version (nur Protokolle, mit Freigabe). Name/Logo nur mit Freigabe, «Verifizierte
//   Organisation» nach Bestätigung durch hocX, eigene Prüf-Domain als Feature verify_domain.
// - Bewusst keine digitale Signatur: die Website sagt «Fingerabdruck», nie «signiert».
// Mockup dekorativ (aria-hidden), QR-Code nur gezeichnet (kein echter Code).

export const VERIFY_DOMAIN_FEATURE = "verify_domain";

const HOW = ["how1", "how2", "how3"] as const;
const RESULTS = [
  { key: "original", tone: "ok" },
  { key: "resaved", tone: "info" },
  { key: "modified", tone: "warn" },
  { key: "newer", tone: "info" },
  { key: "notFound", tone: "bad" },
] as const;
const TRUST = ["trust1", "trust2", "trust3", "trust4"] as const;
const FIELDS = ["Type", "Title", "Status", "Version", "Created"] as const;

// Gezeichneter QR-Code (21 × 21 Module): drei Suchmuster und ein festes Füllmuster.
const QR_SIZE = 21;
function qrPath(): string {
  const parts: string[] = [];
  const finder = (x: number, y: number) => x < 7 && y < 7 && (x === 0 || x === 6 || y === 0 || y === 6 || (x >= 2 && x <= 4 && y >= 2 && y <= 4));
  for (let y = 0; y < QR_SIZE; y += 1) {
    for (let x = 0; x < QR_SIZE; x += 1) {
      const inTopLeft = x < 8 && y < 8;
      const inTopRight = x >= QR_SIZE - 8 && y < 8; // i18n-ok: Rechnung, kein Text
      const inBottomLeft = x < 8 && y >= QR_SIZE - 8;
      let on: boolean;
      if (inTopLeft) on = finder(x, y);
      else if (inTopRight) on = finder(x - (QR_SIZE - 7), y);
      else if (inBottomLeft) on = finder(x, y - (QR_SIZE - 7));
      else on = (x * 7 + y * 13 + x * y) % 5 < 2;
      if (on) parts.push(`M${x} ${y}h1v1h-1z`);
    }
  }
  return parts.join("");
}
const QR_PATH = qrPath();

function QrArt() {
  return (
    <svg className="ws-qr" viewBox={`-1 -1 ${QR_SIZE + 2} ${QR_SIZE + 2}`} focusable="false">
      <path d={QR_PATH} />
    </svg>
  );
}

export function WebsiteVerify({ verifyUrl, domainAvailability }: Readonly<{ verifyUrl: string | null; domainAvailability: FeatureAvailability }>) {
  const t = useTranslations("website.verify");
  const trust = domainAvailability.kind === "unavailable" ? TRUST.filter((key) => key !== "trust3") : TRUST;
  return (
    <>
      <div className="ws-tour-panel">
        <div className="ws-tour-copy">
          <p className="ws-lead">{t("text")}</p>
          <ol className="ws-verify-how">
            {HOW.map((key, index) => (
              <li key={key}>
                <span className="ws-verify-how-num" aria-hidden="true">
                  {index + 1}
                </span>
                <span className="ws-ui-stack">
                  <strong>{t(`${key}Title`)}</strong>
                  <span className="ws-muted">{t(`${key}Text`)}</span>
                </span>
              </li>
            ))}
          </ol>
          {verifyUrl ? (
            <a href={verifyUrl} className="ws-text-link">
              {t("open")}
            </a>
          ) : null}
        </div>
        <div className="ws-tour-visual" aria-hidden="true">
          <div className="ws-verify-visual">
            <div className="ws-paper ws-verify-paper">
              <span className="ws-paper-header ws-muted">
                <span>{t("mock.org")}</span>
                <span>{t("mock.page")}</span>
              </span>
              <span className="ws-paper-line" />
              <span className="ws-paper-line ws-paper-line-short" />
              <span className="ws-paper-line" />
              <span className="ws-paper-line ws-paper-line-short" />
              <span className="ws-paper-table" />
              <span className="ws-paper-line" />
              <span className="ws-paper-line" />
              <span className="ws-paper-line ws-paper-line-short" />
              <span className="ws-verify-note">
                <QrArt />
                <span className="ws-ui-stack">
                  <span className="ws-small ws-strong">{t("mock.noteTitle")}</span>
                  <span className="ws-mono ws-muted">{t("mock.noteUrl")}</span>
                  <span className="ws-mono ws-muted">{t("mock.noteId")}</span>
                </span>
              </span>
            </div>
            <div className="ws-tour-stack">
              <div className="ws-ui ws-ui-pad ws-ui-stack">
                <span className="ws-ui-row">
                  <span className="ws-chip ws-chip-ok">{t("mock.resultChip")}</span>
                  <span className="ws-chip ws-chip-info">{t("mock.verifiedBadge")}</span>
                </span>
                <strong className="ws-verify-ok">{t("mock.resultTitle")}</strong>
                <span className="ws-small">{t("mock.resultText")}</span>
                <span className="ws-rule" />
                {FIELDS.map((field) => (
                  <span key={field} className="ws-ui-row ws-ui-row-between ws-small">
                    <span className="ws-muted">{t(`mock.field${field}`)}</span>
                    <strong>{t(`mock.field${field}Value`)}</strong>
                  </span>
                ))}
              </div>
              <div className="ws-ui ws-ui-pad ws-ui-row">
                <span className="ws-chip ws-chip-warn">{t("mock.modifiedChip")}</span>
                <span className="ws-small">{t("mock.modifiedText")}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="ws-verify-results-head">
        <h3 className="ws-h3">{t("resultsTitle")}</h3>
        <p className="ws-muted">{t("resultsLead")}</p>
      </div>
      <ul className="ws-verify-results">
        {RESULTS.map((result) => (
          <li key={result.key} className="ws-card ws-verify-result">
            <span className={`ws-chip ws-chip-${result.tone}`}>{t(`results.${result.key}.label`)}</span>
            <p className="ws-muted">{t(`results.${result.key}.text`)}</p>
          </li>
        ))}
      </ul>

      <div className="ws-card ws-verify-trust">
        <ul className="ws-checklist">
          {trust.map((key) => (
            <li key={key}>
              <span className="ws-check" aria-hidden="true">
                ✓
              </span>
              <span>
                {t(key)}
                {key === "trust3" && domainAvailability.kind === "plan" ? (
                  <>
                    {" "}
                    <span className="ws-chip ws-chip-info">{t("availableFrom", { plan: domainAvailability.plan })}</span>
                  </>
                ) : null}
                {key === "trust3" && domainAvailability.kind === "addon" ? (
                  <>
                    {" "}
                    <span className="ws-chip ws-chip-info">{t("addon")}</span>
                  </>
                ) : null}
              </span>
            </li>
          ))}
        </ul>
        <p className="ws-muted ws-small ws-verify-note-text">{t("honest")}</p>
      </div>
    </>
  );
}
