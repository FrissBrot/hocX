/**
 * Nachladen des Protokollstands im Editor (Collaboration 1.7, Collaboration-Audit F-03): Ablauf
 * ohne React, damit er sich prüfen lässt. Der Editor liefert die Zugriffe (`ResyncSteps`).
 *
 * Reihenfolge:
 * 1. `beginResync` - ab jetzt eintreffende Live-Ereignisse könnte der geladene Stand überschreiben
 * 2. Protokollkopf mit der Revision ZUERST: alles danach Geladene ist mindestens so neu
 * 3. Punkte und Blöcke, danach Pendenzen/Bilder der Blöcke und Übriges (Anliegen)
 * 4. Erst wenn alles da ist, übernehmen und `markSynced(revision)`
 *
 * Schlägt ein Schritt fehl, wird nichts als abgeglichen gemeldet; die nächste Revisionsmeldung des
 * Servers (alle 30 s) stösst das Nachladen erneut an. Ein Aufruf während eines laufenden Nachladens
 * hängt genau einen weiteren Durchgang an.
 */
export type ResyncHead = {
  revision?: number | null;
  status?: string;
  session_notes?: string | null;
  track_changes_enabled?: boolean;
};

export type ResyncSteps<Element, Todo, Image> = {
  beginResync: () => void;
  markSynced: (revision: number) => void;
  fetchHead: () => Promise<ResyncHead>;
  fetchElements: () => Promise<Element[]>;
  /** Übernimmt die Punkte (eigene ungespeicherte Blöcke bleiben) und liefert den neuen Stand. */
  applyElements: (fresh: Element[]) => Element[];
  /** Blöcke, deren Pendenzen bzw. Bilder nachzuladen sind */
  listBlocks: (elements: Element[]) => { todos: string[]; images: string[] };
  fetchTodos: (blockId: string) => Promise<Todo[]>;
  fetchImages: (blockId: string) => Promise<Image[]>;
  applyLists: (todos: Record<string, Todo[]>, images: Record<string, Image[]>) => void;
  applyHead: (head: ResyncHead) => void;
  /** Weiteres, das mitgeladen wird (Anliegen); Fehler darin brechen das Nachladen ab. */
  reloadOther?: () => Promise<void>;
  /** Nach erfolgreichem Abgleich (z. B. «zuletzt geändert» auffrischen) */
  afterSync?: () => void;
};

export function createResync<Element, Todo, Image>(steps: ResyncSteps<Element, Todo, Image>): () => Promise<void> {
  let running = false;
  let queued = false;

  async function once(): Promise<void> {
    steps.beginResync();
    const head = await steps.fetchHead();
    const elements = steps.applyElements(await steps.fetchElements());
    const blocks = steps.listBlocks(elements);
    const [todoLists, imageLists] = await Promise.all([
      Promise.all(blocks.todos.map((blockId) => steps.fetchTodos(blockId).then((list) => [blockId, list] as const))),
      Promise.all(blocks.images.map((blockId) => steps.fetchImages(blockId).then((list) => [blockId, list] as const))),
      steps.reloadOther?.(),
    ]);
    steps.applyLists(Object.fromEntries(todoLists), Object.fromEntries(imageLists));
    steps.applyHead(head);
    if (typeof head.revision === "number") steps.markSynced(head.revision);
    steps.afterSync?.();
  }

  return async function resync(): Promise<void> {
    if (running) {
      queued = true;
      return;
    }
    running = true;
    try {
      do {
        queued = false;
        try {
          await once();
        } catch {
          // best effort, siehe oben
        }
      } while (queued);
    } finally {
      running = false;
    }
  };
}
