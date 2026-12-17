import type { FinanceBook } from "@/types/api";

/** Hängt das aktive Buch als `?book=<id>` an einen Finanz-Pfad (leer = Standard-Buch). */
export function withBook(path: string, bookId: string | null | undefined): string {
  if (!bookId) return path;
  const sep = path.includes("?") ? "&" : "?";
  return `${path}${sep}book=${encodeURIComponent(bookId)}`;
}

/** Aktives Buch einer Anfrage: ausdrücklich gewähltes (nicht archiviertes) Buch oder Standard. */
export function resolveActiveBook(books: FinanceBook[], requested: string | null | undefined): FinanceBook | null {
  const active = books.filter((b) => !b.is_archived);
  if (requested) {
    const found = active.find((b) => b.id === requested);
    if (found) return found;
  }
  return active.find((b) => b.is_default) ?? active[0] ?? null;
}
