"use client";

// Bild (Logo) im Browser laden und als Pixel lesen: Farbvorschläge (useImagePalette) und
// Farbaufnahme per Klick im Farbwähler. Nur Bilder derselben Herkunft (eigene Logo-Route,
// Document-Assets) bzw. blob:/data:-Vorschauen - fremde URLs würden den Canvas sperren (CORS)
// und werden gar nicht erst geladen. Es geht nie etwas an den Server zurück.

import { createContext, useContext, useEffect, useState } from "react";

import { extractPalette } from "./image-palette";

/** Logo der Organisation als Standardquelle für Farbvorschläge (AppShell setzt es aus der Sitzung). */
const LogoPaletteSourceContext = createContext<string | null>(null);
export const LogoPaletteSourceProvider = LogoPaletteSourceContext.Provider;
export function useLogoPaletteSource(): string | null {
  return useContext(LogoPaletteSourceContext);
}

/** Erlaubte Bildquelle? Relativ/gleiche Herkunft oder lokale Vorschau (blob:, data:image). */
export function isPaletteSourceAllowed(url: string | null | undefined): url is string {
  if (!url || typeof window === "undefined") return false;
  if (url.startsWith("blob:") || url.startsWith("data:image/")) return true;
  try {
    return new URL(url, window.location.href).origin === window.location.origin;
  } catch {
    return false;
  }
}

export type ImagePixels = { width: number; height: number; data: Uint8ClampedArray };

/** Lädt ein Bild und liefert seine Pixel, eingepasst in maxWidth × maxHeight (nie vergrössert). */
export function loadImagePixels(url: string, maxWidth: number, maxHeight = maxWidth): Promise<ImagePixels | null> {
  if (!isPaletteSourceAllowed(url)) return Promise.resolve(null);
  return new Promise((resolve) => {
    const image = new Image();
    image.decoding = "async";
    image.onload = () => {
      try {
        const sourceWidth = image.naturalWidth || image.width;
        const sourceHeight = image.naturalHeight || image.height;
        if (!sourceWidth || !sourceHeight) return resolve(null);
        const scale = Math.min(1, maxWidth / sourceWidth, maxHeight / sourceHeight);
        const width = Math.max(1, Math.round(sourceWidth * scale));
        const height = Math.max(1, Math.round(sourceHeight * scale));
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const context = canvas.getContext("2d", { willReadFrequently: true });
        if (!context) return resolve(null);
        context.drawImage(image, 0, 0, width, height);
        resolve({ width, height, data: context.getImageData(0, 0, width, height).data });
      } catch {
        // Gesperrter Canvas (fremde Herkunft) oder kein Canvas: einfach keine Vorschläge
        resolve(null);
      }
    };
    image.onerror = () => resolve(null);
    image.src = url;
  });
}

// Ergebnis je URL nur einmal rechnen (mehrere Farbfelder auf einer Seite teilen es)
const paletteCache = new Map<string, Promise<string[]>>();

export function imagePalette(url: string): Promise<string[]> {
  let entry = paletteCache.get(url);
  if (!entry) {
    entry = loadImagePixels(url, 64).then((pixels) => (pixels ? extractPalette(pixels.data, { max: 6 }) : []));
    paletteCache.set(url, entry);
    // Fehlschläge nicht dauerhaft merken (z. B. Logo gerade erst hochgeladen)
    void entry.then((colors) => {
      if (!colors.length) paletteCache.delete(url);
    });
  }
  return entry;
}

/** Testhilfe: Zwischenspeicher leeren. */
export function clearImagePaletteCache() {
  paletteCache.clear();
}

/** Dominante Farben eines Bildes (3–6, nach Anteil); leer ohne Bild, bei Fehlern oder solange es lädt. */
export function useImagePalette(url: string | null | undefined): string[] {
  const [state, setState] = useState<{ url: string; colors: string[] } | null>(null);
  useEffect(() => {
    if (!isPaletteSourceAllowed(url)) return;
    let active = true;
    void imagePalette(url).then((colors) => {
      if (active) setState({ url, colors });
    });
    return () => {
      active = false;
    };
  }, [url]);
  return state && state.url === url ? state.colors : [];
}
