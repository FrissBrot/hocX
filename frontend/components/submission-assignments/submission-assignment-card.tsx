"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { doneNoun, doneTotal } from "@/lib/submissions/display";
import { missingCount, nextClosesInDays, swissTodayIso } from "@/lib/submissions/outstanding";
import type { AssignmentSummary, SubmissionAssignment } from "@/types/api";

const IMAGE_TYPE = /^(image\/|\.?(jpe?g|png|gif|webp|heic|heif|tiff?)$)/i;

type Kind = "image" | "doc" | "list" | "one";

function assignmentKind(assignment: Pick<SubmissionAssignment, "source_type" | "allowed_file_types">): Kind {
  if (assignment.source_type === "manual") return "one";
  if (assignment.allowed_file_types.length > 0 && assignment.allowed_file_types.every((type) => IMAGE_TYPE.test(type))) return "image";
  return assignment.source_type === "list" ? "list" : "doc";
}

/** Symbol links neben dem Titel: Fotos, Dokumente, Liste oder Einzelabgabe (Design «Abgaben neu»). */
export function AssignmentKindIcon({ assignment }: { assignment: Pick<SubmissionAssignment, "source_type" | "allowed_file_types"> }) {
  const kind = assignmentKind(assignment);
  return (
    <span className={`subm-kind-icon subm-kind-icon-${kind}`} aria-hidden="true">
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
        {kind === "image" ? (
          <>
            <rect x="3.5" y="5" width="17" height="14" rx="2" />
            <circle cx="9" cy="10" r="1.6" />
            <path d="M20.5 16l-5-5-8.5 8" />
          </>
        ) : kind === "list" ? (
          <>
            <path d="M9 6.5h11M9 12h11M9 17.5h11" />
            <path d="M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01" />
          </>
        ) : kind === "one" ? (
          <>
            <path d="M12 15V4.5M7.5 9 12 4.5 16.5 9" />
            <path d="M4.5 15v3a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-3" />
          </>
        ) : (
          <>
            <path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-10z" />
            <path d="M14 3.5v5h5M8.5 13h7M8.5 16.5h5" />
          </>
        )}
      </svg>
    </span>
  );
}

/** Fortschritt «1 von 9» mit Balken (Übersicht und Detailseite). */
export function SubmissionProgress({ summary, large = false }: { summary: AssignmentSummary | undefined; large?: boolean }) {
  const t = useTranslations("submissionAssignments");
  const counts = doneTotal(summary);
  const pct = counts && counts.total ? Math.min(100, (counts.done / counts.total) * 100) : 0;
  return (
    <div className={large ? "subm-progress subm-progress-large" : "subm-progress"}>
      <div className="subm-progress-bar" aria-hidden="true">
        <i style={{ width: `${pct}%` }} />
      </div>
      <span className="subm-progress-count num">
        {counts ? t.rich("display.countOf", { done: counts.done, total: counts.total, strong: (chunks) => <strong>{chunks}</strong> }) : "–"}
      </span>
    </div>
  );
}

type Props = {
  assignment: SubmissionAssignment;
  summary: AssignmentSummary | undefined;
  /** «Für wen · Wann» (lib/submissions/display) */
  line: string;
  canManage: boolean;
  /** Öffentliche Adresse, null = nur intern oder kein Link */
  publicUrl: string | null;
  /** Hinweise der Abgabebox (Zeitfenster abgelaufen, kein Link …) mit Textlink */
  boxHint?: ReactNode;
  onOpen: () => void;
  /** Link kopieren; ``true`` = kopiert (Symbol wird kurz zum Häkchen) */
  onCopyLink: (url: string) => Promise<boolean> | boolean | void;
  onEdit: () => void;
  onDelete: () => void;
};

/**
 * Karte einer Abgabe in der Übersicht (Design «hocX Abgaben neu», 1.15; «Abgaben Karten», 1.17):
 * Titel mit verständlicher Zeile, grosse Zahl «1 von 9 · Anlässe mit Einreichung», Status als
 * Etikett, Hinweis mit Textlink. «Link kopieren» als Symbol neben dem Aktionsmenü (Bearbeiten,
 * Löschen); die ganze Karte öffnet die Abgabe, der Titel bleibt der Knopf für Tastatur und
 * Screenreader. Alle Karten gleich hoch, der Fuss sitzt unten.
 */
