import { describe, expect, it } from "vitest";

import { guessMapping, parseCsv } from "./partner-csv";

describe("CSV-Import Kunden", () => {
  it("liest Semikolon, Anführungszeichen, BOM und leere Zeilen", () => {
    const rows = parseCsv('﻿Firma;Strasse;PLZ;Ort\r\n"Muster ""Holz"" AG";Feldweg 3;8000;Zürich\r\n\r\nBeispiel GmbH;;3000;Bern\n');
    expect(rows).toEqual([
      ["Firma", "Strasse", "PLZ", "Ort"],
      ['Muster "Holz" AG', "Feldweg 3", "8000", "Zürich"],
      ["Beispiel GmbH", "", "3000", "Bern"],
    ]);
  });

  it("erkennt Komma als Trennzeichen und ordnet Spalten zu", () => {
    const [headers] = parseCsv("Name,E-Mail,Postleitzahl,Stadt\nA,a@example.org,1000,Lausanne");
    expect(guessMapping(headers)).toMatchObject({ name: 0, email: 1, postal_code: 2, town: 3, street: -1 });
  });
});
