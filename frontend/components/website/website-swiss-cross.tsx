// Schweizerkreuz der Website (Hero-Einordnung und Fusszeile), dekorativ: der Text daneben sagt
// dasselbe, deshalb aria-hidden. Bewusst das Kreuz im Quadrat (wie die Schweizerfahne), nie im
// Dreieckschild: das Schweizerwappen ist der Eidgenossenschaft vorbehalten (Wappenschutzgesetz).
// Zulässig für Dienstleistungen mit Sitz und tatsächlicher Verwaltung in der Schweiz (Art. 49 MSchG,
// Betreiber bzw. künftige Schweizer GmbH). Form nach WSchG Art. 1: weisses, freistehendes Kreuz im
// roten Feld, Arme je einen Sechstel länger als breit (Balken 6, Arm 7 im 32er-Raster). Farben fest,
// weil das Zeichen nicht umgefärbt werden darf.
export function WebsiteSwissCross({ className }: Readonly<{ className?: string }>) {
  return (
    <svg className={className ? `ws-swiss-cross ${className}` : "ws-swiss-cross"} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <rect width="32" height="32" fill="#da291c" />{/* design-ok: Schweizerrot, Zeichen darf nicht umgefärbt werden */}
      <path d="M13 6h6v7h7v6h-7v7h-6v-7H6v-6h7z" fill="#fff" />{/* design-ok: weisses Kreuz des Schweizerkreuzes */}
    </svg>
  );
}
