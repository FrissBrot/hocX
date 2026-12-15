import "@/app/styles/contacts.css";
import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { formatDate } from "@/lib/utils/format";
import type { ProfileAssignment } from "@/types/api";

/** Zeilen «Funktionen und Zuweisungen» (1.17, P3) für Personenseite und «Mein Profil». Serverkomponente:
 * die Zeilen kommen fertig vom Backend (nur Bezeichnung und Zeitraum je Profil-Liste, Sicht je Liste
 * dort geprüft); der Verlauf klappt ohne JavaScript auf (`details`), damit das Bundle nicht wächst.
 * Nur Klassen aus globals.css (beide Routen). */
export async function ProfileAssignmentList({ rows }: { rows: ProfileAssignment[] }) {
  const t = await getTranslations("contactDetails.assignments");
  const current = rows.filter((row) => row.current);
  const past = rows.filter((row) => !row.current);
  const period = (row: ProfileAssignment) => {
    if (row.current) return row.valid_from ? t("since", { date: formatDate(row.valid_from) }) : "";
    if (row.valid_from) return t("period", { from: formatDate(row.valid_from), to: formatDate(row.valid_to) });
    return t("until", { date: formatDate(row.valid_to) });
  };
  const value = (row: ProfileAssignment) => (row.column_title ? t("valueWithColumn", { value: row.value, column: row.column_title }) : row.value);
  const list = (items: ProfileAssignment[]) => (
    <ul className="person-assignment-list">
      {items.map((row, index) => (
        <li key={`${row.list_name}-${row.value}-${row.valid_from ?? ""}-${index}`} className="person-assignment-row">
          <span className="person-assignment-main">
            <strong className="person-assignment-value">{value(row) || t("noLabel")}</strong>
            <small className="person-assignment-label muted">{row.label}</small>
          </span>
          <span className="person-assignment-period muted num">{period(row)}</span>
          {row.list_id ? (
            <Link className="person-assignment-link" href={`/lists?open=${encodeURIComponent(row.list_id)}`} aria-label={t("openList", { list: row.list_name })}>
              {t("listLink")}
            </Link>
          ) : <span />}
        </li>
      ))}
    </ul>
  );
  return (
    <div className="person-assignment-body">
      {current.length ? list(current) : <span className="muted">{t("empty")}</span>}
      {past.length ? (
        <details className="person-assignment-history">
          <summary>{t("history", { count: past.length })}</summary>
          {list(past)}
        </details>
      ) : null}
    </div>
  );
}
