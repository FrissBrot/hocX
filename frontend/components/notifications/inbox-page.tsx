"use client";

import Link from "next/link";
import type { Route } from "next";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { FilterTabs } from "@/components/ui/filter-tabs";
import { StatusBanner } from "@/components/ui/status-banner";
import { useFinesEnabled } from "@/lib/fines";
import { GROUP_CATEGORIES, INBOX_GROUPS, groupByDay, type InboxGroup } from "@/lib/inbox/inbox-model";
import type { InboxItem } from "@/types/api";

import { InboxDetailModal } from "./inbox-detail-modal";
import { InboxIcon } from "./inbox-icons";
import { InboxRow } from "./inbox-row";
import { useInboxList } from "./use-inbox";

const PAGE_SIZE = 30;
type GroupFilter = "all" | InboxGroup;

/** Seite «Benachrichtigungen» (Design «hocX Benachrichtigungen», Ansicht «Seite»): Bereiche links,
 * Alle/Ungelesen, Einträge nach Tag. Bereich und Filter stehen in der URL (?group=, ?unread=1). */
export function InboxPage({ showOrg }: { showOrg: boolean }) {
  const t = useTranslations("inbox");
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  // Bussen-System aus (1.15): kein Bereich «Bussen» (die Einträge liefert das Backend dann nicht)
  const showsFines = useFinesEnabled();
  const groups = useMemo(
    () => INBOX_GROUPS.filter((group) => (group !== "org" || showOrg) && (group !== "fines" || showsFines)),
    [showOrg, showsFines],
  );
  const requested = searchParams.get("group");
  const group: GroupFilter = groups.includes(requested as InboxGroup) ? (requested as InboxGroup) : "all";
  const unreadOnly = searchParams.get("unread") === "1";
  const categories = group === "all" ? null : GROUP_CATEGORIES[group];
  const list = useInboxList({ unread: unreadOnly, categories, limit: PAGE_SIZE });
  const [detail, setDetail] = useState<InboxItem | null>(null);
  const byCategory = list.data?.unread_by_category ?? {};
  const countOf = (filter: GroupFilter) =>
    filter === "all"
      ? Object.values(byCategory).reduce((sum, value) => sum + value, 0)
      : GROUP_CATEGORIES[filter].reduce((sum, category) => sum + (byCategory[category] ?? 0), 0);

  const navigate = useCallback((patch: { group?: GroupFilter; unread?: boolean }) => {
    const next = new URLSearchParams(window.location.search);
    const nextGroup = patch.group ?? group;
    const nextUnread = patch.unread ?? unreadOnly;
    if (nextGroup === "all") next.delete("group");
    else next.set("group", nextGroup);
    if (nextUnread) next.set("unread", "1");
    else next.delete("unread");
    const query = next.toString();
    router.replace((query ? `${pathname}?${query}` : pathname) as Route, { scroll: false });
  }, [group, pathname, router, unreadOnly]);

  function openItem(item: InboxItem) {
    if (!item.read) void list.setRead(item, true, true);
    if (item.subject_type === "notice") setDetail(item);
  }

  const items = list.data?.items ?? [];
  const days = groupByDay(items);
  const currentUnread = countOf(group);

  return (
    <div className="grid inbox-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("pageDescription")}</p>
        </div>
        <div className="inbox-page-actions">
          <button type="button" className="button-secondary" disabled={currentUnread === 0} onClick={() => void list.readAll(categories)}>
            {t("readAllLong")}
          </button>
          <Link href={"/profile/notifications" as Route} className="button-secondary">
            <InboxIcon name="gear" size={16} />
            <span>{t("settings")}</span>
          </Link>
        </div>
      </div>

      <div className="inbox-page-layout">
        <nav className="inbox-groups" aria-label={t("groupsLabel")}>
          {(["all", ...groups] as GroupFilter[]).map((filter) => {
            const count = countOf(filter);
            const active = filter === group;
            return (
              <button
                key={filter}
                type="button"
                className={`inbox-group${active ? " inbox-group-active" : ""}${filter === "org" ? " inbox-group-org" : ""}`}
                aria-current={active ? "page" : undefined}
                onClick={() => navigate({ group: filter })}
              >
                <InboxIcon name={filter === "all" ? "bell" : undefined} group={filter === "all" ? null : filter} size={16} />
                <span className="inbox-group-label">{filter === "all" ? t("groups.all") : t(`groups.${filter}`)}</span>
                {count > 0 ? <span className="inbox-group-count">{count}<span className="visually-hidden"> {t("unreadSuffix")}</span></span> : null}
              </button>
            );
          })}
          <p className="inbox-groups-note muted">{t("privacyNote")}</p>
        </nav>

        <section className="panel inbox-panel" aria-label={group === "all" ? t("groups.all") : t(`groups.${group}`)}>
          <FilterTabs
            value={unreadOnly ? "unread" : "all"}
            onChange={(value) => navigate({ unread: value === "unread" })}
            options={[
              { value: "all", label: t("filter.all") },
              { value: "unread", label: t("filter.unread"), count: currentUnread },
            ]}
          />
          {list.error ? (
            <StatusBanner tone="error" message={t("loadFailed")} />
          ) : !list.data ? (
            <p className="inbox-empty muted">{t("loading")}</p>
          ) : items.length === 0 ? (
            <div className="inbox-empty">
              <strong>{unreadOnly ? t("emptyUnreadTitle") : group === "all" ? t("emptyTitle") : t("emptyFilteredTitle")}</strong>
              <span className="muted">{unreadOnly ? t("emptyUnreadText") : t("emptyText")}</span>
            </div>
          ) : (
            days.map((day) => (
              <div key={day.bucket} className="inbox-day">
                <h2 className="inbox-day-title">{t(`day.${day.bucket}`)}</h2>
                <ul className="inbox-list">
                  {day.items.map((item) => (
                    <InboxRow
                      key={item.id}
                      item={item}
                      busy={list.busyId === item.id}
                      onOpen={openItem}
                      onToggleRead={(row) => void list.setRead(row, !row.read)}
                    />
                  ))}
                </ul>
              </div>
            ))
          )}
          {list.data?.has_more ? (
            <button type="button" className="button-secondary button-ghost inbox-more" disabled={list.loadingMore} onClick={() => void list.loadMore()}>
              {t("loadMore")}
            </button>
          ) : null}
        </section>
      </div>
      <InboxDetailModal item={detail} onClose={() => setDetail(null)} />
    </div>
  );
}
