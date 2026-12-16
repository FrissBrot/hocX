import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";

// Eingebettete Matrix-/Formularblöcke (schreibgeschützt) zeigten «Kein Inhalt» und «Nächste Sitzung»,
// der Desktop-Editor den Toast «Anwesenheit/Busse eventuell nicht synchron» fest auf Deutsch.
const FILES = [
  "components/protocol/focused-element-editor.tsx",
  "components/protocol/matrix-embedded-block-editor.tsx",
];
const GERMAN = /\|\|\s*"(Kein Inhalt|Nächste Sitzung)"|nicht synchron/;

it("hat keine festen deutschen Texte für leere Blöcke, Sitzungsbezeichnung und Synchronisationsfehler", () => {
  const offenders: string[] = [];
  for (const file of FILES) {
    const source = fs.readFileSync(path.join(__dirname, "..", "..", file), "utf-8");
    source.split("\n").forEach((line, index) => {
      if (GERMAN.test(line)) offenders.push(`${file}:${index + 1}`);
    });
  }
  expect(offenders).toEqual([]);
});
