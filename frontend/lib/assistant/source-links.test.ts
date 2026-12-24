import { describe, expect, it } from "vitest";

import { encodeFragmentValue, openRequestId, pdfFragment, pdfSourceHref, textDirective } from "./source-links";

const DOC = "11111111-2222-3333-4444-555555555555";
const VER = "66666666-7777-8888-9999-000000000000";
const PDF = `/api/documents/${DOC}/versions/${VER}/files/pdf`;

describe("PDF-Fragment der Quellen (1.19)", () => {
  it("setzt Seite zuerst, dann Suche als Phrase und das Textfragment hinter einem &", () => {
    expect(pdfFragment({ page: 3, quote: "Nachtruhe ist um 22 Uhr" })).toBe(
      "#page=3&search=Nachtruhe%20ist%20um%2022%20Uhr&phrase=true&:~:text=Nachtruhe%20ist%20um%2022%20Uhr",
    );
  });

  it("kodiert Umlaute, Sonderzeichen und die Trenner des Textfragments", () => {
    const fragment = pdfFragment({ quote: "Grösse & Gewicht, Zelt-Plätze (max. 5) = 100 % #1 ?" });
    expect(fragment).toContain("search=Gr%C3%B6sse%20%26%20Gewicht%2C%20Zelt%2DPl%C3%A4tze%20%28max.%205%29");
    // Im Textfragment sind &, ',', '-' und '=' kodiert - sie wären sonst Trenner
    const directive = fragment.split(":~:")[1];
    expect(directive.startsWith("text=")).toBe(true);
    expect(directive.slice(5)).not.toMatch(/[&=#?\s]/);
    expect(decodeURIComponent(directive.slice(5).split(",")[0])).toBe("Grösse & Gewicht, Zelt-Plätze");
    // Kein zweites # (sonst verwürfe Chromium das Fragment)
    expect(fragment.indexOf("#", 1)).toBe(-1);
  });

  it("lange Ausschnitte als Anfang,Ende; kurze ganz", () => {
    expect(textDirective("eins zwei drei")).toBe("text=eins%20zwei%20drei");
    expect(textDirective("a b c d e f g h i j")).toBe("text=a%20b%20c%20d,g%20h%20i%20j");
    expect(textDirective("  ")).toBeNull();
    expect(encodeFragmentValue("a-b'c(d)*!~")).toBe("a%2Db%27c%28d%29%2A%21%7E");
  });

  it("nur Seite, nur Ausschnitt oder nichts", () => {
    expect(pdfFragment({ page: 2 })).toBe("#page=2");
    expect(pdfFragment({ page: 0, quote: null })).toBe("");
    expect(pdfFragment({ page: 1.5 })).toBe("");
    expect(pdfFragment(null)).toBe("");
    expect(pdfFragment({ quote: "Zelt" })).toBe("#search=Zelt&phrase=true&:~:text=Zelt");
  });

  it("öffnet nur Pfade der Ablage (PDF-Fassung oder PDF-Original)", () => {
    expect(pdfSourceHref(PDF, { page: 1 }, "https://api.test")).toBe(`https://api.test${PDF}#page=1`);
    expect(pdfSourceHref(PDF.replace("/pdf", "/original"), null, "")).toBe(PDF.replace("/pdf", "/original"));
    for (const bad of [`${PDF}?download=1`, "//evil.example/x.pdf", "https://evil.example/a.pdf", `/api/stored-files/${DOC}/content`, null]) {
      expect(pdfSourceHref(bad, null, "")).toBeNull();
    }
  });

  it("erkennt die Datei hinter dem Quellen-Pfad", () => {
    expect(openRequestId(`/files?open=${DOC}`)).toBe(DOC);
    expect(openRequestId(`/photos?open=${DOC}`)).toBe(DOC);
    expect(openRequestId(`/todos?todo=${DOC}`)).toBeNull();
    expect(openRequestId("//evil")).toBeNull();
  });
});
