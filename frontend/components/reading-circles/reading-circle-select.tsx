"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";
import type { CircleRead } from "@/types/api";

/** Lesekreise des Mandanten (inkl. archivierter, damit ein gesetzter archivierter Kreis seinen
 * Namen behält). `enabled=false`: nichts laden. null = lädt noch, [] nach einem Ladefehler. */
export function useReadingCircles(enabled: boolean): { circles: CircleRead[] | null; failed: boolean } {
  const [circles, setCircles] = useState<CircleRead[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    browserApiFetch<CircleRead[]>("/api/reading-circles?include_archived=true")
      .then((loaded) => { if (!cancelled) setCircles(loaded ?? []); })
      .catch(() => { if (!cancelled) { setCircles([]); setFailed(true); } });
    return () => { cancelled = true; };
  }, [enabled]);
  return { circles, failed };
}

type SelectProps = {
  circles: CircleRead[];
  value: string | null;
  onChange: (circleId: string | null) => void;
  disabled?: boolean;
  labelledBy?: string;
};

/** Auswahl «Kein Lesekreis (bisherige Regel)» + aktive Lesekreise; ein gesetzter archivierter
 * Kreis bleibt sichtbar (mit Zusatz), lässt sich aber nicht neu wählen. */
export function ReadingCircleSelect({ circles, value, onChange, disabled = false, labelledBy }: SelectProps) {
  const t = useTranslations("protocols.readingCircle");
  const options = circles.filter((circle) => !circle.archived || circle.id === value);
  return (
    <SearchableSelect
      options={options}
      getId={(circle) => circle.id}
      getLabel={(circle) => (circle.archived
        ? t("archivedOption", { name: circle.name })
        : circle.source ? t("fromListOption", { name: circle.name }) : circle.name)}
      isOptionSelectable={(circle) => !circle.archived}
      value={value}
      onChange={(circle) => onChange(circle ? circle.id : null)}
      nullLabel={t("none")}
      disabled={disabled}
      triggerProps={labelledBy ? { "aria-labelledby": labelledBy } : undefined}
    />
  );
}

/** Link auf die Verwaltung (nur mit reading_circles.manage). */
export function ReadingCircleManageLink() {
  const t = useTranslations("protocols.readingCircle");
  return (
    <a className="help-popover-link" href="/users/reading-circles">
      {t("manageLink")}
    </a>
  );
}

type ProtocolProps = {
  protocolId: string;
  initialCircleId: string | null;
  canManageCircles: boolean;
  /** 1.16 (L2): Stand der eingefrorenen Listen-Mitglieder beim Abschluss; nur anzeigen, wenn geliefert */
  frozenAt?: string | null;
  /** 1.16 (L2): Name des Lesekreises aus dem Protokoll - eingefrorene Stände fehlen in der Kreisliste */
  circleName?: string | null;
};

/** Lesekreis eines Protokolls im Kopf des Editors (meetings.edit): zeigt den aktuellen Kreis, ein
 * Klick öffnet die Auswahl; jede Wahl speichert sofort (reines Auswahl-Popup, DESIGN.md 8). */
export function ProtocolReadingCircle({ protocolId, initialCircleId, canManageCircles, frozenAt = null, circleName = null }: ProtocolProps) {
  const t = useTranslations("protocols.readingCircle");
  const showToast = useToast();
  const { circles } = useReadingCircles(true);
  const [circleId, setCircleId] = useState(initialCircleId);
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  const current = circleId ? circles?.find((circle) => circle.id === circleId) ?? null : null;
  // Zusatz im Kopf (1.16, L3): «aus Liste» bzw. abgeschlossen «Stand vom …» (eingefroren, L2)
  const frozen = frozenAt && circleId === initialCircleId ? formatDate(frozenAt) : null;
  const chip = circles === null && circleId
    ? t("chipLoading")
    : current && frozen ? t("chipFrozen", { name: current.name, date: frozen })
      : current?.source ? t("chipFromList", { name: current.name })
        : current ? t("chip", { name: current.name })
          : circleId && frozen && circleName ? t("chipFrozen", { name: circleName, date: frozen })
            : circleId && frozen ? t("chipFrozenOnly", { date: frozen }) : t("chipNone");

  async function change(next: string | null) {
    if (next === circleId) return;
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

  return (
    <>
      <button type="button" className="button-secondary button-ghost" onClick={() => setOpen(true)}>
        {chip}
      </button>
      <Modal open={open} onClose={() => setOpen(false)} title={t("modalTitle")}>
        <div className="grid">
          <div className="field-stack">
            <span className="field-label" id="protocol-reading-circle-label">{t("label")}</span>
            <ReadingCircleSelect
              circles={circles ?? []}
              value={circleId}
              onChange={(next) => void change(next)}
              disabled={saving || circles === null}
              labelledBy="protocol-reading-circle-label"
            />
            <span className="field-help">{t("protocolHelp")}</span>
          </div>
          {canManageCircles ? <ReadingCircleManageLink /> : null}
        </div>
      </Modal>
    </>
  );
}
