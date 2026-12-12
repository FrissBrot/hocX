import { getTranslations } from "next-intl/server";

import { TodoListSkeleton } from "@/components/todos/todo-list-skeleton";

// Sofort sichtbares Gerüst der Pendenzen-Liste (1.15, Design s1/s6 «Lädt»), während page.tsx die
// Pendenzen lädt: Titel, Filterleiste und Platzhalter-Zeilen. Danach streamt die fertige Liste.
export default async function MyTasksLoading() {
  const t = await getTranslations("todos");
  const tCommon = await getTranslations("common");
  return (
    <section className="panel todo-loading">
      <div className="page-header todo-v2-header">
        <div>
          <h1 className="page-title">{t("personal.pageTitle")}</h1>
          <span className="skeleton skeleton-line todo-loading-summary" aria-hidden="true" />
        </div>
      </div>
      <div className="todo-loading-filters" aria-hidden="true">
        <span className="skeleton todo-loading-chip" />
        <span className="skeleton todo-loading-chip" />
        <span className="skeleton todo-loading-search" />
      </div>
      <TodoListSkeleton label={tCommon("loading")} />
    </section>
  );
}
