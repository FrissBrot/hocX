// Mitgelieferte Schriften der Dokument-Engine - Spiegel von backend/app/documents/builtin_fonts.py
// (Test: builtin-fonts.test.ts vergleicht die Familien mit dem generierten Studio-Katalog).
// Alle Dateien liegen bei hocX (/api/document-studio/fonts/<Präfix>-<Schnitt>.ttf), kein CDN.

export type BuiltinFont = { key: string; family: string; prefix: string; variants: readonly string[]; serif: boolean };

const ALL = ["Regular", "Bold", "Italic", "BoldItalic"] as const;

export const BUILTIN_FONTS: readonly BuiltinFont[] = [
  { key: "inter", family: "Inter", prefix: "Inter", variants: ALL, serif: false },
  { key: "liberation_sans", family: "Liberation Sans", prefix: "LiberationSans", variants: ALL, serif: false },
  { key: "liberation_serif", family: "Liberation Serif", prefix: "LiberationSerif", variants: ALL, serif: true },
  { key: "noto_sans", family: "Noto Sans", prefix: "NotoSans", variants: ALL, serif: false },
  { key: "source_sans_3", family: "Source Sans 3", prefix: "SourceSans3", variants: ALL, serif: false },
  { key: "source_serif_4", family: "Source Serif 4", prefix: "SourceSerif4", variants: ALL, serif: true },
  { key: "lato", family: "Lato", prefix: "Lato", variants: ALL, serif: false },
  { key: "merriweather", family: "Merriweather", prefix: "Merriweather", variants: ALL, serif: true },
  { key: "montserrat", family: "Montserrat", prefix: "Montserrat", variants: ALL, serif: false },
  { key: "open_sans", family: "Open Sans", prefix: "OpenSans", variants: ALL, serif: false },
  { key: "ibm_plex_sans", family: "IBM Plex Sans", prefix: "IBMPlexSans", variants: ALL, serif: false },
  { key: "ibm_plex_serif", family: "IBM Plex Serif", prefix: "IBMPlexSerif", variants: ALL, serif: true },
  { key: "roboto_slab", family: "Roboto Slab", prefix: "RobotoSlab", variants: ["Regular", "Bold"], serif: true },
  { key: "work_sans", family: "Work Sans", prefix: "WorkSans", variants: ALL, serif: false },
];

export const BUILTIN_FONT_KEYS: string[] = BUILTIN_FONTS.map((font) => font.key);

export function builtinFont(keyOrFamily: string | null | undefined): BuiltinFont | undefined {
  return BUILTIN_FONTS.find((font) => font.key === keyOrFamily || font.family === keyOrFamily);
}
