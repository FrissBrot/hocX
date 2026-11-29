import { describe, expect, it } from "vitest";

import {
  dateAtRatio,
  eventProgress,
  offsetAtRatio,
  periodStarts,
  pillDayIndex,
  PILL_PROBE_PX,
  ratioAtOffset,
  ratioForDate,
  scrubberKeyTarget,
  snapToYear,
} from "./timeline-orientation";

// Absteigend sortiert wie die Galerie: je Tag 100 px
const days = [
  { date: "2026-10-09", count: 6 },
  { date: "2026-10-04", count: 8 },
  { date: "2026-07-13", count: 12 },
  { date: "2025-12-06", count: 7 },
  { date: "2025-07-14", count: 8 },
  { date: "2024-09-21", count: 10 },
];
const offsets = [0, 100, 200, 300, 400, 500];
const scrollable = 500;

describe("Position <-> Datum", () => {
  it("rechnet Leistenanteil und Scrollposition hin und zurück, begrenzt auf 0..1", () => {
    expect(offsetAtRatio(0.5, scrollable)).toBe(250);
    expect(offsetAtRatio(-1, scrollable)).toBe(0);
    expect(offsetAtRatio(2, scrollable)).toBe(500);
    expect(ratioAtOffset(250, scrollable)).toBe(0.5);
    expect(ratioAtOffset(900, scrollable)).toBe(1);
    expect(ratioAtOffset(10, 0)).toBe(0);
  });

  it("findet das Datum an einer Stelle der Leiste", () => {
    expect(dateAtRatio(days, offsets, 0, scrollable)).toBe("2026-10-09");
    expect(dateAtRatio(days, offsets, 0.45, scrollable)).toBe("2026-07-13");
    expect(dateAtRatio(days, offsets, 1, scrollable)).toBe("2024-09-21");
    expect(dateAtRatio([], [], 0.5, scrollable)).toBeNull();
  });

  it("findet die Stelle eines Datums, auch zwischen zwei Tagen und aufsteigend sortiert", () => {
    expect(ratioForDate(days, offsets, "2025-12-06", scrollable)).toBe(0.6);
    // Kein Foto am 1.1.2026: nächster Tag in Listenreihenfolge (absteigend = 6.12.2025)
    expect(ratioForDate(days, offsets, "2026-01-01", scrollable)).toBe(0.6);
    expect(ratioForDate(days, offsets, "2020-01-01", scrollable)).toBe(-1);
    const ascending = [...days].reverse();
    expect(ratioForDate(ascending, offsets, "2025-08-01", scrollable)).toBe(0.4); // 6.12.2025 an dritter Stelle
  });

  it("bestimmt den Tag unter der Ortsangabe", () => {
    expect(pillDayIndex(offsets, 0)).toBe(0);
    expect(pillDayIndex(offsets, 100 - PILL_PROBE_PX)).toBe(1);
    expect(pillDayIndex(offsets, 100 - PILL_PROBE_PX - 1)).toBe(0);
    expect(pillDayIndex([], 50)).toBe(-1);
  });
});

describe("Abschnitte", () => {
  it("liefert Monats- und Jahresanfänge in Listenreihenfolge", () => {
    expect(periodStarts(days, offsets, "month").map((start) => start.key)).toEqual(["2026-10", "2026-07", "2025-12", "2025-07", "2024-09"]);
    expect(periodStarts(days, offsets, "year").map((start) => [start.key, start.offset])).toEqual([["2026", 0], ["2025", 300], ["2024", 500]]);
  });
});

describe("Tastatur am Zeitstrahl", () => {
  const key = (name: string, top: number, max = scrollable) => scrubberKeyTarget(name, days, offsets, top, max);

  it("Pfeil runter/hoch springt zum nächsten bzw. vorherigen Monat", () => {
    expect(key("ArrowDown", 0)).toBe(200); // Okt. 2026 -> Juli 2026
    expect(key("ArrowRight", 200)).toBe(300);
    expect(key("ArrowUp", 300)).toBe(200);
    expect(key("ArrowLeft", 200)).toBe(0);
    // Mitten im Monat: zuerst an dessen Anfang
    expect(key("ArrowUp", 150)).toBe(0);
    expect(key("ArrowUp", 250)).toBe(200);
  });

  it("Bild ab/auf springt zwischen Jahren", () => {
    expect(key("PageDown", 0)).toBe(300);
    expect(key("PageDown", 300)).toBe(500);
    expect(key("PageUp", 500)).toBe(300);
    expect(key("PageUp", 350)).toBe(300);
    expect(key("PageUp", 300)).toBe(0);
    expect(key("PageUp", 0)).toBe(0);
    // Seitenkopf noch sichtbar (Position vor dem Inhalt): Bild ab springt trotzdem ins nächste Jahr
    expect(key("PageDown", -150)).toBe(300);
    expect(key("ArrowDown", -150)).toBe(200);
  });

  it("Pos1/Ende springen an Anfang und Ende, fremde Tasten bleiben dem Browser", () => {
    expect(key("Home", 320)).toBe(0);
    expect(key("End", 0)).toBe(500);
    expect(key("Tab", 0)).toBeNull();
    expect(key("Enter", 0)).toBeNull();
  });

  it("begrenzt auf die Scrollhöhe und kommt vom Ende wieder zurück", () => {
    // Nur 350 px scrollbar: Juli 2025 (400) und Sep. 2024 (500) liegen hinter dem Ende
    expect(key("PageDown", 300, 350)).toBe(350);
    expect(key("ArrowDown", 350, 350)).toBe(350);
    expect(key("PageUp", 350, 350)).toBe(300);
    expect(key("ArrowUp", 350, 350)).toBe(300);
  });
});

describe("Klick auf eine Jahreszahl", () => {
  const years = [{ y: 0, offset: 0 }, { y: 120, offset: 300 }, { y: 200, offset: 500 }];
  it("rastet nahe einer Jahreszahl an deren Anfang ein, sonst bleibt die Stelle", () => {
    expect(snapToYear(126, years, 999)).toBe(300);
    expect(snapToYear(160, years, 999)).toBe(999);
    expect(snapToYear(195, years, 999)).toBe(500);
  });
});

describe("Fortschritt im Anlass", () => {
  it("nur für mehrtägige Anlässe", () => {
    expect(eventProgress(2, 7)).toBe(29);
    expect(eventProgress(7, 7)).toBe(100);
    expect(eventProgress(1, 1)).toBeNull();
    expect(eventProgress(undefined, 7)).toBeNull();
  });
});
