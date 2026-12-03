"use client";

import Link from "next/link";
import type { Route } from "next";
import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { FilterTabs } from "@/components/ui/filter-tabs";
import { Popover } from "@/components/ui/popover";
import { useInboxUnread } from "@/lib/inbox/inbox-store";
import type { InboxItem } from "@/types/api";

import { InboxDetailModal } from "./inbox-detail-modal";
import { InboxIcon } from "./inbox-icons";
import { InboxRow } from "./inbox-row";
import { useInboxList } from "./use-inbox";

export const INBOX_HREF = "/notifications";
export const INBOX_SETTINGS_HREF = "/profile/notifications";
// Glocke: neueste zuerst, höchstens so viele (Design)
export const BELL_LIMIT = 8;

/** Glocke in der Kopfzeile: Zähler ungelesener Benachrichtigungen, Popover mit den neuesten
 * Einträgen (Alle/Ungelesen), «Alle gelesen» im Kopf, unten «Alle Benachrichtigungen» und das
 * Zahnrad zu den Einstellungen. Tastatur: Enter/Leertaste öffnet,
 * Tab läuft durch das Panel, Escape schliesst und gibt den Fokus an die Glocke zurück. */
export function InboxBell() {
  const t = useTranslations("inbox");
  const anchorRef = useRef<HTMLButtonElement | null>(null);
  const [open, setOpen] = useState(false);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [detail, setDetail] = useState<InboxItem | null>(null);
  const { unread } = useInboxUnread();
  const list = useInboxList({ unread: unreadOnly, categories: null, limit: BELL_LIMIT }, open);
  const items = list.data?.items ?? [];
  const total = list.data ? list.data.unread : unread;

  function openItem(item: InboxItem) {
    if (!item.read) void list.setRead(item, true, true);
    setOpen(false);
    if (item.subject_type === "notice") setDetail(item);
  }

  return (
    <>
      <button
        ref={anchorRef}
        type="button"
        className="inbox-bell"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={unread > 0 ? t("bellUnread", { count: unread }) : t("bell")}
        onClick={() => setOpen((current) => !current)}
      >
        <InboxIcon name="bell" size={18} />
        {unread > 0 ? <span className="inbox-bell-count" aria-hidden="true">{unread > 99 ? "99+" : unread}</span> : null}
      </button>
      <Popover open={open} onOpenChange={setOpen} anchorRef={anchorRef} align="end" role="dialog" label={t("title")} className="inbox-popover">
        <div className="inbox-popover-head">
          <h2 className="inbox-popover-title">{t("title")}</h2>
          <span className="inbox-popover-sub muted">{total > 0 ? t("unreadText", { count: total }) : t("allRead")}</span>
          {/* Kleiner Akzent-Link im Kopf (Design «Benachrichtigungen», Glocke) */}
          <button type="button" className="inbox-popover-readall" disabled={total === 0} onClick={() => void list.readAll(null)}>
            {t("readAll")}
          </button>
        </div>
        <FilterTabs
          value={unreadOnly ? "unread" : "all"}
          onChange={(value) => setUnreadOnly(value === "unread")}
          options={[
            { value: "all", label: t("filter.all") },
            { value: "unread", label: t("filter.unread"), count: total },
          ]}
        />
        {list.error ? (
          <p className="inbox-empty muted">{t("loadFailed")}</p>
        ) : !list.data ? (
          <p className="inbox-empty muted">{t("loading")}</p>
        ) : items.length === 0 ? (
          <div className="inbox-empty">
            <strong>{unreadOnly ? t("emptyUnreadTitle") : t("emptyTitle")}</strong>
            <span className="muted">{unreadOnly ? t("emptyUnreadText") : t("emptyText")}</span>
          </div>
        ) : (
          <ul className="inbox-list inbox-list-compact">
            {items.map((item) => (
              <InboxRow
                key={item.id}
                item={item}
                compact
                busy={list.busyId === item.id}
                onOpen={openItem}
                onToggleRead={(row) => void list.setRead(row, !row.read)}
              />
            ))}
          </ul>
        )}
        <div className="inbox-popover-foot">
          <Link href={INBOX_HREF as Route} className="button-secondary inbox-popover-all" onClick={() => setOpen(false)}>
            {t("showAll")}
          </Link>
          <Link
            href={INBOX_SETTINGS_HREF as Route}
            className="button-secondary button-icon"
            aria-label={t("settingsLabel")}
            title={t("settingsLabel")}
            onClick={() => setOpen(false)}
          >
            <InboxIcon name="gear" size={18} />
          </Link>
        </div>
      </Popover>
      <InboxDetailModal item={detail} onClose={() => setDetail(null)} />
    </>
  );
}
