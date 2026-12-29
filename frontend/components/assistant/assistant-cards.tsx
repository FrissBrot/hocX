"use client";

import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import { safeAppPath, type AssistantListCard, type AssistantMyWeek } from "@/lib/assistant/api";
import { formatDate } from "@/lib/utils/format";

/**
 * Karten des Assistenten aus 1.20 («Assistent in die Breite»): Listenkarte (U3/H2), «Meine Woche» (P1), Auswahl-Knöpfe
 * für Rückfrage (U2) und Folgefragen (U4), «Person öffnen» (A5). Alle Inhalte kommen direkt von hocX, nie über das Modell.
 */

const LIST_TOOLS = ["todos_list", "events_list", "my_obligations", "submissions_status", "projects_list", "search_all", "files_search",
  "file_text_search", "protocols_list", "protocol_search"] as const;
export const CLARIFY_GROUPS = ["todos", "events", "protocols", "files", "lists", "help"] as const;
export const FOLLOW_UP_CODES = ["only_mine", "overdue", "list_overdue", "per_person", "next_two_weeks", "only_mine_events", "who_attends",
  "this_week", "open_invites", "compare_last_year", "who_missing", "summarize_last", "related_todos", "which_lists", "project_open"] as const;

function RowLink({ title, path, onClose }: { title: string; path: string | null; onClose: () => void }) {
  const safe = safeAppPath(path);
  return safe ? <Link href={safe as Route} onClick={onClose}>{title}</Link> : <span>{title}</span>;
}

export function ListCard({ card, onClose }: { card: AssistantListCard; onClose: () => void }) {
  const t = useTranslations("assistant");
  const tool = LIST_TOOLS.find((name) => name === card.tool);
  const title = tool ? t(`listCard.title.${tool}`) : t("listCard.titleOther");
  const path = safeAppPath(card.path);
  return (
    <section className="assistant-numbers" aria-label={title}>
      <div className="assistant-numbers-head">
        <strong>{title}</strong>
        <span className="muted assistant-small num">{t("listCard.count", { count: card.total ?? card.rows.length })}</span>
      </div>
      <ul className="assistant-list-rows">
        {card.rows.map((row, index) => (
          <li key={`${row.path ?? row.title}-${index}`} className="assistant-list-row">
            <RowLink title={row.title} path={row.path} onClose={onClose} />
            {row.date ? <small className="num">{formatDate(row.date)}</small> : null}
          </li>
        ))}
      </ul>
      {card.total !== null ? <p className="muted assistant-small">{t("listCard.more", { shown: card.rows.length, total: card.total })}</p> : null}
      {path ? (
        <Link href={path as Route} className="button-ghost assistant-goto" onClick={onClose}>
          <span>{t("listCard.openAll")}</span>
        </Link>
      ) : null}
    </section>
  );
}

export function MyWeekCard({ week, onClose }: { week: AssistantMyWeek; onClose: () => void }) {
  const t = useTranslations("assistant");
  const groups = [
    { key: "todos", items: week.todos.map((item) => ({ title: item.title, path: item.path, meta: formatDate(item.due), due: item.overdue })) },
    { key: "submissions", items: week.submissions.map((item) => ({ title: t("myWeek.submission", { title: item.title, count: item.count }), path: item.path, meta: formatDate(item.due), due: false })) },
    { key: "invites", items: week.invites.map((item) => ({ title: item.title, path: item.path, meta: formatDate(item.date), due: false })) },
    { key: "events", items: week.events.map((item) => ({ title: item.title, path: item.path, meta: item.time ? `${formatDate(item.date)} ${item.time}` : formatDate(item.date), due: false })) },
  ] as const;
  return (
    <section className="assistant-numbers" aria-label={t("myWeek.title")}>
      <div className="assistant-numbers-head">
        <strong>{t("myWeek.title")}</strong>
        <span className="muted assistant-small num">{t("myWeek.range", { from: formatDate(week.from), to: formatDate(week.to) })}</span>
      </div>
      {week.empty ? <p className="muted">{t("myWeek.empty")}</p> : groups.filter((group) => group.items.length > 0).map((group) => (
        <div key={group.key} className="assistant-week-group">
          <span className="assistant-label">{t(`myWeek.group.${group.key}`)}</span>
          <ul className="assistant-list-rows">
            {group.items.map((item, index) => (
              <li key={`${item.path}-${index}`} className={`assistant-list-row${item.due ? " assistant-list-row-due" : ""}`}>
                <RowLink title={item.title} path={item.path} onClose={onClose} />
                <small className="num">{item.due ? t("myWeek.overdue", { date: item.meta }) : item.meta}</small>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <p className="muted assistant-small">{t("myWeek.free")}</p>
    </section>
  );
}

/** Rückfrage «Meinst du …?» (U2): feste Gruppen, Klick stellt dieselbe Frage mit der gewählten Gruppe. */
export function ClarifyChoices({ groups, disabled, onChoose }: { groups: string[]; disabled: boolean; onChoose: (group: string) => void }) {
  const t = useTranslations("assistant");
  const known = groups.flatMap((group) => CLARIFY_GROUPS.filter((key) => key === group));
  if (known.length === 0) return null;
  return (
    <div className="assistant-suggestions">
      <span className="assistant-label">{t("clarify.label")}</span>
      <ul className="assistant-chips">
        {known.map((group) => (
          <li key={group}>
            <button type="button" className="assistant-chip" disabled={disabled} onClick={() => onChoose(group)}>
              <span>{t(`clarify.group.${group}`)}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Folgefragen (U4): feste Vorschläge je Werkzeug als Knöpfe; der Text ist die nächste Frage. */
export function FollowUps({ codes, disabled, onAsk }: { codes: string[]; disabled: boolean; onAsk: (question: string) => void }) {
  const t = useTranslations("assistant");
  const known = codes.flatMap((code) => FOLLOW_UP_CODES.filter((key) => key === code));
  if (known.length === 0) return null;
  return (
    <div className="assistant-suggestions">
      <span className="assistant-label">{t("followUps.label")}</span>
      <ul className="assistant-chips">
        {known.map((code) => (
          <li key={code}>
            <button type="button" className="assistant-chip" disabled={disabled} onClick={() => onAsk(t(`followUps.code.${code}`))}>
              <span>{t(`followUps.code.${code}`)}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** «Person öffnen» (A5 b): Link auf die Personenseite statt Kontaktangaben. */
export function PersonLinks({ links, onClose }: { links: { title: string; path: string }[]; onClose: () => void }) {
  const t = useTranslations("assistant");
  return (
    <div className="assistant-actions">
      {links.map((link) => {
        const path = safeAppPath(link.path);
        return path ? (
          <Link key={link.path} href={path as Route} className="button-secondary" onClick={onClose}>
            <span>{t("personOpen", { name: link.title })}</span>
          </Link>
        ) : null;
      })}
    </div>
  );
}
