import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { WebsiteNewsList } from "./website-news";

describe("WebsiteNewsList", () => {
  it("zeigt Version, Datum und Text in der UI-Sprache, nie als HTML", () => {
    const { container } = render(
      <WebsiteNewsList
        locale="fr"
        listLabel="Neu"
        versionLabel={(version) => `hocX ${version}`}
        entries={[{ version: "1.7.0", date: "2026-11-29", feature: null, title: { de: "Titel", fr: "Titre" }, text: { de: "<img src=x onerror=alert(1)>" } }]}
      />
    );
    expect(screen.getByText("hocX 1.7")).toBeVisible();
    expect(screen.getByText("29.11.2026")).toBeVisible();
    expect(screen.getByText("Titre")).toBeVisible();
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeVisible();
  });
});
