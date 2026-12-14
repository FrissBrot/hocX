"use client";

import { memo, type ReactNode, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ReorderButtons } from "@/components/ui/reorder-buttons";
import { announce } from "@/lib/a11y/announce";
import { reorderKeyDown } from "@/lib/a11y/reorder";

export type OutlineItem = {
  id: string;
  title: string;
  /** Kurzzusammenfassung (outlineSummary), unabhängig vom getippten Text */
  summary: string;
  /** Ausgeblendetes Traktandum (nur im Vorbereitungsmodus sichtbar) */
  hidden?: boolean;
  /** Initialen der Personen, die gerade an diesem Punkt sind */
  people?: string;
  /** Nur in diesem Protokoll entstanden (Kennzeichnung «nur hier», 1.16) */
  onlyHere?: boolean;
};

type ProtocolOutlineProps = {
  items: OutlineItem[];
  selectedId: string | null;
  canReorder: boolean;
  onSelect: (elementId: string) => void;
  /** Verschiebt `sourceId` vor bzw. hinter `targetId` (null = ans Ende). */
  onReorder: (sourceId: string, targetId: string | null, placement?: "before" | "after") => void | Promise<void>;
  /** Zusatz unter der Liste (z. B. «Traktandum hinzufügen») */
  footer?: ReactNode;
  id?: string;
};

/**
 * Gliederung des Protokoll-Editors (Design «Protokoll-Editor 1a»): nummerierte Punkte mit
 * Kurzzusammenfassung, der aktive Punkt hervorgehoben. Sortieren per Ziehen oder per Tastatur
 * (Alt+Pfeil auf dem Punkt bzw. die Knöpfe «nach oben/unten», die bei Hover und Fokus erscheinen).
 * Memoisiert: rendert nur bei geänderten Einträgen oder aktivem Punkt neu (S5), nie beim Tippen.
 */
export const ProtocolOutline = memo(function ProtocolOutline({ items, selectedId, canReorder, onSelect, onReorder, footer, id }: ProtocolOutlineProps) {
  const t = useTranslations("protocols.editor.outline");
  const tKeyboard = useTranslations("common.keyboard");
  const [draggedId, setDraggedId] = useState<string | null>(null);
  const [dropTargetId, setDropTargetId] = useState<string | null>(null);
  const navRef = useRef<HTMLElement | null>(null);

  // Die Gliederung scrollt mit: der aktive Punkt bleibt immer sichtbar, auch wenn er sich durch
  // Scrollen im Dokument ändert. Bewegt wird nur der eigene Scroll-Bereich der Gliederung (nicht die
  // Seite) und nur so weit wie nötig, mit etwas Rand, damit der Nachbarpunkt noch zu sehen ist.
  useEffect(() => {
    const nav = navRef.current;
    if (!nav || !selectedId) return;
    const active = nav.querySelector<HTMLElement>('[aria-current="location"]');
    if (!active) return;
    keepVisibleInScrollParent(active);
  }, [selectedId]);

  function finishDrag() {
    setDraggedId(null);
    setDropTargetId(null);
  }

  function drop(targetId: string | null) {
    const sourceId = draggedId;
    finishDrag();
    if (sourceId && sourceId !== targetId) void onReorder(sourceId, targetId);
  }

  async function moveByIndex(from: number, to: number) {
    const source = items[from];
    const target = items[to];
    if (!source || !target) return;
    await onReorder(source.id, target.id, to > from ? "after" : "before");
  }

  return (
    <nav ref={navRef} className="protocol-outline" aria-label={t("label")} id={id}>
      <div className="protocol-outline-head">
        <span className="protocol-outline-eyebrow">{t("title")}</span>
      </div>
      <ol className="protocol-outline-list">
        {items.map((item, index) => {
          const active = item.id === selectedId;
          return (
            <li
              key={item.id}
              className={`protocol-outline-row${active ? " protocol-outline-row-active" : ""}${draggedId === item.id ? " protocol-outline-row-dragging" : ""}${dropTargetId === item.id && draggedId !== item.id ? " protocol-outline-row-drop" : ""}`}
              draggable={canReorder}
              onDragStart={canReorder ? (event) => {
                event.dataTransfer.effectAllowed = "move";
                event.dataTransfer.setData("text/plain", item.id);
                setDraggedId(item.id);
              } : undefined}
              onDragOver={canReorder ? (event) => {
                if (!draggedId) return;
                event.preventDefault();
                if (dropTargetId !== item.id) setDropTargetId(item.id);
              } : undefined}
              onDrop={canReorder ? (event) => {
                event.preventDefault();
                drop(item.id);
              } : undefined}
              onDragEnd={canReorder ? finishDrag : undefined}
            >
              <button
                type="button"
                className={`protocol-outline-item${active ? " protocol-outline-item-active" : ""}${item.hidden ? " protocol-outline-item-hidden" : ""}`}
                aria-current={active ? "location" : undefined}
                onClick={() => onSelect(item.id)}
                data-reorder-key={`reorder:outline:${item.id}`}
                aria-keyshortcuts={canReorder ? "Alt+ArrowUp Alt+ArrowDown" : undefined}
                onKeyDown={canReorder ? (event) =>
                  reorderKeyDown(event, {
                    index,
                    count: items.length,
                    focusKey: `reorder:outline:${item.id}`,
                    move: async (from, to) => {
                      await moveByIndex(from, to);
                      announce(tKeyboard("moved", { name: item.title, position: to + 1, total: items.length }));
                    },
                  }) : undefined}
              >
                <span className="protocol-outline-number num">{index + 1}</span>
                {item.people ? <span className="protocol-outline-people" title={t("peopleHere", { people: item.people })}>{item.people}</span> : null}
                <span className="protocol-outline-text">
                  <span className="protocol-outline-title-row">
                    <span className="protocol-outline-title" title={item.title}>{item.title}</span>
                    {item.onlyHere ? <span className="protocol-outline-only-here">{t("onlyHere")}</span> : null}
                  </span>
                  {(item.hidden || item.summary) ? <span className="protocol-outline-summary">{item.hidden ? t("hidden") : item.summary}</span> : null}
                </span>
              </button>
              {canReorder && items.length > 1 ? (
                <span className="protocol-outline-reorder">
                  <ReorderButtons itemKey={`outline:${item.id}`} name={item.title} index={index} count={items.length} onMove={moveByIndex} />
                </span>
              ) : null}
            </li>
          );
        })}
      </ol>
      {canReorder && draggedId ? (
        <div
          className={`protocol-outline-end-drop${dropTargetId === "end" ? " protocol-outline-row-drop" : ""}`}
          onDragOver={(event) => {
            event.preventDefault();
            if (dropTargetId !== "end") setDropTargetId("end");
          }}
          onDrop={(event) => {
            event.preventDefault();
            drop(null);
          }}
        >
          {t("dropAtEnd")}
        </div>
      ) : null}
      {footer}
    </nav>
  );
});

