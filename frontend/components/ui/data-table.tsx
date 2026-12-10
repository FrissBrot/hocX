"use client";

import { Children, ReactNode } from "react";

export type DataTableColumn =
  | string
  | {
      key: string;
      label: string;
      sortable?: boolean;
      sortDirection?: "asc" | "desc" | null;
      onSort?: () => void;
      header?: ReactNode;
      /** Zahlen, Beträge, Zähler: Kopf rechtsbündig mit gleich breiten Ziffern (an den Zellen `num num-end` setzen). Daten/Zeiten nicht `numeric`: Zellen nur `num` (linksbündig) */
      numeric?: boolean;
    };

type DataTableProps = {
  columns: DataTableColumn[];
  children: ReactNode;
  /** Text oder Lade-/Fehlerzustand (LoadState) bei leerer Tabelle */
  emptyMessage?: ReactNode;
  className?: string;
  footer?: ReactNode;
  /** `compact`: kleinere Zellen, Schrift und Steuerelemente für Admin-Tabellen und lange Listen (nur ab 641 px, siehe DESIGN.md Abschnitt «Dichte») */
  density?: "compact";
};

export function DataToolbar({
  title,
  description,
  actions
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="table-toolbar">
      <div>
        <h3>{title}</h3>
        {description ? <p className="muted">{description}</p> : null}
      </div>
      {actions ? <div className="table-toolbar-actions">{actions}</div> : null}
    </div>
  );
}

export function DataTable({ columns, children, emptyMessage, className, footer, density }: DataTableProps) {
  const isEmpty = Children.count(children) === 0;
  return (
    <div className="table-shell" data-density={density}>
      <table className={`data-table${className ? ` ${className}` : ""}`}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={typeof column === "string" ? column : column.key}
                className={typeof column !== "string" && column.numeric ? "num num-end" : undefined}
                aria-sort={
                  typeof column !== "string" && column.sortable && column.sortDirection
                    ? column.sortDirection === "asc"
                      ? "ascending"
                      : "descending"
                    : undefined
                }
              >
                {typeof column === "string" ? (
                  column
                ) : column.header ? (
                  column.header
                ) : column.sortable && column.onSort ? (
                  <button type="button" className="table-sort-button" onClick={column.onSort}>
                    <span>{column.label}</span>
                    <span className="table-sort-indicator" aria-hidden="true">
                      {column.sortDirection === "asc" ? "↑" : column.sortDirection === "desc" ? "↓" : "↕"}
                    </span>
                  </button>
                ) : (
                  column.label
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
      {emptyMessage && isEmpty ? <div className="table-empty muted">{emptyMessage}</div> : null}
      {footer ? <div className="table-footer">{footer}</div> : null}
    </div>
  );
}
