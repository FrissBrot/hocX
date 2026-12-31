import { fireEvent, render, screen } from "@testing-library/react";
import { loadMessages as loadCatalog } from "@/i18n/load-messages";
import { describe, expect, it, vi } from "vitest";

vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const path = await import("node:path");
  const messages = loadCatalog(path.join(process.cwd(), "messages"), "de");
  return {
    ...actual,
    useTranslations: (namespace?: string) => actual.createTranslator({ locale: "de", messages, namespace }),
  };
});

import { PostingAccountsHint } from "./posting-accounts-hint";

describe("PostingAccountsHint (Design 1.19 «Hinweise in Finanz-Formularen»)", () => {
  it("nennt ohne Kategorie, was fehlt, und führt mit «Kategorie anlegen» zum Anlegen", () => {
    render(<PostingAccountsHint state="empty" kind="income" />);
    expect(screen.getByText("Im Buch gibt es noch keine Ertrags-Kategorie")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Kategorie anlegen" })).toHaveAttribute("href", "/finances/years");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("zeigt beim Ladefehler eine Fehlermeldung mit «Neu laden», das nur die Konten neu lädt", () => {
    const onRetry = vi.fn();
    render(<PostingAccountsHint state="error" kind="income" onRetry={onRetry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Die Konten liessen sich nicht laden");
    expect(screen.getByText("Lade sie neu. Deine Eingaben bleiben.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Neu laden" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("zeigt ohne Neuladen-Weg keinen Knopf", () => {
    render(<PostingAccountsHint state="error" kind="expense" />);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("zeigt nichts ohne Zustand", () => {
    const { container } = render(<PostingAccountsHint state={null} kind="any" />);
    expect(container).toBeEmptyDOMElement();
  });
});
