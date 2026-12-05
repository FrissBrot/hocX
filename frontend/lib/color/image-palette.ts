// Farbvorschläge aus einem Bild (Logo) und Kontrastprüfung, rein im Browser (1.13).
// Die Pixel kommen aus einem auf ~64×64 verkleinerten Canvas (use-image-palette.ts); hier nur
// Rechnen: Transparentes, Weiss und Schwarz verwerfen, grob quantisieren, gewichtetes k-means,
// sehr ähnliche Farben zusammenfassen, nach Anteil sortieren. Keine Bilddaten verlassen den Browser.
// Alle Werte sind Daten (Dokument-/Markenfarben), keine UI-Farben: deshalb Hex statt Tokens.

import { mixColor } from "@/lib/documents/brand-colors";

type Rgb = [number, number, number];
type Bucket = { color: Rgb; weight: number };

const WHITE = "#FFFFFF"; // design-ok: Bezugsfarbe der Kontrastprüfung (Daten)
const BLACK = "#000000"; // design-ok: Abdunkeln einer Vorschlagsfarbe (Daten)

/** Mindestkontrast einer Hauptfarbe zu Weiss (WCAG 1.4.11 / grosser Text: 3:1). */
export const MIN_PRIMARY_CONTRAST = 3;

export type PaletteOptions = {
  /** Höchstzahl Vorschläge (Standard 6) */
  max?: number;
  /** Mindestanteil einer Farbe an den gezählten Pixeln (Standard 3 %) */
  minShare?: number;
};

export function hexToRgb(hex: string): Rgb {
  const value = /^#?([0-9a-f]{6})$/i.exec(hex.trim())?.[1] ?? "000000";
  return [0, 2, 4].map((offset) => Number.parseInt(value.slice(offset, offset + 2), 16)) as Rgb;
}

export function rgbToHex([r, g, b]: Rgb | number[]): string {
  return `#${[r, g, b].map((part) => Math.max(0, Math.min(255, Math.round(part))).toString(16).padStart(2, "0")).join("")}`.toUpperCase();
}

