"use client";

import type { Route } from "next";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";

import { SearchableSelect } from "@/components/ui/searchable-select";
import { resolveActiveBook } from "@/lib/finances/book";
import type { FinanceBook } from "@/types/api";

/**
 * Buch-Umschalter in den Finanzansichten (FB, 1.18): erscheint erst ab dem zweiten (nicht
 * archivierten) Buch. Die Wahl steht im Query-Parameter `?book=<id>`, damit Server-Loader und
 * Client-Abrufe dasselbe Buch sehen; ohne Parameter das Standard-Buch.
 */
export function BookSwitcher({ books }: { books: FinanceBook[] }) {
  const t = useTranslations("finances");
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams() ?? new URLSearchParams();
  const active = books.filter((book) => !book.is_archived);
  if (active.length < 2) return null;
  const current = resolveActiveBook(active, searchParams.get("book"));

  function select(book: FinanceBook | null) {
    if (!book) return;
    const params = new URLSearchParams(searchParams.toString());
    if (book.is_default) params.delete("book");
    else params.set("book", book.id);
    const query = params.toString();
    router.replace((query ? `${pathname}?${query}` : pathname) as Route, { scroll: false });
  }

  return (
    <SearchableSelect<FinanceBook, string>
      options={active}
      getId={(book) => book.id}
      getLabel={(book) => book.name}
      value={current?.id ?? null}
      onChange={select}
      className="book-switcher"
      triggerProps={{ "aria-label": t("books.switcherAria") }}
    />
  );
}
