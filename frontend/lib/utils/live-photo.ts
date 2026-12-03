// Live-Photo-Zuordnung im Browser - spiegelt backend/app/services/apple_media.py (pair_live_clips):
// Ein iPhone-Export liefert IMG_1234.HEIC (Standbild) und IMG_1234.MOV (Clip). Der Clip gehört zum
// Bild mit gleichem Namen ohne Endung im selben Ordner (Gross-/Kleinschreibung egal) und ist kein
// eigenes Foto. Gleichnamige Paare werden in Reihenfolge zugeordnet (n-tes Bild ↔ n-ter Clip). Der
// Server prüft zusätzlich die Apple-Kennung beider Teile und hängt einen fremden Clip nicht an.

const CLIP_EXTENSIONS = new Set(["mov", "mp4", "m4v"]);
const HEIC_EXTENSIONS = new Set(["heic", "heif"]);

function splitName(name: string): { stem: string; extension: string } {
  const slash = Math.max(name.lastIndexOf("/"), name.lastIndexOf("\\"));
  const dot = name.lastIndexOf(".");
  if (dot <= slash + 1) return { stem: name.toLowerCase(), extension: "" };
  return { stem: name.slice(0, dot).toLowerCase(), extension: name.slice(dot + 1).toLowerCase() };
}

export function isLiveClipName(name: string): boolean {
  return CLIP_EXTENSIONS.has(splitName(name).extension);
}

export function isHeicName(name: string): boolean {
  return HEIC_EXTENSIONS.has(splitName(name).extension);
}

/** Name für die Zuordnung: mit Ordner, wenn der Browser ihn kennt (Ordner-Auswahl). So bekommt
 *  IMG_1.HEIC aus Ordner A nie den Clip IMG_1.MOV aus Ordner B. */
export function livePairName(file: File): string {
  return file.webkitRelativePath || file.name;
}

/** Name ohne Ordner und Endung, wie ihn der Server sieht (Multipart sendet nur den Dateinamen). */
export function uploadStem(name: string): string {
  const base = name.slice(Math.max(name.lastIndexOf("/"), name.lastIndexOf("\\")) + 1);
  return splitName(base).stem;
}

/** {Index des Bildes → Index des Clips}. Jeder Clip wird höchstens einem Bild zugeordnet. */
export function pairLiveClips(names: string[]): Map<number, number> {
  const clipsByStem = new Map<string, number[]>();
  names.forEach((name, index) => {
    const { stem, extension } = splitName(name);
    if (!CLIP_EXTENSIONS.has(extension)) return;
    const queue = clipsByStem.get(stem);
    if (queue) queue.push(index);
    else clipsByStem.set(stem, [index]);
  });
  const pairs = new Map<number, number>();
  names.forEach((name, index) => {
    const { stem, extension } = splitName(name);
    if (CLIP_EXTENSIONS.has(extension)) return;
    const clipIndex = clipsByStem.get(stem)?.shift();
    if (clipIndex === undefined) return;
    pairs.set(index, clipIndex);
  });
  return pairs;
}
