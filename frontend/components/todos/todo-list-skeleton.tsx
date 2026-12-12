// Platzhalter-Zeilen der Pendenzen-Liste (Design s1/s6, Zustand «Lädt»): Abhak-Feld, Titel mit
// Herkunftszeile, Person und Frist als graue Balken. Ohne Hooks, damit ihn auch loading.tsx
// (Server-Komponente) nutzen kann; der Text für Screenreader kommt als `label` herein.

/** Breiten der Platzhalter je Zeile (Titel, Herkunft), damit die Liste nicht wie ein Raster wirkt. */
const WIDTHS: [string, string][] = [
  ["todo-skeleton-w46", "todo-skeleton-w30"],
  ["todo-skeleton-w62", "todo-skeleton-w40"],
  ["todo-skeleton-w38", "todo-skeleton-w26"],
  ["todo-skeleton-w55", "todo-skeleton-w35"],
  ["todo-skeleton-w41", "todo-skeleton-w28"],
  ["todo-skeleton-w58", "todo-skeleton-w33"],
];

export function TodoListSkeleton({ label, rows = WIDTHS.length }: { label: string; rows?: number }) {
  return (
    <div className="todo-skeleton" role="status" aria-busy="true">
      <span className="visually-hidden">{label}</span>
      {WIDTHS.slice(0, rows).map(([title, source], index) => (
        <div key={index} className="todo-skeleton-row" aria-hidden="true">
          <span className="skeleton todo-skeleton-check" />
          <span className="todo-skeleton-task">
            <span className={`skeleton skeleton-line ${title}`} />
            <span className={`skeleton skeleton-line todo-skeleton-sub ${source}`} />
          </span>
          <span className="skeleton skeleton-line todo-skeleton-w70" />
          <span className="skeleton skeleton-line todo-skeleton-w50" />
        </div>
      ))}
    </div>
  );
}
