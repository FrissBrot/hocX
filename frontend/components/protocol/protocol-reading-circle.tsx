"use client";

import { useRef, useState, type KeyboardEvent } from "react";
import { useTranslations } from "next-intl";

import { ReadingCircleManageLink, useReadingCircles } from "@/components/reading-circles/reading-circle-select";
import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { NavIcon } from "@/components/ui/nav-icons";
import { Popover } from "@/components/ui/popover";
import { SearchInput } from "@/components/ui/search-input";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { roleName } from "@/lib/permissions";
import { formatDate } from "@/lib/utils/format";
import type { CircleMember, CircleRead } from "@/types/api";

type ProtocolProps = {
  protocolId: string;
  initialCircleId: string | null;
  canManageCircles: boolean;
  /** 1.16 (L2): Stand der eingefrorenen Listen-Mitglieder beim Abschluss; nur anzeigen, wenn geliefert */
  frozenAt?: string | null;
  /** 1.16 (L2): Name des Lesekreises aus dem Protokoll - eingefrorene Stände fehlen in der Kreisliste */
  circleName?: string | null;
};

/** Ab so vielen Kreisen zeigt die Auswahl ein Suchfeld. */
const SEARCH_FROM = 6;

/** Wählbar: weder archiviert noch eingefrorene Kopie (wie isOptionSelectable der Liste). */
function selectable(circle: CircleRead): boolean {
  return !circle.archived && !circle.frozen;
}

/**
 * Lesekreis eines Protokolls im Kopf des Editors (meetings.edit). 1.16: Chip wie die übrigen
 * Kopf-Chips statt eines grossen Knopfs; ein Klick öffnet ein Popover direkt darunter mit allen
 * Kreisen (Zusammenfassung aus Beschreibung, Rollen, Personen), den Mitgliedern des gewählten Kreises
 * samt Hinweis auf fehlendes Leserecht (CircleMember.lacks_read) und dem Link zur Verwaltung.
 * Archivierte Kreise bleiben sichtbar, sind aber nicht wählbar. Jede Wahl speichert sofort wie
 * bisher (PUT /api/protocols/{id}/reading-circle, Step-up über den API-Client).
 */
