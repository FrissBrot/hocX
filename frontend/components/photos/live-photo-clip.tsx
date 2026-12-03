"use client";

import { RefObject, useEffect, useLayoutEffect, useRef, useState } from "react";

// Wer nur mit der Maus durch das Raster fährt, soll nicht für jede überstrichene Kachel ein
// Video laden: erst wenn `active` so lange anliegt, wird der Clip angefordert.
const LIVE_CLIP_REQUEST_DELAY_MS = 150;
// Erst nach dem Ausblenden (--dur-fast) auf Anfang springen, sonst blitzt beim Zurück zum
// Standbild das erste Videobild auf.
const LIVE_CLIP_RESET_DELAY_MS = 200;

export type LiveClipBox = { left: number; top: number; width: number; height: number };

/**
 * Fläche, die ein Bild mit `object-fit: contain` (zentriert) in seinem Element tatsächlich
 * bedeckt - in Pixeln relativ zum Elternelement des Bildes. null, solange Grössen fehlen.
 */
export function containedImageBox(image: {
  offsetLeft: number;
  offsetTop: number;
  clientWidth: number;
  clientHeight: number;
  naturalWidth: number;
  naturalHeight: number;
}): LiveClipBox | null {
  const { clientWidth: boxWidth, clientHeight: boxHeight, naturalWidth, naturalHeight } = image;
  if (!boxWidth || !boxHeight || !naturalWidth || !naturalHeight) return null;
  const scale = Math.min(boxWidth / naturalWidth, boxHeight / naturalHeight);
  const width = naturalWidth * scale;
  const height = naturalHeight * scale;
  return {
    left: image.offsetLeft + (boxWidth - width) / 2,
    top: image.offsetTop + (boxHeight - height) / 2,
    width,
    height,
  };
}

/** Verfolgt die sichtbare Bildfläche (Grössenänderung, Wechsel Vorschau → Original). */
function useContainedImageBox(imageRef: RefObject<HTMLImageElement | null> | undefined, enabled: boolean): LiveClipBox | null {
  const [box, setBox] = useState<LiveClipBox | null>(null);
  useLayoutEffect(() => {
    const image = imageRef?.current;
    if (!enabled || !image) return;
    const update = () => {
      const next = containedImageBox(image);
      setBox((previous) =>
        previous && next && previous.left === next.left && previous.top === next.top && previous.width === next.width && previous.height === next.height
          ? previous
          : next,
      );
    };
    update();
    image.addEventListener("load", update);
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    observer?.observe(image);
    return () => {
      image.removeEventListener("load", update);
      observer?.disconnect();
    };
  }, [imageRef, enabled]);
  return box;
}

/**
 * Der Clip eines Live Photos (kurzes, stummes MP4), das über dem Standbild abgespielt wird,
 * solange `active` gilt. Bis das erste Videobild da ist, bleibt das Standbild sichtbar (kein
 * schwarzer Blitz); danach wird er ausgeblendet und auf Anfang zurückgesetzt. Bei
 * `prefers-reduced-motion` wird nie abgespielt.
 *
 * Mit `fitTo` (Bild mit `object-fit: contain`, Foto-Viewer) liegt der Clip exakt auf der sichtbaren
 * Bildfläche und füllt sie wie iOS (`object-fit: cover` im CSS): ein Clip mit anderem
 * Seitenverhältnis als das Foto (zugeschnittenes Foto, 4:3-Clip) lässt keine Ränder des Standbilds
 * stehen. Ohne `fitTo` (Kachel) füllt er sein Elternelement.
 */
export function LivePhotoClip({
  src,
  active,
  className,
  fitTo,
}: {
  src: string;
  active: boolean;
  className: string;
  fitTo?: RefObject<HTMLImageElement | null>;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [requested, setRequested] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [failed, setFailed] = useState(false);
  const box = useContainedImageBox(fitTo, requested && !failed);

  useEffect(() => {
    if (!active || requested) return;
    const timer = setTimeout(() => setRequested(true), LIVE_CLIP_REQUEST_DELAY_MS);
    return () => clearTimeout(timer);
  }, [active, requested]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    if (active && !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      // play() wird abgelehnt, wenn der Nutzer den Zeiger schon wieder weggezogen hat und
      // pause() dazwischenkam - kein Fehler, der Clip soll dann einfach nicht laufen.
      video.play()?.catch(() => {});
      return;
    }
    video.pause();
    setPlaying(false);
    const timer = setTimeout(() => {
      video.currentTime = 0;
    }, LIVE_CLIP_RESET_DELAY_MS);
    return () => clearTimeout(timer);
  }, [active, requested]);

  if (!requested || failed) return null;
  // Viewer: erst zeigen, wenn die Bildfläche bekannt ist - sonst läge der Clip kurz in eigener Box.
  const placed = !fitTo || box !== null;

  return (
    <video
      ref={videoRef}
      src={src}
      className={`${className}${playing && placed ? ` ${className}-playing` : ""}`}
      // Geometrie der sichtbaren Bildfläche (laufend gemessen), keine Optik - design-ok
      style={fitTo && box ? { left: box.left, top: box.top, width: box.width, height: box.height } : undefined}
      muted
      loop
      playsInline
      preload="auto"
      aria-hidden="true"
      tabIndex={-1}
      onPlaying={() => setPlaying(true)}
      onError={() => setFailed(true)}
    />
  );
}
