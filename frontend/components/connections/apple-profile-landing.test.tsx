import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { AppleProfileLanding } from "@/components/connections/apple-profile-landing";

const TOKEN = "TOKEN_abcdefghijklmnopqrstuvwxyz0123";

function openWith(hash: string) {
  window.history.replaceState(null, "", `/connections/apple-profile${hash}`);
  render(<AppleProfileLanding />);
}

afterEach(() => {
  window.history.replaceState(null, "", "/");
});

describe("AppleProfileLanding", () => {
  it("lässt das Ticket bis zum Tippen in der Adresszeile (In Safari öffnen nimmt es mit)", async () => {
    openWith(`#t=${TOKEN}`);
    const button = await screen.findByRole("button", { name: "Profil laden" });
    expect(window.location.hash).toBe(`#t=${TOKEN}`);
    expect(screen.getByText(/Kompass-Symbol \(In Safari öffnen\)/)).toBeInTheDocument();

    const form = button.closest("form") as HTMLFormElement;
    expect(form).toHaveAttribute("method", "post");
    expect(form).toHaveAttribute("action", "/api/public/caldav-profile");
    expect(form.querySelector('input[name="token"]')).toHaveValue(TOKEN);
    // jsdom kann nicht navigieren: echtes Absenden unterbinden, Reacts onSubmit läuft trotzdem
    form.addEventListener("submit", (event) => event.preventDefault());
    fireEvent.click(button);
    expect(window.location.hash).toBe("");
    expect(window.location.pathname).toBe("/connections/apple-profile");
  });

  it("#expired: Hinweis statt Knopf, Fragment wird sofort entfernt", async () => {
    openWith("#expired");
    expect(await screen.findByText(/abgelaufen oder wurde schon benutzt/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Profil laden" })).not.toBeInTheDocument();
    expect(window.location.hash).toBe("");
  });

  it("ohne Ticket: Hinweis statt Knopf", async () => {
    openWith("");
    expect(await screen.findByText(/abgelaufen oder wurde schon benutzt/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Profil laden" })).not.toBeInTheDocument();
  });
});
