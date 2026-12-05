"use client";

import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import type { AssignmentVisibility } from "@/lib/participants/assignment-visibility";

type Person = { id: string; name: string };

/** Warnung im Zuweisungsdialog (Nutzerentscheid 1.12.2): wer das Zugewiesene mit seinen Rollen nicht
 * sieht, wird genannt - mit Anleitung und Links für Personen mit Rollenverwaltung, sonst mit der
 * Bitte, eine solche Person zu informieren. Speichern bleibt erlaubt. */
export function AssignmentVisibilityWarning({
  people,
  visibility,
  kind,
  compact = false,
}: {
  people: Person[];
  visibility: Record<string, AssignmentVisibility>;
  kind: "todo" | "submission";
  /** Kompakt (Zeile im Protokoll, mobil): nur der Satz, Links darunter */
  compact?: boolean;
}) {
  const t = useTranslations("common.assignmentVisibility");
  const hidden = people.filter((person) => visibility[person.id] && !visibility[person.id].can_see);
  if (hidden.length === 0) return null;
  return (
    <div className={`assignment-visibility-warning${compact ? " assignment-visibility-warning-compact" : ""}`} role="status" data-testid="assignment-visibility-warning">
      {hidden.map((person) => {
        const item = visibility[person.id];
        const permission = item.missing_permission;
        // Namen der Rechte wie unter Einstellungen › Rollen (common, damit jede Seite sie hat)
        const permissionKey = permission ? `permission.${permission.replace(".", "_")}` : null;
        const permissionLabel = permissionKey && t.has(permissionKey) ? t(permissionKey) : permission;
        return (
          <div key={person.id} className="assignment-visibility-warning-item">
            <strong>
              {item.visible_after_close
                ? t("afterClose", { name: person.name })
                : t(kind === "submission" ? "cannotSeeSubmission" : "cannotSeeTodo", { name: person.name })}
            </strong>
            {permission ? (
              <span>
                {t("howTo", { permission: permissionLabel ?? permission })}{" "}
                <Link href={"/users/roles" as Route}>{t("rolesLink")}</Link>
                {" · "}
                <Link href={`/participants/${person.id}` as Route}>{t("personLink", { name: person.name })}</Link>
              </span>
            ) : (
              <span>{t("askAdmin")}</span>
            )}
          </div>
        );
      })}
    </div>
  );
}
