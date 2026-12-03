import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const refresh = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

import { localeCookieName, localeConfig, locales } from "@/i18n/locale-config.generated";

import { WebsiteLanguageSwitcher } from "./website-language-switcher";

// Design-Sichtprüfung 1.12: kompakte Sprachwahl im Website-Kopf («Globus DE» mit Menü) statt
// breitem Select. Tastatur nach Bausteinvertrag Menu Button (Pfeil öffnet, Escape schliesst).

afterEach(() => {
  refresh.mockReset();
  document.cookie = `${localeCookieName}=; path=/; max-age=0`;
});

describe("WebsiteLanguageSwitcher", () => {
  it("zeigt das Kürzel der aktuellen Sprache und nennt sie im Namen", () => {
    render(<WebsiteLanguageSwitcher />);
    const trigger = screen.getByRole("button", { name: `Sprache: ${localeConfig.de.nativeLabel}` });
    expect(trigger).toHaveTextContent("DE");
    expect(trigger).toHaveAttribute("aria-haspopup", "menu");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
  });

  it("öffnet per Pfeiltaste, listet alle Sprachen und setzt beim Wählen den Cookie", async () => {
    render(<WebsiteLanguageSwitcher />);
    const trigger = screen.getByRole("button", { name: /Sprache/ });
    trigger.focus();
    await act(async () => {
      fireEvent.keyDown(trigger, { key: "ArrowDown" });
    });
    const menu = await screen.findByRole("menu", { name: "Sprache" });
    const items = within(menu).getAllByRole("menuitemradio");
    expect(items).toHaveLength(locales.length);
    expect(within(menu).getByRole("menuitemradio", { name: localeConfig.de.nativeLabel })).toHaveAttribute("aria-checked", "true");

    const other = locales.find((code) => code !== "de")!;
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: localeConfig[other].nativeLabel }));
    expect(document.cookie).toContain(`${localeCookieName}=${other}`);
    expect(refresh).toHaveBeenCalled();
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("Escape schliesst das Menü und gibt den Fokus an den Knopf zurück", async () => {
    render(<WebsiteLanguageSwitcher />);
    const trigger = screen.getByRole("button", { name: /Sprache/ });
    trigger.focus();
    fireEvent.click(trigger);
    const menu = await screen.findByRole("menu");
    await act(async () => {
      fireEvent.keyDown(document.activeElement ?? menu, { key: "Escape" });
    });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });
});
