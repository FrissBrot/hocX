// Rückkehr aus der Foto-Ansicht in die Galerie (1.12, Bugfix «nach Esc an anderer Stelle»).
//
// Ursache: Der Viewer sperrt beim Öffnen das Scrollen der Seite (body overflow: hidden). Damit
// verschwindet die Scrollleiste, die Galerie wird breiter und baut ihr Raster neu auf (Zeitleiste:
// andere Spaltenzahl → andere Höhen, virtualisierte Tage werden neu bestimmt). Wird die Seite dabei
// kürzer, kürzt der Browser window.scrollY; beim Schliessen kommt die alte Breite zurück, die Position
// aber nicht. Zusätzlich setzte die Fokus-Rückgabe den Fokus ohne preventScroll auf die Kachel, mit
// der der Viewer geöffnet wurde - nach dem Blättern sprang die Seite zu dieser statt zum zuletzt
// gezeigten Foto.
//
// Soll: ohne Blättern exakt die alte Position; nach dem Blättern nur so weit scrollen, dass die
// Kachel des zuletzt gezeigten Fotos ganz sichtbar ist (gar nicht, wenn sie es schon ist), Fokus auf
// diese Kachel (ohne zusätzliches Scrollen).

export type ViewerReturn = { openedId: string; scrollY: number };

/** Abstand zum Fensterrand, wenn eine Kachel ins Bild geholt werden muss. */
export const REVEAL_MARGIN = 16;

/** Vorschau-Knopf der Kachel eines Fotos (Raster, Zeitleiste, Album). */
export function tilePreview(id: string, root: ParentNode = document): HTMLElement | null {
  const tile = root.querySelector<HTMLElement>(`.photo-tile[data-photo-id="${CSS.escape(id)}"]`);
  return tile?.querySelector<HTMLElement>(".photo-tile-preview") ?? null;
}

/** Wie weit scrollen, damit `rect` ganz im Fenster liegt: 0, wenn es das schon tut; sonst die
 * kleinste Verschiebung (nach oben bzw. unten, oben bündig bei zu hohen Elementen). */
export function revealDelta(rect: { top: number; bottom: number }, viewportHeight: number, margin = REVEAL_MARGIN): number {
  if (rect.top >= 0 && rect.bottom <= viewportHeight) return 0;
  if (rect.top < 0) return rect.top - margin;
  const down = rect.bottom - viewportHeight + margin;
  return Math.min(down, rect.top - margin);
}

/** Nach dem Schliessen: Position wiederherstellen bzw. Kachel des letzten Fotos ins Bild holen und
 * fokussieren. `lastId` null = Foto nicht mehr in der Liste (gelöscht): nur die Position. Gibt die
 * fokussierte Kachel zurück, null wenn keine gerendert ist (virtualisiert): dann `reveal` nutzen. */
export function returnFromViewer(state: ViewerReturn, lastId: string | null): HTMLElement | null {
  window.scrollTo({ top: state.scrollY, behavior: "instant" as ScrollBehavior });
  const targetId = lastId ?? state.openedId;
  const preview = tilePreview(targetId);
  if (!preview) return null;
  if (targetId !== state.openedId) {
    const delta = revealDelta(preview.getBoundingClientRect(), window.innerHeight);
    if (delta !== 0) window.scrollBy({ top: delta, behavior: "instant" as ScrollBehavior });
  }
  preview.focus({ preventScroll: true });
  return preview;
}
