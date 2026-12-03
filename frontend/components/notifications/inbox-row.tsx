"use client";

import Link from "next/link";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { inboxBadge, inboxHref, inboxSubtitle, inboxTitle, groupOfCategory } from "@/lib/inbox/inbox-model";
import { formatDate, formatDateTime, formatTime } from "@/lib/utils/format";
import type { InboxItem } from "@/types/api";

import { InboxIcon } from "./inbox-icons";

type Props = {
  item: InboxItem;
  /** Glocke: ohne Aktionsknopf, Zeit kurz */
  compact?: boolean;
  /** Eintrag geöffnet (Link oder Mitteilung): gelesen markieren, Popover schliessen */
  onOpen: (item: InboxItem) => void;
  onToggleRead: (item: InboxItem) => void;
  busy?: boolean;
};

/** Eine Benachrichtigung: Symbol, Titel (fett, solange ungelesen), Zusatz, Bereich · Zeit und der
 * Knopf «Als gelesen/ungelesen markieren». Der Titel ist der Link zum Subjekt (Tastatur: Tab). */
export function InboxRow({ item, compact = false, onOpen, onToggleRead, busy = false }: Props) {
  const t = useTranslations("inbox");
  const locale = useLocale();
  const href = inboxHref(item);
  const title = inboxTitle(item, t);
  const subtitle = inboxSubtitle(item, t, (iso) => formatDate(iso));
  const badge = inboxBadge(item);
  const group = groupOfCategory(item.category);
  const unread = !item.read;
  const when = new Date(item.updated_at).toDateString() === new Date().toDateString()
    ? formatTime(item.updated_at, locale)
    : formatDateTime(item.updated_at, locale);
  const meta = [group ? t(`groups.${group}`) : null, when].filter(Boolean).join(" · ");
  const body = (
    <>
      <span className="inbox-row-text">
        <span className="inbox-row-title">
          {unread ? <span className="visually-hidden">{t("unreadPrefix")} </span> : null}
          {title}
        </span>
        {subtitle ? <span className="inbox-row-sub">{subtitle}</span> : null}
        <span className="inbox-row-meta">{meta}</span>
      </span>
      {/* Zeilenaktion als Rahmenknopf rechts (Design «Ansehen»/«Öffnen» …). Optisch ein Knopf,
          technisch Teil desselben Links: weiterhin ein Tab-Halt pro Zeile (Tastaturvertrag). */}
      {!compact ? (
        <span className="inbox-row-action" aria-hidden="true">
          {t.has(`action.${item.subject_type}`) ? t(`action.${item.subject_type}`) : t("action.open")}
        </span>
      ) : null}
    </>
  );

  return (
    <li className={`inbox-row${unread ? " inbox-row-unread" : ""}${item.resolved ? " inbox-row-resolved" : ""}`} data-inbox-id={item.id}>
      <span className="inbox-row-dot" aria-hidden="true" />
      <span className="inbox-row-icon" aria-hidden="true">
        <InboxIcon group={group} kind={item.kind} />
      </span>
      {href ? (
        <Link href={href as Route} className="inbox-row-main" onClick={() => onOpen(item)}>
          {body}
        </Link>
      ) : (
        <button type="button" className="inbox-row-main" onClick={() => onOpen(item)}>
          {body}
        </button>
      )}
      <span className="inbox-row-side">
        {badge ? <Badge variant={badge.tone}>{t(badge.key)}</Badge> : null}
        {!item.resolved ? (
          <button
            type="button"
            className="button-icon-soft button-icon-soft-sm inbox-row-toggle"
            aria-label={unread ? t("markRead", { title }) : t("markUnread", { title })}
            title={unread ? t("markReadShort") : t("markUnreadShort")}
            disabled={busy}
            onClick={() => onToggleRead(item)}
          >
            <InboxIcon name={unread ? "check" : "dot"} />
          </button>
        ) : null}
      </span>
    </li>
  );
}