/** Relative Leuchtdichte nach WCAG 2.x. */
export function relativeLuminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map((channel) => {
    const value = channel / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** Kontrastverhältnis zweier Farben (1 bis 21). */
export function contrastRatio(a: string, b: string): number {
  const [light, dark] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

/** Kontrast zu Weiss (Text auf weissem Papier/Hintergrund). */
export function contrastOnWhite(hex: string): number {
  return contrastRatio(hex, WHITE);
}

/** Zu hell als Hauptfarbe (weniger als 3:1 zu Weiss)? */
export function isLowContrastPrimary(hex: string): boolean {
  return contrastOnWhite(hex) < MIN_PRIMARY_CONTRAST;
}

/** Gleicher Farbton, so wenig wie nötig abgedunkelt, bis der Kontrast zu Weiss reicht. */
export function darkenForContrast(hex: string, target = MIN_PRIMARY_CONTRAST): string {
  const start = rgbToHex(hexToRgb(hex));
  if (contrastOnWhite(start) >= target) return start;
  for (let step = 1; step <= 100; step += 1) {
    const candidate = mixColor(start, BLACK, step / 100);
    if (contrastOnWhite(candidate) >= target) return candidate;
  }
  return BLACK;
}

// «Redmean»-Abstand: einfache, für Logos ausreichende Näherung an die wahrgenommene Distanz
function distance(a: Rgb, b: Rgb): number {
  const mean = (a[0] + b[0]) / 2;
  const dr = a[0] - b[0];
  const dg = a[1] - b[1];
  const db = a[2] - b[2];
  return Math.sqrt((2 + mean / 256) * dr * dr + 4 * dg * dg + (2 + (255 - mean) / 256) * db * db);
}

// Unterhalb dieses Abstands gelten zwei Farben als «gleich» (Kantenglättung, JPEG-Rauschen)
const MERGE_DISTANCE = 60;

/** Hintergrund statt Markenfarbe: (fast) Weiss oder (fast) Schwarz. */
function isBackground([r, g, b]: Rgb): boolean {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  return min >= 236 || max <= 22 || (min >= 222 && max - min <= 10);
}

/** Liegt `color` (fast) auf der Mischlinie zwischen `base` und Weiss bzw. Schwarz? */
function isHalo(color: Rgb, base: Rgb): boolean {
  for (const target of [[255, 255, 255], [0, 0, 0]] as Rgb[]) {
    for (let step = 1; step <= 12; step += 1) {
      const amount = step / 20; // bis 60 % Hintergrund
      const mix: Rgb = [0, 1, 2].map((index) => base[index] + (target[index] - base[index]) * amount) as Rgb;
      if (distance(mix, color) < 18) return true;
    }
  }
  return false;
}

/** RGBA-Pixel (z. B. aus `ImageData.data`) in gewichtete Farbklassen (je Kanal 4 Bit). */
function buckets(data: ArrayLike<number>): Bucket[] {
  const map = new Map<number, { sum: Rgb; weight: number }>();
  for (let index = 0; index + 3 < data.length; index += 4) {
    if (data[index + 3] < 128) continue;
    const color: Rgb = [data[index], data[index + 1], data[index + 2]];
    if (isBackground(color)) continue;
    const key = ((color[0] >> 4) << 8) | ((color[1] >> 4) << 4) | (color[2] >> 4);
    const entry = map.get(key) ?? { sum: [0, 0, 0] as Rgb, weight: 0 };
    entry.sum[0] += color[0];
    entry.sum[1] += color[1];
    entry.sum[2] += color[2];
    entry.weight += 1;
    map.set(key, entry);
  }
  return [...map.values()].map(({ sum, weight }) => ({ color: [sum[0] / weight, sum[1] / weight, sum[2] / weight] as Rgb, weight }));
}

/** Gewichtetes k-means; Start deterministisch: häufigste Klasse, dann jeweils die entfernteste. */
function kmeans(points: Bucket[], k: number): Bucket[] {
  if (points.length <= k) return points.map((point) => ({ color: [...point.color] as Rgb, weight: point.weight }));
  const sorted = [...points].sort((a, b) => b.weight - a.weight);
  const centers: Rgb[] = [[...sorted[0].color] as Rgb];
  while (centers.length < k) {
    let best = sorted[0];
    let bestScore = -1;
    for (const point of sorted) {
      const nearest = Math.min(...centers.map((center) => distance(center, point.color)));
      // Gewicht dämpft vereinzelte Ausreisser (Kantenpixel)
      const score = nearest * Math.sqrt(point.weight);
      if (score > bestScore) {
        bestScore = score;
        best = point;
      }
    }
    if (bestScore <= 0) break;
    centers.push([...best.color] as Rgb);
  }
  let groups: Bucket[] = [];
  for (let round = 0; round < 12; round += 1) {
    const sums = centers.map(() => ({ sum: [0, 0, 0] as Rgb, weight: 0 }));
    for (const point of points) {
      let nearest = 0;
      let nearestDistance = Infinity;
      centers.forEach((center, index) => {
        const value = distance(center, point.color);
        if (value < nearestDistance) {
          nearestDistance = value;
          nearest = index;
        }
      });
      const target = sums[nearest];
      target.sum[0] += point.color[0] * point.weight;
      target.sum[1] += point.color[1] * point.weight;
      target.sum[2] += point.color[2] * point.weight;
      target.weight += point.weight;
    }
    let moved = false;
    groups = sums.map(({ sum, weight }, index) => {
      if (!weight) return { color: centers[index], weight: 0 };
      const next: Rgb = [sum[0] / weight, sum[1] / weight, sum[2] / weight];
      if (distance(next, centers[index]) > 0.5) moved = true;
      centers[index] = next;
      return { color: next, weight };
    });
    if (!moved) break;
  }
  return groups.filter((group) => group.weight > 0);
}

/**
 * Dominante Farben aus RGBA-Pixeln: höchstens `max` Hex-Werte, nach Anteil absteigend.
 * Weiss, Schwarz und (halb)transparente Pixel zählen nicht; sehr ähnliche Farben werden
 * zusammengefasst, Farben unter `minShare` fallen weg. Leeres Ergebnis bei einfarbig weissem
 * oder leerem Bild.
 */
export function extractPalette(data: ArrayLike<number>, options: PaletteOptions = {}): string[] {
  const max = options.max ?? 6;
  const minShare = options.minShare ?? 0.03;
  const points = buckets(data);
  const total = points.reduce((sum, point) => sum + point.weight, 0);
  if (!total) return [];
  // Etwas mehr Gruppen als nötig, danach Ähnliche zusammenfassen
  const groups = kmeans(points, Math.min(points.length, max + 2)).sort((a, b) => b.weight - a.weight);
  const merged: Bucket[] = [];
  for (const group of groups) {
    const near = merged.find((entry) => distance(entry.color, group.color) < MERGE_DISTANCE);
    if (near) {
      // Die häufigere Farbe bleibt der Vertreter (keine Mischfarbe, die im Logo nicht vorkommt)
      near.weight += group.weight;
    } else {
      merged.push({ color: group.color, weight: group.weight });
    }
  }
  // Kantenglättung zum (weissen/schwarzen) Hintergrund: Mischtöne einer häufigeren Farbe weglassen
  const kept = merged.filter((entry) => !merged.some((other) => other !== entry && other.weight > entry.weight && isHalo(entry.color, other.color)));
  return kept
    .filter((entry) => entry.weight / total >= minShare)
    .sort((a, b) => b.weight - a.weight)
    .slice(0, max)
    .map((entry) => rgbToHex(entry.color));
}
