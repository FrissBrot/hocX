/**
 * Länge eines Passworts in Unicode-Zeichen (Codepunkten) - so zählt das Backend (pydantic
 * `min_length`/`max_length`). `String.length` zählt UTF-16-Einheiten: Emoji u. ä. wären doppelt.
 */
export function passwordLength(value: string): number {
  return [...value].length;
}