export function ProtocolReadingCircle({ protocolId, initialCircleId, canManageCircles, frozenAt = null, circleName = null }: ProtocolProps) {
  const t = useTranslations("protocols.readingCircle");
  const tNav = useTranslations("nav");
  const showToast = useToast();
  const { circles, failed } = useReadingCircles(true);
  const [circleId, setCircleId] = useState(initialCircleId);
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [query, setQuery] = useState("");
  const anchorRef = useRef<HTMLButtonElement | null>(null);

  const current = circleId ? circles?.find((circle) => circle.id === circleId) ?? null : null;
  // Zusatz im Kopf (1.16, L3): «aus Liste» bzw. abgeschlossen «Stand vom …» (eingefroren, L2)
  const frozen = frozenAt && circleId === initialCircleId ? formatDate(frozenAt) : null;
  const chipName = circles === null && circleId
    ? t("chipLoading")
    : current?.name ?? (circleId && frozen && circleName ? circleName : circleId && frozen ? t("label") : t("chipNone"));
  const chipSuffix = circles === null ? null
    : circleId && frozen ? t("frozenSuffix", { date: frozen })
      : current?.source ? t("summaryFromList") : null;
  // Zugänglicher Name wie die bisherige Beschriftung («Lesekreis: Vorstand · aus Liste»)
  const chipLabel = circles === null && circleId
    ? t("chipLoading")
    : current && frozen ? t("chipFrozen", { name: current.name, date: frozen })
      : current?.source ? t("chipFromList", { name: current.name })
        : current ? t("chip", { name: current.name })
          : circleId && frozen && circleName ? t("chipFrozen", { name: circleName, date: frozen })
            : circleId && frozen ? t("chipFrozenOnly", { date: frozen }) : t("chipNone");

  const memberLabel = (member: CircleMember) => member.label ?? roleName({ name: null, system_key: member.system_key }, tNav);
  function summary(circle: CircleRead): string {
    if (circle.archived) return t("archivedSummary");
    const roles = circle.members.filter((member) => member.kind === "role").length;
    const people = circle.members.length - roles;
    const parts = [
      circle.description ?? "",
      roles ? t("summaryRoles", { count: roles }) : "",
      people ? t("summaryPeople", { count: people }) : "",
      circle.source ? t("summaryFromList") : "",
    ].filter(Boolean);
    return parts.join(" · "); // i18n-ok: Trennzeichen zwischen übersetzten Teilen
  }

  // Eingefrorene Kopien nur, wenn gesetzt; archivierte bleiben sichtbar (nicht wählbar)
  const listed = (circles ?? []).filter((circle) => !circle.frozen || circle.id === circleId);
  const needle = query.trim().toLowerCase();
  const shown = needle ? listed.filter((circle) => circle.name.toLowerCase().includes(needle)) : listed;
  const lacksRead = current ? current.members.filter((member) => member.lacks_read) : [];

  async function change(next: string | null) {
    if (next === circleId || saving) return;
    setSaving(true);
    try {
      await browserApiFetch(`/api/protocols/${protocolId}/reading-circle`, {
        method: "PUT",
        body: JSON.stringify({ circle_id: next }),
      });
      setCircleId(next);
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("saveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  // Pfeiltasten zwischen den Einträgen (Tab läuft weiter durch das Popover)
  function onListKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const items = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('[role="menuitemradio"]'));
    const index = items.indexOf(document.activeElement as HTMLElement);
    const next = event.key === "ArrowDown" ? items[(index + 1) % items.length] : items[(index - 1 + items.length) % items.length];
    if (next) {
      event.preventDefault();
      next.focus();
    }
  }

  function option(id: string | null, name: string, detail: string, enabled: boolean) {
    const selected = id === circleId;
    return (
      <button
        key={id ?? "none"}
        type="button"
        role="menuitemradio"
        aria-checked={selected}
        aria-disabled={!enabled || saving || undefined}
        className={`menu-item protocol-reading-circle-option${selected ? " menu-item-selected" : ""}`}
        onClick={() => { if (enabled) void change(id); }}
      >
        <span className="menu-item-label">
          <span className="protocol-reading-circle-name">{name}</span>
          {detail ? <span className="field-help">{detail}</span> : null}
        </span>
        {selected ? <span className="menu-item-check" aria-hidden="true">{saving ? "…" : "✓"}</span> : null}
      </button>
    );
  }

  return (
    <>
      <button
        ref={anchorRef}
        type="button"
        className="protocol-header-chip protocol-reading-circle-chip"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={chipLabel}
        onClick={() => setOpen((value) => !value)}
      >
        <NavIcon name="users" width={14} height={14} />
        <span>{chipName}</span>
        {chipSuffix ? <span className="protocol-header-chip-muted">{chipSuffix}</span> : null}
        {current?.archived ? <Badge variant="neutral">{t("archivedBadge")}</Badge> : null}
        <ActionIcon name="chevronDown" width={13} height={13} />
      </button>
      <Popover
        open={open}
        onOpenChange={(next) => { setOpen(next); if (!next) setQuery(""); }}
        anchorRef={anchorRef}
        role="dialog"
        label={t("pickerLabel")}
        className="protocol-reading-circle-popover"
      >
        <div className="grid">
          <div>
            <strong>{t("label")}</strong>
            <p className="field-help">{t("question")}</p>
          </div>
          {failed ? <p className="field-help">{t("loadFailed")}</p> : null}
          {circles === null ? <p className="field-help">{t("chipLoading")}</p> : null}
          {listed.length >= SEARCH_FROM ? (
            <SearchInput value={query} onChange={setQuery} placeholder={t("search")} aria-label={t("search")} />
          ) : null}
          {circles !== null ? (
            <div className="menu" role="menu" aria-label={t("pickerLabel")} onKeyDown={onListKeyDown}>
              {needle ? null : option(null, t("chipNone"), t("noneSummary"), true)}
              {shown.map((circle) => option(circle.id, circle.name, summary(circle), selectable(circle)))}
              {needle && shown.length === 0 ? <p className="field-help">{t("noMatches")}</p> : null}
            </div>
          ) : null}
          {current ? (
            <div className="grid">
              <span className="field-label">{t("membersLabel")}</span>
              {current.members.length ? (
                <span className="u-flex u-wrap u-gap-1">
                  {current.members.map((member) => (
                    <span key={`${member.kind}-${member.id}`} title={member.lacks_read ? t("lacksReadTitle") : undefined}>
                      <Badge variant={member.lacks_read ? "warning" : "neutral"}>
                        {member.kind === "role" ? <NavIcon name="users" width={12} height={12} /> : null}
                        {memberLabel(member)}
                      </Badge>
                    </span>
                  ))}
                </span>
              ) : (
                <p className="field-help">{t("noMembers")}</p>
              )}
              {lacksRead.length ? (
                <StatusBanner tone="warning" message={t("lacksRead", { count: lacksRead.length, names: lacksRead.map(memberLabel).join(", ") })} />
              ) : null}
            </div>
          ) : circleId === null && circles !== null ? (
            <p className="field-help">{t("noneHint")}</p>
          ) : null}
          <p className="field-help">{t("draftsHint")}</p>
          {canManageCircles ? <ReadingCircleManageLink /> : null}
        </div>
      </Popover>
    </>
  );
}