export function SubmissionAssignmentCard({ assignment, summary, line, canManage, publicUrl, boxHint, onOpen, onCopyLink, onEdit, onDelete }: Props) {
  const t = useTranslations("submissionAssignments");
  const todayIso = swissTodayIso();
  const completed = Boolean(assignment.completed_at);
  const isInternal = assignment.access_mode === "internal";
  const closesIn = nextClosesInDays(summary, todayIso, completed);
  const missing = missingCount(summary, completed);
  // Verantwortliche ohne Login nur für die Verwaltung (1.14)
  const cannot = canManage && isInternal ? summary?.cannot_submit ?? 0 : 0;
  const counts = doneTotal(summary);
  const [copied, setCopied] = useState(false);
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (copiedTimer.current) clearTimeout(copiedTimer.current); }, []);
  async function copyLink(url: string) {
    const ok = await onCopyLink(url);
    if (ok === false) return;
    setCopied(true);
    if (copiedTimer.current) clearTimeout(copiedTimer.current);
    copiedTimer.current = setTimeout(() => setCopied(false), 2000);
  }
  const menuItems: ActionMenuItem[] = [
    { label: t("editAction"), onClick: onEdit },
    { label: t("delete"), onClick: onDelete, danger: true, separatorBefore: true },
  ];

  return (
    <article
      className="subm-card"
      aria-labelledby={`subm-card-${assignment.id}`}
      onClick={onOpen} // a11y-ok: Maus-Abkürzung für die ganze Karte, Tastatur über den Titel-Knopf
    >
      <div className="subm-card-head">
        <AssignmentKindIcon assignment={assignment} />
        <div className="subm-card-heading">
          <h3 className="subm-card-title" id={`subm-card-${assignment.id}`}>
            <button
              type="button"
              className="subm-card-title-button"
              onClick={(event) => {
                event.stopPropagation();
                onOpen();
              }}
            >
              {assignment.title}
            </button>
          </h3>
          <p className="subm-card-line">{line}</p>
        </div>
        {canManage ? (
          <div className="subm-card-actions">
            {publicUrl ? (
              <button
                type="button"
                className={`button-ghost button-icon subm-card-copy${copied ? " subm-card-copy-done" : ""}`}
                title={copied ? t("cards.linkCopied") : t("cards.copyLink")}
                aria-label={copied ? t("cards.linkCopied") : t("cards.copyLinkFor", { title: assignment.title })}
                onClick={(event) => {
                  event.stopPropagation();
                  void copyLink(publicUrl);
                }}
              >
                <ActionIcon name={copied ? "check" : "link"} />
              </button>
            ) : null}
            <ActionMenu items={menuItems} ariaLabel={t("detail.moreActionsFor", { title: assignment.title })} />
          </div>
        ) : null}
      </div>

      <SubmissionProgress summary={summary} />

      <div className="subm-card-meta" data-testid="submission-card-status">
        <span className="muted">{doneNoun(assignment, counts?.total ?? 0, t)}</span>
        {closesIn !== null || missing !== null || (summary && (summary.quarantine > 0 || summary.infected > 0)) ? (
          <span className="subm-card-tags">
            {closesIn !== null ? (
              <Badge variant="warning">
                {closesIn === 0 ? t("cards.closesToday", { source: assignment.source_type }) : t("cards.closesIn", { source: assignment.source_type, count: closesIn })}
              </Badge>
            ) : null}
            {missing !== null ? <Badge variant="warning">{t("cards.missing", { count: missing })}</Badge> : null}
            {summary && summary.quarantine > 0 ? <Badge variant="warning">{t("quarantineCount", { count: summary.quarantine })}</Badge> : null}
            {summary && summary.infected > 0 ? <Badge variant="danger">{t("infectedCount", { count: summary.infected })}</Badge> : null}
          </span>
        ) : null}
      </div>

      {cannot > 0 ? <CannotSubmitBadge count={cannot} names={summary?.cannot_submit_names ?? []} /> : null}
      {boxHint ? (
        // Knöpfe im Hinweis öffnen Formular bzw. Links, nicht die Abgabe
        <div className="subm-card-hint-wrap" onClick={(event) => event.stopPropagation()}>{boxHint}</div> // a11y-ok: stoppt nur die Karten-Abkürzung, bedient wird der Knopf darin
      ) : null}

      <div className="subm-card-foot">
        <Badge variant="neutral">{isInternal ? t("accessMode.internalBadge") : t("accessMode.withLinkBadge")}</Badge>
        {completed ? <Badge variant="success">{t("completedBadge")}</Badge> : null}
        <span className="subm-card-spacer" />
        <button
          type="button"
          className="button-ghost subm-card-open"
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
          aria-label={t("detail.openFor", { title: assignment.title })}
        >
          {t("detail.open")}
          <ActionIcon name="chevronRight" />
        </button>
      </div>
    </article>
  );
}

/** Warnung in der Karte: Zahl sichtbar, Namen im Tooltip und für Screenreader. */
function CannotSubmitBadge({ count, names }: { count: number; names: string[] }) {
  const t = useTranslations("submissionAssignments");
  const more = count - names.length;
  const detail = more > 0
    ? t("cards.cannotSubmitNamesMore", { names: names.join(", "), count: more })
    : t("cards.cannotSubmitNames", { names: names.join(", ") });
  return (
    <span className="subm-card-box-hint-text" title={detail} data-testid="submission-cannot-submit">
      <span aria-hidden="true"><Badge variant="warning" dot>{t("cards.cannotSubmit", { count })}</Badge></span>
      <span className="visually-hidden">{detail}</span>
    </span>
  );
}
