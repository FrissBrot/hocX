// Fehlerseite der Abgabebox (app/error.tsx): der «Erneut versuchen»-Knopf trug keine Klasse und
// erschien als unformatierter Browser-Knopf, alle anderen Knöpfe der Abgabebox nutzen `.button`.
import { renderToStaticMarkup } from "react-dom/server";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import de from "@/messages/de/abgabebox.json";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => {} }) }));

import ErrorPage from "@/app/error";

describe("Fehlerseite", () => {
  it("zeigt den Wiederholen-Knopf in der Standardoptik", () => {
    const html = renderToStaticMarkup(
      <NextIntlClientProvider locale="de" messages={{ abgabebox: de }}>
        <ErrorPage error={new Error("x")} reset={() => {}} />
      </NextIntlClientProvider>
    );
    expect(html).toContain(de.error.retry);
    expect(html).toMatch(/<button[^>]*class="button"/);
  });
});
