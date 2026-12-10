"use client";

import { useState } from "react";

import { WebsiteIcon } from "@/components/website/website-icon";
import type { RoadmapCard, RoadmapColumn } from "@/lib/website/roadmap";

// Spalten der öffentlichen Roadmap mit Bereichsfilter. Alle Texte kommen fertig übersetzt von der
// Seite (app/website/roadmap/page.tsx), darum braucht diese Komponente keine Übersetzungen im Browser.

const AREA_CHIP: Record<string, string> = {
  sitzungen: "ws-chip-info",
  aufgaben: "ws-chip-ok",
  abgaben: "ws-chip-warn",
  mitglieder: "ws-chip-mute",
  finanzen: "ws-chip-outline",
  konto: "ws-chip-mute",
};

export type RoadmapBoardLabels = {
  section: string;
  filter: string;
  all: string;
  updated: string;
  areas: Record<string, string>;
  columns: Record<RoadmapColumn, { title: string; text: string; empty: string }>;
  progress: Record<string, string>;
  progressLabel: Record<string, string>;
};

export function WebsiteRoadmapBoard({
  columns,
  areas,
  labels,
}: Readonly<{ columns: Record<RoadmapColumn, RoadmapCard[]>; areas: string[]; labels: RoadmapBoardLabels }>) {
  const [area, setArea] = useState<string | null>(null);
  const used = areas.filter((code) => (["now", "next", "later"] as const).some((column) => columns[column].some((item) => item.area === code)));

  return (
    <section className="ws-container ws-section ws-rm-boardsec" aria-label={labels.section}>
      <div className="ws-rm-boardbar">
        <div className="ws-rm-filter" role="group" aria-label={labels.filter}>
          <button type="button" className="ws-rm-chip" aria-pressed={area === null} onClick={() => setArea(null)}>
            {labels.all}
          </button>
          {used.map((code) => (
            <button key={code} type="button" className="ws-rm-chip" aria-pressed={area === code} onClick={() => setArea(code)}>
              {labels.areas[code] ?? code}
            </button>
          ))}
        </div>
        <span className="ws-muted ws-rm-stand">{labels.updated}</span>
      </div>
      <div className="ws-rm-board">
        {(["now", "next", "later"] as const).map((column) => {
          const items = columns[column].filter((item) => area === null || item.area === area);
          const head = labels.columns[column];
          return (
            <section key={column} className={`ws-rm-col ws-rm-col-${column}`} aria-labelledby={`rm-${column}`}>
              <header className="ws-rm-colh">
                <span className="ws-rm-dot" aria-hidden="true" />
                <div>
                  <h2 id={`rm-${column}`}>{head.title}</h2>
                  <p>{head.text}</p>
                </div>
                <span className="ws-rm-count">{items.length}</span>
              </header>
              {items.length === 0 ? (
                <p className="ws-rm-empty">{head.empty}</p>
              ) : (
                <ol className="ws-rm-list">
                  {items.map((item) => (
                    <li key={item.id} className="ws-rm-item">
                      <span className="ws-rm-ic" aria-hidden="true">
                        <WebsiteIcon name={item.icon} />
                      </span>
                      <div className="ws-rm-txt">
                        <h3>{item.title}</h3>
                        <p>{item.text}</p>
                        <div className="ws-rm-meta">
                          <span className={`ws-chip ${AREA_CHIP[item.area] ?? "ws-chip-mute"} ws-rm-mod`}>{labels.areas[item.area] ?? item.area}</span>
                          {item.progress ? (
                            <span className={`ws-rm-prog ws-rm-prog-${item.progress}`} aria-label={labels.progressLabel[item.progress]}>
                              {labels.progress[item.progress]}
                            </span>
                          ) : null}
                        </div>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </section>
          );
        })}
      </div>
    </section>
  );
}
