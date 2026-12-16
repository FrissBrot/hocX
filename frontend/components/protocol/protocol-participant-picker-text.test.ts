import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";

// Die Auswahlfelder für Teilnehmer im Protokolleditor (Formular-/Matrix-/Listenblöcke, Terminfelder)
// zeigten «Teilnehmer wählen», «Auswählen…» und «N ausgewählt» fest auf Deutsch, in allen Sprachen.
const FILES = [
  "components/protocol/focused-element-editor.tsx",
  "components/protocol/matrix-embedded-block-editor.tsx",
];
const GERMAN_PICKER_TEXT = /"Teilnehmer wählen"|"Auswählen…"|\}\s*ausgewählt`/;

it("hat keine festen deutschen Texte in den Teilnehmer-Auswahlfeldern", () => {
  const offenders: string[] = [];
  for (const file of FILES) {
    const source = fs.readFileSync(path.join(__dirname, "..", "..", file), "utf-8");
    source.split("\n").forEach((line, index) => {
      if (GERMAN_PICKER_TEXT.test(line)) offenders.push(`${file}:${index + 1}`);
    });
  }
  expect(offenders).toEqual([]);
});