const OUTLINE_SCROLL_MARGIN = 48;

/** Nächster scrollbarer Vorfahre (die Gliederungsspalte bzw. das aufgeklappte Panel auf schmalen Fenstern). */
function scrollParent(element: HTMLElement): HTMLElement | null {
  for (let node = element.parentElement; node; node = node.parentElement) {
    const overflowY = getComputedStyle(node).overflowY;
    if ((overflowY === "auto" || overflowY === "scroll") && node.scrollHeight > node.clientHeight) return node;
  }
  return null;
}

/** Scrollt nur den eigenen Scroll-Bereich so weit, dass `element` samt Rand sichtbar ist. */
export function keepVisibleInScrollParent(element: HTMLElement, margin = OUTLINE_SCROLL_MARGIN): void {
  const parent = scrollParent(element);
  if (!parent) return;
  const box = element.getBoundingClientRect();
  const frame = parent.getBoundingClientRect();
  const room = Math.max(0, Math.min(margin, (frame.height - box.height) / 2));
  if (box.top < frame.top + room) parent.scrollTop -= frame.top + room - box.top;
  else if (box.bottom > frame.bottom - room) parent.scrollTop += box.bottom - (frame.bottom - room);
}

/**
 * «Traktandum hinzufügen» unter der Gliederung: Enter fügt hinzu (am Ende, vor den
 * Sitzungsnotizen), Escape leert. Gilt nur für dieses Protokoll, nie für die Vorlage.
 */
export function OutlineAddItem({ onAdd }: { onAdd: (title: string) => Promise<boolean> }) {
  const t = useTranslations("protocols.editor.outline");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="protocol-outline-add">
      <label className="protocol-outline-add-field">
        <span aria-hidden="true">+</span>
        <span className="visually-hidden">{t("addLabel")}</span>
        <input
          value={title}
          disabled={busy}
          maxLength={200}
          placeholder={t("addPlaceholder")}
          onChange={(event) => setTitle(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && title.trim()) {
              event.preventDefault();
              setBusy(true);
              void onAdd(title).then((ok) => {
                setBusy(false);
                if (ok) setTitle("");
              });
            } else if (event.key === "Escape" && title) {
              event.preventDefault();
              setTitle("");
            }
          }}
        />
      </label>
      <span className="protocol-outline-add-hint">{t("addHint")}</span>
    </div>
  );
}
