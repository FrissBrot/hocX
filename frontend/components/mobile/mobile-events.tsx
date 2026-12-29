"use client";

import { useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { CalendarLinkHint } from "@/components/connections/calendar-link-hint";
import { DocumentExportDialog } from "@/components/documents/export-dialog";
import { useAllEvents, useParticipants, useProtocolsByEvent } from "@/components/mobile/mobile-data";
import { EventDetailSheet } from "@/components/mobile/mobile-event-sheets";
import { EventDialog } from "@/components/events/event-dialog";
import { MobileEventRow, useMobileEventUpdate } from "@/components/mobile/mobile-event-row";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { MobileChip, MobileChipRow, MobileEmpty, MobileFab, MobilePageHeader, MobileSegmented } from "@/components/mobile/mobile-ui";
import { dateParts, tagColor, todayIso } from "@/components/mobile/mobile-utils";
import { effectiveEndDate } from "@/components/events/event-utils";
import { useCycleOptions } from "@/lib/hooks/use-cycle-options";
import { sortTagsByImportance, useTagConfig } from "@/lib/hooks/use-tag-config";
import type { EventPageParams } from "@/lib/documents/event-export-filter";
import type { EventSummary, ParticipantSummary } from "@/types/api";

type Period = "upcoming" | "all" | "past";

export { MobileEventRow, useMobileEventUpdate };

export function MobileEvents({
  initialEvents,
  participants: initialParticipants,
  canEdit = true,
  canPickPeople = true,
  canSeeSettlement = false,
}: {
  initialEvents: EventSummary[];
  participants: ParticipantSummary[];
  /** Ohne Schreibrecht (nur meetings.read): ansehen, nichts anlegen oder ändern. */
  canEdit?: boolean;
  /** participants.read: Personen auswählen; sonst nur die Namen der Eingetragenen (A-5) */
  canPickPeople?: boolean;
  /** finances.read mit Feature «finance»: Knopf «Abrechnung» im Termin-Dialog (1.16) */
  canSeeSettlement?: boolean;
}) {
  const t = useTranslations("mobile");
  const locale = useLocale();
  const searchParams = useSearchParams();
  const { tagConfig, updateTagColor, renameTag } = useTagConfig();
  const { options: cycleOptions } = useCycleOptions();
  const [events, setEvents] = useAllEvents(initialEvents);
  // Ohne participants.read nicht nachladen (403): die Seite liefert dann die Namen der Eingetragenen
  const participants = useParticipants(canPickPeople, initialParticipants);
  const protocolsByEvent = useProtocolsByEvent(true);
  const [period, setPeriod] = useState<Period>("upcoming");
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [openId, setOpenId] = useState<string | null>(searchParams.get("event"));
  // `null` = geschlossen, "new" = neuer Termin, sonst ID des bearbeiteten Termins.
  const [formFor, setFormFor] = useState<string | null>(null);
  const [exportOpen, setExportOpen] = useState(false);

  const tags = useMemo(
    () => sortTagsByImportance([...new Set([...events.map((event) => event.tag).filter((tag): tag is string => !!tag), ...Object.keys(tagConfig)])], tagConfig, (tag) => tag),
    [events, tagConfig]
  );

  const groups = useMemo(() => {
    const today = todayIso();
    const needle = query.trim().toLowerCase();
    const filtered = events.filter((event) => {
      const past = effectiveEndDate(event).slice(0, 10) < today;
      if (period === "upcoming" && past) return false;
      if (period === "past" && !past) return false;
      if (tagFilter && event.tag !== tagFilter) return false;
      return !needle || `${event.title} ${event.location ?? ""}`.toLowerCase().includes(needle);
    });
    filtered.sort((a, b) => a.event_date.localeCompare(b.event_date) * (period === "past" ? -1 : 1));
    const result: { key: string; label: string; items: { event: EventSummary; todayLine: boolean }[] }[] = [];
    let todayPlaced = false;
    filtered.forEach((event) => {
      const key = event.event_date.slice(0, 7);
      let group = result[result.length - 1];
      if (!group || group.key !== key) {
        group = { key, label: dateParts.monthYear(event.event_date, locale), items: [] };
        result.push(group);
      }
      const todayLine = period === "all" && !todayPlaced && effectiveEndDate(event).slice(0, 10) >= today;
      if (todayLine) todayPlaced = true;
      group.items.push({ event, todayLine });
    });
    return result;
  }, [events, period, tagFilter, query, locale]);

  const updateEvent = useMobileEventUpdate(setEvents);

  const openEvent = events.find((event) => event.id === openId) ?? null;
  const formEvent = formFor && formFor !== "new" ? events.find((event) => event.id === formFor) ?? null : null;

  return (
    <div className="mobile-page mobile-page-list">
      <MobilePageHeader
        title={t("tabs.events")}
        searchOpen={searchOpen}
        onToggleSearch={() => {
          setSearchOpen((open) => !open);
          setQuery("");
        }}
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder={t("events.searchPlaceholder")}
        actions={
          <button type="button" className="mobile-icon-button" aria-label={t("events.export")} onClick={() => setExportOpen(true)}>
            <MobileIcon name="document" />
          </button>
        }
      />
      {exportOpen ? (
        <DocumentExportDialog
          open
          onClose={() => setExportOpen(false)}
          // Filter der mobilen Liste als Vorbelegung (lib/documents/event-export-filter.ts)
          context={{
            documentType: "events",
            params: { time: period, tag: tagFilter ?? "all", search: query.trim() } satisfies EventPageParams,
          }}
        />
      ) : null}
      <div className="mobile-page-inset">
        <CalendarLinkHint kind="events" mobile />
        <MobileSegmented<Period>
          ariaLabel={t("events.period")}
          value={period}
          onChange={setPeriod}
          options={[
            { value: "upcoming", label: t("events.upcoming") },
            { value: "all", label: t("common.all") },
            { value: "past", label: t("events.past") },
          ]}
        />
      </div>
      {tags.length > 0 ? (
        <MobileChipRow>
          <MobileChip active={tagFilter === null} onClick={() => setTagFilter(null)}>
            {t("common.all")}
          </MobileChip>
          {tags.map((tag) => (
            <MobileChip key={tag} active={tagFilter === tag} dotColor={tagColor(tag, tagConfig)} onClick={() => setTagFilter((current) => (current === tag ? null : tag))}>
              {tag}
            </MobileChip>
          ))}
        </MobileChipRow>
      ) : null}

      {groups.map((group) => (
        <section key={group.key} className="mobile-list-group">
          <div className="mobile-list-group-header mobile-list-group-header-sticky">
            <span className="mobile-list-group-title">{group.label}</span>
            <span className="mobile-muted-sm">{t("events.count", { count: group.items.length })}</span>
          </div>
          <div className="mobile-card mobile-list-card">
            {group.items.map(({ event, todayLine }) => (
              <MobileEventRow key={event.id} event={event} tagConfig={tagConfig} tile="weekday" showTodayLine={todayLine} onOpen={() => setOpenId(event.id)} />
            ))}
          </div>
        </section>
      ))}
      {groups.length === 0 ? <MobileEmpty title={t("events.emptyTitle")} hint={t("events.emptyHint")} /> : null}

      {canEdit ? <MobileFab label={t("events.fab")} onClick={() => setFormFor("new")} /> : null}

      {openEvent && !formFor ? (
        <EventDetailSheet
          event={openEvent}
          canEdit={canEdit}
          protocol={protocolsByEvent.get(openEvent.id) ?? null}
          participants={participants}
          cycleOptions={cycleOptions}
          tagConfig={tagConfig}
          onClose={() => setOpenId(null)}
          onEdit={() => setFormFor(openEvent.id)}
          onChange={(next) => setEvents((list) => list.map((item) => (item.id === next.id ? next : item)))}
          onDeleted={(id) => setEvents((list) => list.filter((item) => item.id !== id))}
        />
      ) : null}
      {formFor && canEdit ? (
        // Anlegen und Bearbeiten im selben Termin-Dialog wie am Desktop (alle Felder, Autosave).
        <EventDialog
          open
          event={formEvent}
          initialDate={todayIso()}
          onClose={() => {
            if (formEvent) setOpenId(formEvent.id);
            setFormFor(null);
          }}
          allowEndDate
          availableParticipants={participants}
          canPickPeople={canPickPeople}
          canSeeSettlement={canSeeSettlement}
          canTakeOverTodos={canEdit}
          knownEventTags={tags}
          tagConfig={tagConfig}
          onTagColorChange={updateTagColor}
          onTagRename={renameTag}
          onCreated={(saved) => {
            setEvents((list) => [saved, ...list]);
            setPeriod("all");
            setFormFor(saved.id);
          }}
          onUpdate={(patch) => (formEvent ? updateEvent(formEvent.id, patch) : true)}
        />
      ) : null}
    </div>
  );
}
