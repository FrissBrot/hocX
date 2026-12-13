"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import type { AssignmentVisibility } from "@/lib/participants/assignment-visibility";

type Person = { id: string; name: string };

/** Hinweis im Zuweisungsdialog (Nutzerentscheid 1.12.2): wer das Zugewiesene mit seinen Rollen nicht
 * sieht, wird genannt - mit dem Grund aus dem Backend (gleiche Leseregel wie sonst), Anleitung und Links
 * für Personen mit Rollenverwaltung, sonst mit der Bitte, eine solche Person zu informieren. Speichern
 * bleibt erlaubt. Ist das Protokoll noch ein Entwurf und die Person darf es nach der Veröffentlichung
 * lesen, erscheint nur eine stille Zeile statt der Warnung. */
export function AssignmentVisibilityWarning({
  people,
  visibility,
  kind,
  compact = false,
  hideLater = false,
}: {
  people: Person[];
  visibility: Record<string, AssignmentVisibility>;
  kind: "todo" | "submission";
  /** Kompakt (Zeile im Protokoll, mobil): nur der Satz, Links darunter */
  compact?: boolean;
  /** Blockansicht: der Hinweis «sieht es nach dem Abschluss» steht gebündelt unter der Liste (AssignmentVisibilityBlockNote) */
  hideLater?: boolean;
}) {
  const t = useTranslations("common.assignmentVisibility");
  const hiddenAll = people.filter((person) => visibility[person.id] && !visibility[person.id].can_see);
  const later = hiddenAll.filter((person) => visibility[person.id].reason === "draft_later");
  const hidden = hiddenAll.filter((person) => visibility[person.id].reason !== "draft_later");
  if (hidden.length === 0 && (hideLater || later.length === 0)) return null;

  function headline(person: Person, item: AssignmentVisibility): string {
    const name = person.name;
    if (kind === "submission") return t("cannotSeeSubmission", { name });
    switch (item.reason) {
      case "not_in_circle":
        return t("reasonNotInCircle", { name, circle: item.circle_name ?? "" });
      case "missing_read":
        return t("reasonMissingRead", { name, permission: t("permission.meetings_read") });
      case "level":
        return t("reasonLevel", { name });
      case "not_assigned":
        return t("reasonNotAssigned", { name });
      default:
        return t("cannotSeeTodo", { name });
    }
  }

  return (
    <>
      {hideLater ? null : later.map((person) => (
        <p key={person.id} className="assignment-visibility-note assignment-visibility-note-inline" role="note" data-testid="assignment-visibility-note">
          <ClockIcon />
          <span>{t("draftLater", { name: person.name })}</span>
        </p>
      ))}
      {hidden.length > 0 ? (
        <div className={`assignment-visibility-warning${compact ? " assignment-visibility-warning-compact" : ""}`} role="status" data-testid="assignment-visibility-warning">
          {hidden.map((person) => {
            const item = visibility[person.id];
            const permission = item.missing_permission;
            // Namen der Rechte wie unter Einstellungen › Rollen (common, damit jede Seite sie hat)
            const permissionKey = permission ? `permission.${permission.replace(".", "_")}` : null;
            const permissionLabel = permissionKey && t.has(permissionKey) ? t(permissionKey) : permission;
            const personLink = <Link href={`/participants/${person.id}` as Route}>{t("personLink", { name: person.name })}</Link>;
            return (
              <div key={person.id} className="assignment-visibility-warning-item">
                <strong>{headline(person, item)}</strong>
                {item.reason === "not_in_circle" ? (
                  <span>
                    <Link href={"/users/reading-circles" as Route}>{t("circleLink")}</Link>
                    {" · "}
                    {personLink}
                  </span>
                ) : item.reason === "level" || item.reason === "missing_read" ? (
                  <span>
                    <Link href={"/users/roles" as Route}>{t("rolesLink")}</Link>
                    {" · "}
                    {personLink}
                  </span>
                ) : item.reason === "not_assigned" ? (
                  <span>{personLink}</span>
                ) : permission ? (
                  <span>
                    {t("howTo", { permission: permissionLabel ?? permission })}{" "}
                    <Link href={"/users/roles" as Route}>{t("rolesLink")}</Link>
                    {" · "}
                    {personLink}
                  </span>
                ) : (
                  <span>{t("askAdmin")}</span>
                )}
              </div>
            );
          })}
        </div>
      ) : null}
    </>
  );
}

function ClockIcon() {
  return (
    <svg className="ic" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </svg>
  );
}

/** Kleines Uhr-Symbol im Personen-Chip (Entwurf): sichtbar, sobald das Protokoll abgeschlossen ist. */
export function AssignmentLaterMark({ name }: { name?: string | null } = {}) {
  const t = useTranslations("common.assignmentVisibility");
  // Mit Namen (Pendenzen im Protokoll): «… sieht diese Pendenz, sobald … Dann steht sie auch unter «Meine Aufgaben».»
  const title = name ? t("markTitleFor", { name }) : t("markTitle");
  return (
    <span className="assignment-later-mark" title={title} aria-label={title} role="img" data-testid="assignment-later-mark">
      <ClockIcon />
    </span>
  );
}

/** Ein Hinweis je Pendenzen-Block (Design «Pendenzen im Protokoll»): graue Zeile mit Uhr-Symbol, gebündelt über
 * alle Personen, deren Pendenzen erst nach dem Abschluss sichtbar werden. ``counts``: Pendenzen je Person. */
export function AssignmentVisibilityBlockNote({
  people,
  visibility,
}: {
  people: Array<Person & { count: number }>;
  visibility: Record<string, AssignmentVisibility>;
}) {
  const t = useTranslations("common.assignmentVisibility");
  const later = people.filter((person) => visibility[person.id] && !visibility[person.id].can_see && visibility[person.id].reason === "draft_later");
  if (later.length === 0) return null;
  const bold = (chunks: ReactNode) => <b>{chunks}</b>;
  return (
    <p className="assignment-visibility-note" role="note" data-testid="assignment-visibility-block-note">
      <ClockIcon />
      <span>
        {later.length === 1
          ? t.rich("blockNote", { name: later[0].name, count: later[0].count, b: bold })
          : t.rich("blockNoteMany", { names: later.map((person) => person.name).join(", "), b: bold })}
      </span>
    </p>
  );
}
